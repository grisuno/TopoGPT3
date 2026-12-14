#!/usr/bin/env python3
"""Record real TopoGPT3 passes into the Neural Atlas data format.

Loads topogpt3.weights (TG3W), runs greedy completions on the GPT-2 BPE
tokenizer and writes data/config.json, shapes.json, crops.json/.bin and one
recording (JSON + little-endian fp16) per example prompt.

Usage:
    python atlas/neural-atlas/scripts/record_topogpt3.py
    python atlas/neural-atlas/scripts/record_topogpt3.py --checkpoint checkpoints_topogpt3/last
    python atlas/neural-atlas/scripts/record_topogpt3.py --tokens 3
"""

from __future__ import annotations

import argparse
import json
import math
import struct
import sys
from pathlib import Path

import numpy as np
import torch

HERE = Path(__file__).resolve()
REPO = HERE.parents[3]
DATA = REPO / "atlas" / "neural-atlas" / "data"
sys.path.insert(0, str(REPO))

from topogpt3.model import BPETokenizer, TopoGPT2, TopoGPT2Config  # noqa: E402

EXAMPLES = {
    "fox": "The quick brown fox",
    "sky": "A rainbow appears when",
    "france": "The capital of France is",
    "network": "A neural network is",
}


def load_tg3w(path: Path) -> dict[str, torch.Tensor]:
    out: dict[str, torch.Tensor] = {}
    with open(path, "rb") as f:
        if f.read(4) != b"TG3W":
            raise ValueError(f"{path}: not a TG3W file")
        _version, n = struct.unpack("<II", f.read(8))
        for _ in range(n):
            name_len = struct.unpack("<I", f.read(4))[0]
            name = f.read(name_len).decode("utf-8")
            ndim = struct.unpack("<I", f.read(4))[0]
            dims = struct.unpack("<" + "I" * ndim, f.read(4 * ndim))
            count = int(np.prod(dims)) if dims else 1
            arr = np.frombuffer(f.read(4 * count), dtype="<f4").copy()
            out[name] = torch.from_numpy(arr).reshape(dims)
    return out


def f16(values) -> np.ndarray:
    return np.asarray(values, dtype=np.float32).astype("<f2")


