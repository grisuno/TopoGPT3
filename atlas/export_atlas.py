#!/usr/bin/env python3
"""Export TopoGPT3 weights + a real inference trace into atlas/index.html.

The viewer (atlas/template.html) is a single offline HTML file: the exported
JSON is embedded, no CDN, no build step.

Usage:
    python atlas/export_atlas.py                       # topogpt3.weights
    python atlas/export_atlas.py --checkpoint checkpoints_topogpt3/last
    python atlas/export_atlas.py --prompt "def fib(" --steps 12
    python atlas/export_atlas.py --no-trace            # architecture only

Sources, in order: --checkpoint (safetensors), --weights (TG3W flat file,
the format topogpt3.c loads), else a random-init model (clearly labelled).
"""

from __future__ import annotations

import argparse
import json
import math
import struct
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

import numpy as np
import torch

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from topogpt3.diagnostics import parameter_count_breakdown  # noqa: E402
from topogpt3.model import (  # noqa: E402
    BPETokenizer,
    QuaternionSpectralLayer,
    TopoGPT2,
    TopoGPT2Config,
)

# ---------------------------------------------------------------------------
# Weight loading
# ---------------------------------------------------------------------------

def load_tg3w(path: Path) -> Dict[str, torch.Tensor]:
    """Parse the flat TG3W format written by convert_weights.py."""
    out: Dict[str, torch.Tensor] = {}
    with open(path, "rb") as f:
        magic = f.read(4)
        if magic != b"TG3W":
            raise ValueError(f"{path}: no es TG3W (magic={magic!r})")
        _version, n_tensors = struct.unpack("<II", f.read(8))
        for _ in range(n_tensors):
            name_len = struct.unpack("<I", f.read(4))[0]
            name = f.read(name_len).decode("utf-8")
            ndim = struct.unpack("<I", f.read(4))[0]
            dims = struct.unpack("<" + "I" * ndim, f.read(4 * ndim))
            count = int(np.prod(dims)) if dims else 1
            arr = np.frombuffer(f.read(4 * count), dtype="<f4").copy()
            out[name] = torch.from_numpy(arr).reshape(dims)
    return out


def load_weights(args: argparse.Namespace) -> tuple[Dict[str, torch.Tensor], str]:
    if args.checkpoint:
        from safetensors.torch import load_file

        ckpt = Path(args.checkpoint)
        if ckpt.is_dir():
            ckpt = ckpt / "model.safetensors"
        return load_file(str(ckpt)), str(ckpt)
    if args.weights and Path(args.weights).exists():
        return load_tg3w(Path(args.weights)), str(args.weights)
    return {}, "random init"


# ---------------------------------------------------------------------------
# Tensor samples / stats
# ---------------------------------------------------------------------------

def tensor_stats(t: torch.Tensor) -> Dict[str, float]:
    x = t.detach().float().flatten()
    if x.numel() == 0:
        return {"min": 0.0, "max": 0.0, "mean": 0.0, "std": 0.0, "abs_mean": 0.0}
    return {
        "min": float(x.min()),
        "max": float(x.max()),
        "mean": float(x.mean()),
        "std": float(x.std(unbiased=False)),
        "abs_mean": float(x.abs().mean()),
    }


def tensor_sample(t: torch.Tensor, rows: int = 8, cols: int = 16) -> Dict[str, Any]:
    x = t.detach().float()
    if x.dim() == 2:
        r, c = min(rows, x.shape[0]), min(cols, x.shape[1])
        vals = x[:r, :c].flatten().tolist()
        out = {"rows": r, "cols": c, "values": [round(v, 6) for v in vals]}
    else:
        flat = x.flatten()
        take = min(flat.numel(), rows * cols)
        out = {"rows": rows, "cols": cols,
               "values": [round(v, 6) for v in flat[:take].tolist()]}
    if x.numel() <= 2048:
        out["full"] = [round(v, 6) for v in x.flatten().tolist()]
        out["full_shape"] = list(x.shape)
    return out


def describe_tensor(name: str, t: torch.Tensor) -> Dict[str, Any]:
    return {
        "name": name,
        "short": name.split(".")[-1] if not name.endswith("weight") else
                 ".".join(name.split(".")[-2:]),
        "shape": list(t.shape),
        "params": int(t.numel()),
        "stats": tensor_stats(t),
        "sample": tensor_sample(t),
    }


