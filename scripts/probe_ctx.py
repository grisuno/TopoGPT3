#!/usr/bin/env python3
"""Memory / context probe for TopoGPT3 training steps (B=1).

Runs N fwd+bwd+optimizer steps on random tokens with the same model build,
AMP dtype, GradScaler and optimizer the curriculum trainer uses, and reports
peak `max_memory_allocated` / `max_memory_reserved` and tokens/s.

Single measurement:
    python scripts/probe_ctx.py --device cuda:0 --seq-len 4096
Binary search for the largest trainable context (each trial in a fresh
subprocess so allocator fragmentation from an OOM never leaks):
    python scripts/probe_ctx.py --device cuda:0 --binary-search --lo 256 --hi 65536
Append the result to a JSON file keyed by label:
    ... --save plans/baseline.json --label baseline_3060

All memory/speed claims in plans/ must come from this script.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

os.environ.setdefault("CUDA_DEVICE_ORDER", "PCI_BUS_ID")
os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

MIB = 1024 * 1024


def _build(args):
    import torch

    from topogpt3.model import TopoGPT2
    from topogpt3.train import TopoGPT3Config, apply_gauss_patch, build_optimizer

    cfg3 = TopoGPT3Config(SCALE=args.scale)
    cfg3.DEVICE = args.device
    cfg3.GRADIENT_CHECKPOINTING = not args.no_grad_ckpt
    cfg3.BRAIN_CHUNK = args.brain_chunk
    cfg3.ATTN_BACKEND = args.attn_backend
    cfg3.OPTIM = args.optim
    cfg3.LEARNING_RATE = 1e-4
    if cfg3.USE_GAUSS_COMPLEX_MULT:
        apply_gauss_patch()
    cfg = cfg3.build_topogpt2_config(args.seq_len, attn_window=args.attn_window)
    if args.attn_window == 0:
        cfg.ATTN_WINDOW = 0
    for kv in args.override or []:
        k, v = kv.split("=", 1)
        setattr(cfg, k, type(getattr(cfg, k))(v))
    torch.manual_seed(0)
    model = TopoGPT2(cfg).to(args.device)
    opt = build_optimizer(model, cfg3)
    scaler = torch.amp.GradScaler("cuda", enabled=True)
    return cfg, model, opt, scaler


def _loss(model, cfg, bx, by, args):
    import torch.nn.functional as F

    if args.chunk_ce == "on":
        from topogpt3.losses import chunked_head_ce

        hidden, aux = model(bx, return_hidden=True)[:2]
        loss_sum, _, n_tok = chunked_head_ce(hidden, by, model.lm_head,
                                             chunk=args.ce_chunk)
        lm = loss_sum / n_tok
    else:
        logits, aux, _ = model(bx)
        lm = F.cross_entropy(logits.view(-1, cfg.VOCAB_SIZE), by.view(-1))
        _ = logits.argmax(dim=-1)
    return lm + cfg.AE_RECON_WEIGHT * aux


def run_once(args) -> dict:
    """Measure one (device, seq_len) configuration in this process."""
    import torch

    dev = torch.device(args.device)
    torch.cuda.set_device(dev)
    cfg, model, opt, scaler = _build(args)
    model.train()
    gen = torch.Generator().manual_seed(1)
    torch.cuda.reset_peak_memory_stats(dev)
    torch.cuda.synchronize(dev)
    times = []
    for _ in range(args.steps):
        bx = torch.randint(0, cfg.VOCAB_SIZE, (1, args.seq_len), generator=gen).to(dev)
        by = torch.randint(0, cfg.VOCAB_SIZE, (1, args.seq_len), generator=gen).to(dev)
        t0 = time.perf_counter()
        with torch.amp.autocast(device_type="cuda", dtype=torch.float16):
            loss = _loss(model, cfg, bx, by, args)
        scaler.scale(loss).backward()
        scaler.unscale_(opt)
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        scaler.step(opt)
        scaler.update()
        opt.zero_grad(set_to_none=True)
        torch.cuda.synchronize(dev)
        times.append(time.perf_counter() - t0)
    steady = times[1:] if len(times) > 1 else times
    return {
        "ok": True,
        "device": args.device,
        "gpu": torch.cuda.get_device_name(dev),
        "seq_len": args.seq_len,
        "scale": args.scale,
        "attn_window": cfg.ATTN_WINDOW,
        "chunk_ce": args.chunk_ce,
        "ce_chunk": args.ce_chunk if args.chunk_ce == "on" else 0,
        "grad_ckpt": cfg.GRADIENT_CHECKPOINTING,
        "brain_chunk": cfg.BRAIN_CHUNK,
        "attn_backend": cfg.ATTN_BACKEND,
        "optim": args.optim,
        "overrides": args.override or [],
        "peak_alloc_mib": round(torch.cuda.max_memory_allocated(dev) / MIB, 1),
        "peak_reserved_mib": round(torch.cuda.max_memory_reserved(dev) / MIB, 1),
        "step_s": round(sum(steady) / len(steady), 4),
        "tokens_per_s": round(args.seq_len / (sum(steady) / len(steady)), 1),
        "loss": round(float(loss.item()), 4),
        "torch": torch.__version__,
    }


def _child_cmd(args, seq_len: int) -> list[str]:
    cmd = [sys.executable, __file__, "--device", args.device, "--seq-len", str(seq_len),
           "--scale", args.scale, "--attn-window", str(args.attn_window),
           "--chunk-ce", args.chunk_ce, "--ce-chunk", str(args.ce_chunk),
           "--steps", str(args.steps), "--brain-chunk", str(args.brain_chunk),
           "--attn-backend", args.attn_backend, "--optim", args.optim, "--json"]
    if args.no_grad_ckpt:
        cmd.append("--no-grad-ckpt")
    for kv in args.override or []:
        cmd += ["--override", kv]
    return cmd


def trial(args, seq_len: int) -> dict:
    """Run one measurement in a fresh subprocess; OOM -> ok=False."""
    p = subprocess.run(_child_cmd(args, seq_len), capture_output=True, text=True,
                       timeout=args.timeout, check=False)
    for line in reversed(p.stdout.strip().splitlines()):
        if line.startswith("{"):
            return json.loads(line)
    tail = (p.stderr or "").strip().splitlines()[-3:]
    oom = any("out of memory" in t.lower() or "OutOfMemory" in t for t in tail)
    return {"ok": False, "seq_len": seq_len, "oom": oom, "error": " | ".join(tail)}


def binary_search(args) -> dict:
    """Largest seq_len (multiple of --granularity) in [lo, hi] that trains."""
    g = args.granularity
    lo, hi = args.lo // g, args.hi // g
    best, trials = None, []
    while lo <= hi:
        mid = (lo + hi) // 2
        r = trial(args, mid * g)
        trials.append({k: r.get(k) for k in ("seq_len", "ok", "peak_alloc_mib",
                                             "peak_reserved_mib", "tokens_per_s", "oom")})
        print(json.dumps(trials[-1]), file=sys.stderr, flush=True)
        if r["ok"]:
            best, lo = r, mid + 1
        elif r.get("oom"):
            hi = mid - 1
        else:
            raise RuntimeError(f"non-OOM failure at seq_len={mid * g}: {r['error']}")
    return {"max_seq_len": best["seq_len"] if best else None, "at_max": best,
            "trials": trials, "granularity": g}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--device", default="cuda:0")
    ap.add_argument("--seq-len", type=int, default=1024)
    ap.add_argument("--scale", default="small")
    ap.add_argument("--attn-window", type=int, default=128,
                    help="0 = full attention; default = trainer's max(PROGRESSIVE_WINDOW)")
    ap.add_argument("--chunk-ce", choices=["on", "off"], default="off")
    ap.add_argument("--ce-chunk", type=int, default=1024)
    ap.add_argument("--no-grad-ckpt", action="store_true")
    ap.add_argument("--brain-chunk", type=int, default=0,
                    help="QuaternionTorusBrain token chunk (0 = whole sequence)")
    ap.add_argument("--attn-backend", default="block", choices=["block", "flex", "dense"])
    ap.add_argument("--optim", default="adamw", choices=["adamw", "adamw8bit"])
    ap.add_argument("--override", action="append", help="TopoGPT2Config KEY=VALUE")
    ap.add_argument("--steps", type=int, default=3)
    ap.add_argument("--json", action="store_true", help="single JSON line on stdout")
    ap.add_argument("--binary-search", action="store_true")
    ap.add_argument("--lo", type=int, default=256)
    ap.add_argument("--hi", type=int, default=65536)
    ap.add_argument("--granularity", type=int, default=256)
    ap.add_argument("--timeout", type=int, default=1800)
    ap.add_argument("--save", default=None, help="JSON file to merge the result into")
    ap.add_argument("--label", default=None, help="key under which --save stores it")
    args = ap.parse_args()

    if args.binary_search:
        result = binary_search(args)
    elif args.json:
        result = run_once(args)
        print(json.dumps(result))
        return 0
    else:
        result = trial(args, args.seq_len)

    print(json.dumps(result, indent=2))
    if args.save:
        path = Path(args.save)
        data = json.loads(path.read_text()) if path.exists() else {}
        data[args.label or f"{args.device}_{args.seq_len}"] = result
        path.write_text(json.dumps(data, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