def sample(t: torch.Tensor, rows: int = 16, cols: int = 16) -> list[float]:
    x = t.detach().float()
    if x.dim() == 1:
        return x.flatten()[: rows * cols].tolist()
    x = x.reshape(x.shape[0], -1)
    r, c = min(rows, x.shape[0]), min(cols, x.shape[1])
    return x[:r, :c].flatten().tolist()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--weights", default=str(REPO / "topogpt3.weights"))
    ap.add_argument(
        "--checkpoint",
        default=None,
        help="safetensors file or checkpoint dir (overrides --weights)",
    )
    ap.add_argument("--scale", default="small")
    ap.add_argument(
        "--algebra",
        choices=("hamilton", "tying"),
        default="hamilton",
        help="spectral algebra of the model being recorded",
    )
    ap.add_argument("--tokens", type=int, default=4, help="generated tokens per example")
    ap.add_argument("--out", default=str(DATA))
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    torch.manual_seed(0)
    cfg = TopoGPT2Config(SCALE=args.scale, DEVICE="cpu")
    cfg.DROPOUT = 0.0
    cfg.SPECTRAL_ALGEBRA = args.algebra
    model = TopoGPT2(cfg).cpu()
    if args.checkpoint:
        from safetensors.torch import load_file

        ckpt = Path(args.checkpoint)
        if ckpt.is_dir():
            ckpt = ckpt / "model.safetensors"
        sd = load_file(str(ckpt))
        source = str(ckpt)
    else:
        sd = load_tg3w(Path(args.weights))
        source = args.weights
    missing, unexpected = model.load_state_dict(sd, strict=False)
    print(
        f"[record] weights {source}: missing={len(missing)} "
        f"unexpected={len(unexpected)}"
    )
    model.eval()

    D = cfg.D_MODEL
    N = cfg.N_LAYERS
    E = cfg.N_EXPERTS
    K = cfg.MOE_TOP_K
    H = cfg.N_HEADS
    KV = cfg.N_KV_HEADS
    DH = cfg.D_HEAD
    WIDTH = model.layers[0].topo_brain.experts[0].gate_proj.weight.shape[0]
    SHARED = model.layers[0].topo_brain.shared_expert.readout[0].weight.shape[0]
    VOCAB = cfg.VOCAB_SIZE
    WINDOW = cfg.ATTN_WINDOW
    tokenizer = BPETokenizer()

    # --- tensor inventory -------------------------------------------------
    # Exact parameter counts, independent of the display shapes below (some
    # entries concatenate quaternion components or show a single kernel).
    layer0 = model.layers[0]
    counts = {
        "embed": model.token_embed.weight.numel(),
        "final_norm": model.final_norm.weight.numel(),
        "memory": model.memory_tokens.numel(),
        "attention_per_layer": sum(p.numel() for p in layer0.attn.parameters()),
        "shared_per_layer": sum(p.numel() for p in layer0.topo_brain.shared_expert.parameters()),
        "router_per_layer": layer0.topo_brain.router.weight.numel(),
        "norm_per_layer": sum(p.numel() for p in layer0.norm1.parameters())
        + sum(p.numel() for p in layer0.norm2.parameters()),
        "expert": sum(p.numel() for p in layer0.topo_brain.experts[0].parameters()),
        "experts_per_layer": sum(p.numel() for p in layer0.topo_brain.experts.parameters()),
    }
    shapes = {
        "bookends": {
            "embed_tokens": [VOCAB, D],
            "lm_head": [VOCAB, D],
            "memory_tokens": [1, cfg.N_MEMORY_TOKENS, D],
            "final_norm.weight": [D],
        },
        "attention": {
            "attn.q_proj": [D, D],
            "attn.k_proj": [KV * DH, D],
            "attn.v_proj": [KV * DH, D],
            "attn.o_proj": [D, D],
            "attn.temperature": [1],
        },
        "brain": {
            "norm1.weight": [D],
            "norm2.weight": [D],
            "topo_brain.router": [E, D],
            "topo_brain.shared_expert.node_embed": [cfg.N_TORUS_NODES, D],
            "topo_brain.shared_expert.edge_quat": [4, 4],
            "topo_brain.shared_expert.torus_proj.0": [64, 64],
            "topo_brain.shared_expert.torus_proj.2": [4, D],
            "topo_brain.shared_expert.node_net": [64, 64],
            "topo_brain.shared_expert.readout.0": [SHARED, D],
            "topo_brain.shared_expert.readout.2": [D, SHARED],
            "topo_brain.shared_expert.spectral_ae.enc_proj": [32, 4 * 64],
            "topo_brain.shared_expert.spectral_ae.dec_proj": [64, 4 * 32],
            "topo_brain.shared_expert.spectral_ae.torus_spectral.0": [64, 64],
        },
        "experts": {
            "topo_brain.experts.gate_proj": [WIDTH, D],
            "topo_brain.experts.up_proj": [WIDTH, D],
            "topo_brain.experts.down_proj": [D, WIDTH],
        },
        "counts": counts,
    }

    # --- weight samples ---------------------------------------------------
    crop_sources: dict[str, list[torch.Tensor]] = {
        "embed_tokens": [model.token_embed.weight],
        "lm_head": [model.token_embed.weight],
        "memory_tokens": [model.memory_tokens.reshape(-1)],
        "final_norm.weight": [model.final_norm.weight],
        "attn.q_proj": [model.layers[0].attn.q_proj.weight],
        "attn.k_proj": [model.layers[0].attn.k_proj.weight],
        "attn.v_proj": [model.layers[0].attn.v_proj.weight],
        "attn.o_proj": [model.layers[0].attn.o_proj.weight],
        "attn.temperature": [model.layers[0].attn.temperature.reshape(1)],
        "norm1.weight": [model.layers[0].norm1.weight],
        "norm2.weight": [model.layers[0].norm2.weight],
        "topo_brain.router": [model.layers[0].topo_brain.router.weight],
        "topo_brain.shared_expert.node_embed": [model.layers[0].topo_brain.shared_expert.node_embed],
        "topo_brain.shared_expert.edge_quat": [model.layers[0].topo_brain.shared_expert.edge_quat],
        "topo_brain.shared_expert.torus_proj.0": [
            getattr(model.layers[0].topo_brain.shared_expert.torus_proj[0], f"W{c}").weight
            for c in "wxyz"
        ],
        "topo_brain.shared_expert.torus_proj.2": [model.layers[0].topo_brain.shared_expert.torus_proj[2].weight],
        "topo_brain.shared_expert.node_net": [
            getattr(model.layers[0].topo_brain.shared_expert.node_net, f"W{c}").weight for c in "wxyz"
        ],
        "topo_brain.shared_expert.readout.0": [model.layers[0].topo_brain.shared_expert.readout[0].weight],
        "topo_brain.shared_expert.readout.2": [model.layers[0].topo_brain.shared_expert.readout[2].weight],
        "topo_brain.shared_expert.spectral_ae.enc_proj": [
            getattr(model.layers[0].topo_brain.shared_expert.spectral_ae.enc_proj, f"W{c}").weight
            for c in "wxyz"
        ],
        "topo_brain.shared_expert.spectral_ae.dec_proj": [
            getattr(model.layers[0].topo_brain.shared_expert.spectral_ae.dec_proj, f"W{c}").weight
            for c in "wxyz"
        ],
        "topo_brain.shared_expert.spectral_ae.torus_spectral.0": [
            model.layers[0].topo_brain.shared_expert.spectral_ae.torus_spectral[0].kr_w
        ],
        "topo_brain.experts.gate_proj": [model.layers[0].topo_brain.experts[0].gate_proj.weight],
        "topo_brain.experts.up_proj": [model.layers[0].topo_brain.experts[0].up_proj.weight],
        "topo_brain.experts.down_proj": [model.layers[0].topo_brain.experts[0].down_proj.weight],
        "attn.q_proj[0]": [model.layers[0].attn.q_proj.weight[0]],
        "topo_brain.router[0]": [model.layers[0].topo_brain.router.weight[0]],
        "topo_brain.shared_expert.torus_proj.2[0]": [
            model.layers[0].topo_brain.shared_expert.torus_proj[2].weight[0]
        ],
    }
    crops, blob = {}, []
    for key, tensors in crop_sources.items():
        if len(tensors) == 1 and tensors[0].dim() >= 2:
            values, rows, cols = sample(tensors[0]), None, None
            x = tensors[0].detach().float().reshape(tensors[0].shape[0], -1)
            rows, cols = min(16, x.shape[0]), min(16, x.shape[1])
            values = x[:rows, :cols].flatten().tolist()
        else:
            cols = max(t.numel() if t.dim() == 1 else t.reshape(t.shape[0], -1).shape[1] for t in tensors)
            cols = min(cols, 256)
            chunks = []
            for t in tensors:
                flat = t.detach().float().flatten().tolist()
                chunks.extend(flat[:cols])
            values = chunks
            rows, cols = len(tensors), cols
        crops[key] = [len(blob), rows, cols]
        blob.extend(values)
    f16(blob).tofile(out / "crops.bin")
    (out / "crops.json").write_text(json.dumps(crops, indent=1) + "\n")

    # --- model configuration ---------------------------------------------
    config = {
        "architectures": ["TopoGPT3ForCausalLM"],
        "model_type": "topogpt3",
        "name": "TopoGPT3",
        "text_config": {
            "model_type": "topogpt3_text",
            "hidden_size": D,
            "num_hidden_layers": N,
            "num_attention_heads": H,
            "num_key_value_heads": KV,
            "head_dim": DH,
            "vocab_size": VOCAB,
            "num_experts": E,
            "num_experts_per_tok": K,
            "moe_intermediate_size": WIDTH,
            "shared_expert_intermediate_size": SHARED,
            "layer_types": ["full_attention"] * N,
            "max_position_embeddings": cfg.MAX_SEQ_LEN,
            "rms_norm_eps": 1e-6,
            "rope_theta": 10000.0,
            "attention_window": WINDOW,
            "tie_word_embeddings": True,
            "torus_nodes": cfg.N_TORUS_NODES,
            "torus_radial_bins": cfg.TORUS_RADIAL_BINS,
            "torus_angular_bins": cfg.TORUS_ANGULAR_BINS,
            "spectral_layers": cfg.NUM_SPECTRAL_LAYERS,
            "spectral_latent_dim": cfg.SPECTRAL_LATENT_DIM,
            "spectral_algebra": cfg.SPECTRAL_ALGEBRA,
            "algebra_activations": "split",
            "algebra_block_n": 4,
            "memory_tokens": cfg.N_MEMORY_TOKENS,
        },
        "tie_word_embeddings": True,
    }
    (out / "config.json").write_text(json.dumps(config, indent=2) + "\n")
    (out / "shapes.json").write_text(json.dumps(shapes, indent=2) + "\n")

    # --- recordings -------------------------------------------------------
    captures: dict = {}
    handles = []

    def hook(handle):
        handles.append(handle)

    for li, layer in enumerate(model.layers):
        def pre(m, inp, li=li):
            captures.setdefault("in", {})[li] = inp[0][0, -1].detach().float().clone()

        def post(m, inp, out, li=li):
            captures.setdefault("out", {})[li] = out[0][0, -1].detach().float().clone()

        hook(layer.register_forward_pre_hook(pre))
        hook(layer.register_forward_hook(post))

        def attn_post(m, inp, out, li=li):
            captures.setdefault("attn", {})[li] = out[0][0, -1].detach().float().clone()

        hook(layer.attn.register_forward_hook(attn_post))

        def rope_hook(m, inp, out, li=li):
            captures.setdefault("qk", {})[li] = (out[0].detach().float(), out[1].detach().float())

        hook(layer.attn.rope.register_forward_hook(rope_hook))

        def router_hook(m, inp, out, li=li):
            captures.setdefault("router", {})[li] = out.detach().float()[-1].clone()

        hook(layer.topo_brain.router.register_forward_hook(router_hook))

        def shared_hook(m, inp, out, li=li):
            captures.setdefault("shared", {})[li] = out[0][0, -1].detach().float().clone()

        hook(layer.topo_brain.shared_expert.register_forward_hook(shared_hook))

        for ei, expert in enumerate(layer.topo_brain.experts):
            def expert_hook(m, inp, out, li=li, ei=ei):
                if out.numel():
                    captures.setdefault("expert", {}).setdefault(li, {})[ei] = (
                        out[-1].detach().float().clone()
                    )

            hook(expert.register_forward_hook(expert_hook))

    def hook_final(m, inp, out):
        captures["final"] = out[0, -1].detach().float().clone()

    hook(model.final_norm.register_forward_hook(hook_final))

    manifest = {}
    for name, prompt in EXAMPLES.items():
        ids = tokenizer.encode(prompt)
        steps = []
        values = []
        offset = 0
        full = list(ids)
        for step in range(len(ids) + args.tokens):
            captures.clear()
            bx = torch.tensor([full[: step + 1]], dtype=torch.long)
            with torch.no_grad():
                logits, _aux, _ = model(bx)
            last = logits[0, -1].float()
            probs = torch.softmax(last, dim=-1)
            top_p, top_i = torch.topk(probs, 10)
            top_logit = float(last[top_i[0]])
            partition = [
                float(torch.exp((last - top_logit) / t).sum()) for t in (0.5, 1.0, 1.5, 2.0)
            ]
            choices = [
                [int(t), tokenizer.decode([int(t)]), float(p), float(last[t])]
                for t, p in zip(top_i.tolist(), top_p.tolist())
            ]
            rows = (full + [tokenizer.eot_token()] * 16)[:16]
            step_values = model.token_embed.weight[full[-1]].detach().float().tolist()
            for li in range(N):
                x = captures["in"][li]
                x1 = captures["attn"][li]
                x2 = captures["out"][li]
                q, k = captures["qk"][li]
                inv_temp = 1.0 / max(abs(float(model.layers[li].attn.temperature)), 1e-6)
                S = k.shape[2]
                memory = []
                for h in range(H):
                    kvh = h % k.shape[1]
                    scores = (q[0, h, -1] @ k[0, kvh].T) / math.sqrt(q.shape[-1])
                    scores = scores * inv_temp
                    if WINDOW > 0 and S > WINDOW:
                        scores[: S - WINDOW] = float("-inf")
                    p = torch.softmax(scores, dim=-1)
                    memory.extend(p.tolist())
                rl = captures["router"][li]
                rp = torch.softmax(rl, dim=-1)
                scores_k, ids_k = torch.topk(rp, K)
                scores_k = scores_k / scores_k.sum().clamp(min=1e-9)
                shared = captures["shared"][li]
                routed = torch.zeros_like(shared)
                for r, eid in enumerate(ids_k.tolist()):
                    routed += scores_k[r] * captures.get("expert", {}).get(li, {}).get(
                        eid, torch.zeros_like(shared)
                    )
                frac = float(shared.norm() / (shared.norm() + routed.norm() + 1e-9))
                d_attn = x1 - x
                d_moe = x2 - x1
                attn_update = float(d_attn.abs().mean()) or 1.0
                moe_update = float(d_moe.abs().mean()) or 1.0
                samples = []
                for r in range(K + 1):
                    if r < K:
                        e = model.layers[li].topo_brain.experts[int(ids_k[r])]
                        g = e.gate_proj.weight[0, :8]
                        u = e.up_proj.weight[0, :8]
                        dn = e.down_proj.weight[0, :8]
                    else:
                        se = model.layers[li].topo_brain.shared_expert
                        g = se.torus_proj[2].weight[0, :8]
                        u = se.readout[0].weight[0, :8]
                        dn = se.readout[2].weight[0, :8]
                    samples.extend(g.tolist() + u.tolist() + dn.tolist())
                step_values.extend(x.tolist())
                step_values.extend(x2.tolist())
                step_values.extend((d_attn / attn_update).tolist()[:4])
                step_values.extend((d_moe / moe_update).tolist()[:4])
                step_values.append(frac)
                step_values.extend(ids_k.tolist())
                step_values.extend(scores_k.tolist())
                step_values.extend(rl.tolist())
                step_values.extend(memory)
                step_values.extend(samples)
                step_values.extend(x[:4].tolist())
                step_values.append(attn_update)
                step_values.append(moe_update)
            step_values.extend(captures["final"].tolist())
            step_values.extend([0.0] * D)
            step_values.extend(model.token_embed.weight[int(top_i[0])].detach().float().tolist())
            expected = 4 * D + N * (
                2 * D + 8 + 1 + 2 * K + E + H * (step + 1) + (K + 1) * 24 + 6
            )
            assert len(step_values) == expected, (len(step_values), expected)
            values.extend(step_values)
            steps.append(
                {
                    "id": int(full[-1]),
                    "text": tokenizer.decode([full[-1]]),
                    "choices": choices,
                    "rows": [int(r) for r in rows],
                    "partition": partition,
                    "offset": offset,
                }
            )
            offset += len(step_values)
            full.append(int(top_i[0]))
            if len(full) >= cfg.MAX_SEQ_LEN:
                break
        f16(values).tofile(out / f"{name}.bin")
        (out / f"{name}.json").write_text(
            json.dumps(
                {"prompt": prompt, "count": len(ids), "steps": steps},
                separators=(",", ":"),
            )
        )
        manifest[name] = [prompt, args.tokens]
        print(f"[record] {name}: {len(steps)} steps, {len(values)} values")

    for h in handles:
        h.remove()
    (REPO / "atlas" / "neural-atlas" / "scripts" / "examples.json").write_text(
        json.dumps(manifest, indent=2) + "\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