# ---------------------------------------------------------------------------
# Static layer analysis
# ---------------------------------------------------------------------------

def _layer_spectral(model: TopoGPT2, layer_idx: int) -> Dict[str, Any]:
    """Dominant singular values, kappa, phase delta and quaternion norms."""
    rows: List[torch.Tensor] = []
    quat: Dict[str, List[float]] = {c: [] for c in "wxyz"}
    for name, mod in model.named_modules():
        if not isinstance(mod, QuaternionSpectralLayer):
            continue
        if not name.startswith(f"layers.{layer_idx}."):
            continue
        for c in "wxyz":
            kr = getattr(mod, f"kr_{c}").detach().float()
            ki = getattr(mod, f"ki_{c}").detach().float()
            quat[c].append(float(torch.sqrt(kr.pow(2) + ki.pow(2)).mean()))
            K = torch.complex(kr, ki)
            K = K.permute(2, 3, 0, 1).reshape(-1, K.shape[0] * K.shape[1])
            rows.append(K)
    if not rows:
        return {"singulars": [], "kappa": 0.0, "delta": 0.0,
                "quat_norms": {c: 0.0 for c in "wxyz"}}
    max_cols = max(r.shape[1] for r in rows)
    padded = [torch.nn.functional.pad(r, (0, max_cols - r.shape[1])) for r in rows]
    K = torch.cat(padded, dim=0)
    U, S, _ = torch.linalg.svd(K, full_matrices=False)
    nz = S[S > 1e-12]
    kappa = float(nz[0] / nz[-1]) if nz.numel() > 1 else 0.0

    g = torch.Generator().manual_seed(0)
    n_vecs = U.shape[1]
    delta = 0.0
    if n_vecs >= 2:
        i = torch.randint(0, n_vecs, (256,), generator=g)
        j = torch.randint(0, n_vecs, (256,), generator=g)
        j = torch.where(j == i, (j + 1) % n_vecs, j)
        for a, b in zip(i.tolist(), j.tolist()):
            ov = U[:, a].conj() @ U[:, b]
            ph = float(torch.atan2(ov.imag, ov.real))
            delta = max(delta, abs(ph / (2 * math.pi) - round(ph / (2 * math.pi))))
    return {
        "singulars": [float(x) for x in S[:8]],
        "kappa": kappa,
        "delta": float(delta),
        "quat_norms": {c: float(np.mean(v)) if v else 0.0
                       for c, v in quat.items()},
    }


def _group_of(name: str) -> str:
    if name.startswith("token_embed") or name.startswith("lm_head"):
        return "token_embed"
    if name.startswith("memory_tokens"):
        return "memory"
    parts = name.split(".")
    if len(parts) > 3 and parts[0] == "layers":
        tail = ".".join(parts[2:])
        if tail.startswith("topo_brain."):
            tail = tail[len("topo_brain."):]
        for key, group in (("norm1", "norm1"), ("norm2", "norm2"),
                           ("attn", "attn"), ("shared_expert", "shared"),
                           ("experts", "experts"), ("router", "router")):
            if tail.startswith(key):
                return group
    if name.startswith("final_norm"):
        return "norm"
    return "other"


def build_layer_blocks(model: TopoGPT2, layer_idx: int,
                       sd: Dict[str, torch.Tensor]) -> List[Dict[str, Any]]:
    prefix = f"layers.{layer_idx}."
    names = [n for n in sd if n.startswith(prefix)]
    blocks: List[Dict[str, Any]] = []

    def tensors_for(group: str, extra: str = "") -> List[Dict[str, Any]]:
        return [describe_tensor(n, sd[n]) for n in names
                if _group_of(n) == group and extra in n]

    def block(bid: str, kind: str, label: str, desc: str,
              group: str) -> Dict[str, Any]:
        ts = tensors_for(group)
        return {
            "id": bid, "kind": kind, "label": label, "desc": desc,
            "params": sum(t["params"] for t in ts), "tensors": ts,
        }

    blocks.append(block("norm1", "norm", "RMSNorm",
                        "Pre-norm before attention", "norm1"))
    attn = block("attn", "attention", "GQA attention",
                 "RoPE + sliding window + learnable temperature", "attn")
    attn["meta"] = {
        "heads": model.config.N_HEADS,
        "kv_heads": model.config.N_KV_HEADS if model.config.N_KV_HEADS > 0
        else max(1, model.config.N_HEADS // 4),
        "window": model.config.ATTN_WINDOW,
        "d_head": model.config.D_MODEL // model.config.N_HEADS,
    }
    blocks.append(attn)
    blocks.append(block("norm2", "norm", "RMSNorm",
                        "Pre-norm before the torus brain", "norm2"))
    shared = block("shared", "brain", "QuaternionTorusBrain",
                   "Shared spectral expert: torus FFT + message passing + readout",
                   "shared")
    blocks.append(shared)

    moe = block("moe", "moe", "Routed MoE",
                "Top-k SwiGLU experts + load-balancing router", "router")
    moe["experts"] = []
    for e in range(model.config.N_EXPERTS):
        ts = [describe_tensor(n, sd[n]) for n in names
              if f"topo_brain.experts.{e}." in n]
        moe["experts"].append({
            "index": e,
            "params": sum(t["params"] for t in ts),
            "tensors": ts,
        })
    blocks.append(moe)
    return blocks


# ---------------------------------------------------------------------------
# Live trace with hooks
# ---------------------------------------------------------------------------

def record_trace(model: TopoGPT2, tokenizer: BPETokenizer, prompt: str,
                 steps: int) -> Dict[str, Any]:
    model.eval()
    cap: Dict[str, Any] = {}
    handles = []

    def hook(name, fn):
        handles.append(fn)

    emb = model.token_embed
    hook("emb", emb.register_forward_hook(
        lambda m, i, o: cap.__setitem__("emb_norm", float(o[0, -1].norm()))))

    for li, layer in enumerate(model.layers):
        def pre(m, inp, li=li):
            cap.setdefault("in_norm", {})[li] = float(inp[0][0, -1].norm())
            cap.setdefault("hidden", {})[li] = inp[0][0, -1].float().tolist()

        def post(m, inp, out, li=li):
            cap.setdefault("out_norm", {})[li] = float(out[0][0, -1].norm())
            cap.setdefault("aux", {})[li] = float(out[1])

        hook(f"layer{li}.pre", layer.register_forward_pre_hook(pre))
        hook(f"layer{li}.post", layer.register_forward_hook(post))

        def rope_hook(m, inp, out, li=li):
            cap.setdefault("qk", {})[li] = (
                out[0].detach().float(), out[1].detach().float())

        hook(f"layer{li}.rope", layer.attn.rope.register_forward_hook(rope_hook))

        def router_hook(m, inp, out, li=li):
            cap.setdefault("router", {})[li] = out.detach().float()[-1]

        hook(f"layer{li}.router", layer.topo_brain.router.register_forward_hook(router_hook))

        def shared_hook(m, inp, out, li=li):
            cap.setdefault("shared_norm", {})[li] = float(out[0][0, -1].norm())
            cap.setdefault("recon", {})[li] = float(out[1])

        hook(f"layer{li}.shared",
             layer.topo_brain.shared_expert.register_forward_hook(shared_hook))

        for ei, expert in enumerate(layer.topo_brain.experts):
            def expert_hook(m, inp, out, li=li, ei=ei):
                if out.numel():
                    cap.setdefault("expert_norm", {}).setdefault(li, {})[ei] = \
                        float(out[-1].norm())
            hook(f"layer{li}.exp{ei}", expert.register_forward_hook(expert_hook))

    ids = tokenizer.encode(prompt)
    if not ids:
        ids = [tokenizer.eot_token()]
    steps_out: List[Dict[str, Any]] = []
    for step in range(steps):
        cap.clear()
        bx = torch.tensor([ids], dtype=torch.long)
        with torch.no_grad():
            logits, _aux, _ = model(bx)
        last = logits[0, -1].float()
        probs = torch.softmax(last, dim=-1)
        top_p, top_i = torch.topk(probs, 5)
        layers = []
        for li in range(len(model.layers)):
            q, k = cap["qk"][li]
            n_heads = q.shape[1]
            ent, maxw = [], []
            inv_temp = 1.0 / max(abs(float(model.layers[li].attn.temperature)), 1e-6)
            window = model.layers[li].attn.window_size
            S = k.shape[2]
            for h in range(n_heads):
                kvh = h % k.shape[1]
                scores = (q[0, h, -1] @ k[0, kvh].T) / math.sqrt(q.shape[-1])
                scores = scores * inv_temp
                lo = max(0, S - window) if window > 0 else 0
                if lo:
                    scores[:lo] = float("-inf")
                p = torch.softmax(scores, dim=-1)
                p = p[p > 0]
                ent.append(float(-(p * p.log()).sum() / math.log(max(len(p), 2))))
                maxw.append(float(p.max()))
            rl = cap["router"][li]
            share = torch.softmax(rl, dim=-1).tolist()
            layers.append({
                "in_norm": cap["in_norm"][li],
                "out_norm": cap["out_norm"][li],
                "shared_norm": cap["shared_norm"][li],
                "aux": cap["aux"][li],
                "recon": cap["recon"][li],
                "attn_entropy": ent,
                "attn_max": maxw,
                "expert_share": share,
                "expert_norm": [cap.get("expert_norm", {}).get(li, {}).get(e, 0.0)
                                for e in range(model.config.N_EXPERTS)],
                "router_logits": rl.tolist(),
                "hidden": cap["hidden"][li],
            })
        steps_out.append({
            "in_token": {
                "id": int(ids[-1]),
                "text": tokenizer.decode([ids[-1]]),
            },
            "top": [{"id": int(t), "text": tokenizer.decode([int(t)]),
                     "p": float(p)}
                    for t, p in zip(top_i.tolist(), top_p.tolist())],
            "layers": layers,
            "emb_norm": cap["emb_norm"],
        })
        ids.append(int(top_i[0]))
        if len(ids) > model.config.MAX_SEQ_LEN:
            ids = ids[-model.config.MAX_SEQ_LEN:]
    for h in handles:
        h.remove()
    prompt_tokens = [{"id": int(t), "text": tokenizer.decode([int(t)])}
                     for t in tokenizer.encode(prompt)]
    return {"prompt": prompt, "prompt_tokens": prompt_tokens,
            "steps": steps_out}


# ---------------------------------------------------------------------------
# Parameter map
# ---------------------------------------------------------------------------

def parameter_map(model: TopoGPT2) -> List[Dict[str, Any]]:
    buckets: Dict[str, int] = {}
    for name, p in model.named_parameters():
        if name.startswith("layers."):
            li = name.split(".")[1]
            g = _group_of(name)
            key = f"layer {int(li) + 1} · {g}"
        elif name.startswith("token_embed") or name.startswith("lm_head"):
            key = "token embedding (tied)"
        elif name.startswith("final_norm"):
            key = "final norm"
        elif name.startswith("memory_tokens"):
            key = "memory tokens"
        else:
            key = name.split(".")[0]
        buckets[key] = buckets.get(key, 0) + int(p.numel())
    return [{"name": k, "params": v}
            for k, v in sorted(buckets.items(), key=lambda kv: -kv[1])]


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--weights", default=str(REPO / "topogpt3.weights"))
    ap.add_argument("--checkpoint", default=None,
                    help="safetensors file or checkpoint dir (overrides --weights)")
    ap.add_argument("--scale", default="small")
    ap.add_argument(
        "--algebra",
        choices=("hamilton", "tying"),
        default="hamilton",
        help="spectral algebra of the model being exported",
    )
    ap.add_argument("--prompt", default="def fibonacci(n):")
    ap.add_argument("--steps", type=int, default=8)
    ap.add_argument("--no-trace", action="store_true")
    ap.add_argument("--template", default=str(REPO / "atlas" / "template.html"))
    ap.add_argument("--three", default=str(REPO / "atlas" / "vendor" / "three.min.js"),
                    help="Three.js UMD build inlined into the viewer")
    ap.add_argument("--out", default=str(REPO / "atlas" / "index.html"))
    ap.add_argument("--data-json", default=None,
                    help="optional JSON dump next to the HTML (debug)")
    args = ap.parse_args()

    torch.manual_seed(0)
    cfg = TopoGPT2Config(SCALE=args.scale, DEVICE="cpu")
    cfg.DROPOUT = 0.0
    cfg.SPECTRAL_ALGEBRA = args.algebra
    model = TopoGPT2(cfg).cpu()
    sd, source = load_weights(args)
    if sd:
        missing, unexpected = model.load_state_dict(sd, strict=False)
        print(f"[atlas] pesos: {source} | {len(sd)} tensores | "
              f"missing={len(missing)} unexpected={len(unexpected)}")
    else:
        print("[atlas] sin pesos: modelo random-init (solo arquitectura)")
    model.eval()
    sd = {k: v.detach().cpu() for k, v in model.state_dict().items()}

    config = model.config
    param_counts = parameter_count_breakdown(model)
    n_params = param_counts["total"]
    embed_params = param_counts["embedding"]

    layers = []
    for li in range(config.N_LAYERS):
        blocks = build_layer_blocks(model, li, sd)
        layers.append({
            "index": li,
            "params": sum(b["params"] for b in blocks),
            "blocks": blocks,
            "spectral": _layer_spectral(model, li),
        })

    param_map = parameter_map(model)
    data: Dict[str, Any] = {
        "meta": {
            "name": "TopoGPT3",
            "subtitle": "Quaternion-spectral language model",
            "generated": time.strftime("%Y-%m-%d %H:%M"),
            "source": source,
            "scale": config.SCALE,
            "params": {
                "total": int(n_params),
                "embed": embed_params,
                "spectral": param_counts["spectral"],
                "dense": param_counts["dense"],
                "convention": param_counts["convention"],
            },
            "config": {
                "n_layers": config.N_LAYERS,
                "d_model": config.D_MODEL,
                "n_heads": config.N_HEADS,
                "n_kv_heads": model.layers[0].attn.n_kv,
                "d_head": model.layers[0].attn.d_head,
                "vocab": config.VOCAB_SIZE,
                "n_experts": config.N_EXPERTS,
                "top_k": config.MOE_TOP_K,
                "attn_window": config.ATTN_WINDOW,
                "max_seq_len": config.MAX_SEQ_LEN,
                "torus_nodes": config.TORUS_RADIAL_BINS * config.TORUS_ANGULAR_BINS,
                "spectral_layers": config.NUM_SPECTRAL_LAYERS,
                "latent": int(config.D_MODEL * config.SPECTRAL_LATENT_RATIO),
                "spectral_algebra": config.SPECTRAL_ALGEBRA,
                "algebra_activations": "split",
                "algebra_block_n": 4,
            },
        },
        "layers": layers,
        "param_map": param_map,
    }

    if not args.no_trace:
        tokenizer = BPETokenizer()
        t0 = time.time()
        data["trace"] = record_trace(model, tokenizer, args.prompt, args.steps)
        print(f"[atlas] trace: {args.steps} pasos en {time.time() - t0:.1f}s")

    payload = json.dumps(data, separators=(",", ":"))
    if args.data_json:
        Path(args.data_json).write_text(payload, encoding="utf-8")
    template = Path(args.template).read_text(encoding="utf-8")
    marker = "__ATLAS_DATA__"
    if marker not in template:
        raise SystemExit(f"{args.template}: falta el marcador {marker}")
    # `<\/` es JSON valido y evita cerrar el <script> si un token contiene "</".
    inline = payload.replace("</", "<\\/")
    html = template.replace(marker, inline)
    three = Path(args.three)
    if three.exists():
        lib = three.read_text(encoding="utf-8").replace("</script>", "<\\/script>")
        html = html.replace("__THREE_JS__", lib)
        print(f"[atlas] Three.js inline: {three} ({len(lib) / 1024:.0f} KiB)")
    else:
        html = html.replace("__THREE_JS__", "")
    Path(args.out).write_text(html, encoding="utf-8")
    print(f"[atlas] escrito {args.out} "
          f"({Path(args.out).stat().st_size / 1024:.0f} KiB, "
          f"data {len(payload) / 1024:.0f} KiB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
