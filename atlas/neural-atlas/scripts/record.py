"""Record short, untemplated completions from an MLX Qwen4-35B-A3B checkpoint.

This is a CPU-only, single-sequence reference implementation. It reads just
the requested n-gram rows and selected experts, and never loads the vision
tower. Linear algebra and the recurrent state use float32. See README.md for
the model sources, trace layout and reproduction steps.
"""
import argparse
import base64
import ctypes
import json
import math
import mmap
import os
import subprocess
from pathlib import Path
import struct
import time

import numpy as np
from tokenizers import Tokenizer

ROOT = Path(__file__).resolve().parents[1]
EOS = 248044
# Qwen4's three SplitMix64 multipliers for layer 2 (seed 1234).
MUL = [23703573157769, 20109073645365, 8052911324071]
EPSILON = 1e-6


def ensure_kernel():
    build = ROOT / ".cache"
    build.mkdir(exist_ok=True)
    lib, src = build / "q4.so", ROOT / "scripts/q4.c"
    if not lib.exists() or lib.stat().st_mtime < src.stat().st_mtime:
        subprocess.run([os.getenv("CC", "cc"), "-O3", "-ffast-math", "-fPIC",
                        "-shared", str(src), "-o", str(lib)], check=True)


def bf16(x):
    return (x.astype(np.uint32) << 16).view(np.float32)


class Checkpoint:
    """Read-only, memory-mapped safetensors with MLX group-64 quantization."""

    def __init__(self, path):
        ensure_kernel()
        self.tokenizer = Tokenizer.from_file(str(path / "tokenizer.json"))
        self.arrays = {}
        for p in sorted(path.glob("model-*.safetensors")):
            with p.open("rb") as f:
                n = struct.unpack("<Q", f.read(8))[0]
                header = json.loads(f.read(n))
                buf = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
            for name, info in header.items():
                if name == "__metadata__":
                    continue
                dtype = {"U32": "<u4", "BF16": "<u2"}[info["dtype"]]
                array = np.ndarray(info["shape"], dtype, buf, n + 8 + info["data_offsets"][0])
                assert array.nbytes == info["data_offsets"][1] - info["data_offsets"][0]
                self.arrays[name] = array
        self.matvec = ctypes.CDLL(str(ROOT / ".cache/q4.so")).matvec
        self.matvec.argtypes = [ctypes.c_void_p]*4 + [ctypes.c_int]*2 + [ctypes.c_void_p]
        self.matvec.restype = None

    def quantized(self, name, index=...):
        return [self.arrays[name+"."+s][index] for s in ("weight", "scales", "biases")]

    def get(self, name):
        x = self.arrays[name]
        assert x.dtype == np.uint16
        return bf16(x)

    def rows(self, name, index):
        if name + ".scales" not in self.arrays:
            return bf16(self.arrays[name+".weight"][index])
        w, s, b = self.quantized(name, index)
        codes = ((w[..., None] >> np.arange(0, 32, 4, dtype=np.uint32)) & 15)
        codes = codes.reshape(*s.shape, 64).astype(np.float32)
        return (codes * bf16(s)[..., None] + bf16(b)[..., None]).reshape(*s.shape[:-1], -1)

    def project(self, name, vector, expert=...):
        x = np.ascontiguousarray(vector.ravel(), dtype=np.float32)
        if name+".scales" not in self.arrays:
            return self.get(name+".weight") @ x
        w, scales, biases = self.quantized(name, expert)
        rows, width = w.shape
        assert x.size == width*8 <= 8192 and width % 8 == 0
        assert scales.shape == biases.shape == (rows, width//8)
        y = np.empty(rows, dtype=np.float32)
        self.matvec(w.ctypes.data, scales.ctypes.data, biases.ctypes.data,
                    x.ctypes.data, rows, x.size, y.ctypes.data)
        return y

    def audit(self):
        """Compare the packed CPU kernel against explicitly unpacked rows."""
        rng = np.random.default_rng(42)
        for name, n, idx in [
            ("model.layers.0.attn_hyper_connection.input_mix_weight_down", 8192, ...),
            ("model.layers.12.mlp.switch_mlp.down_proj", 512, 172),
            ("model.layers.39.self_attn.q_proj", 2048, ...),
        ]:
            x = rng.standard_normal(n, dtype=np.float32)
            direct = self.rows(name, slice(17) if idx is ... else (idx, slice(17))) @ x
            packed = self.project(name, x, idx)[:17]
            np.testing.assert_allclose(direct, packed, atol=3e-5, rtol=2e-5)

    def inventory(self, dest):
        """Write the logical (unpacked) tensor shapes once per layer type."""
        counts, patches, raw = {}, {}, bytearray()
        for name, array in sorted(self.arrays.items()):
            if name.endswith((".scales", ".biases")):
                continue
            shape = list(array.shape)
            if array.dtype == np.uint32:
                shape[-1] *= 8
            group, key = "bookends", name.removeprefix("model.")
            if key.startswith("layers."):
                _, layer, key = key.split(".", 2)
                if key.startswith("ple."):
                    group = "ple"
                elif int(layer) not in (0, 3):
                    continue
                elif key.startswith(("self_attn.", "linear_attn.")):
                    group = "sparse" if layer == "3" else "delta"
                elif int(layer) == 3:
                    continue
                else:
                    group = "common"
            elif key.startswith("vision_tower."):
                group, key = "vision", key[13:]
                if key.startswith("blocks."):
                    if not key.startswith("blocks.0."):
                        continue
                    key = key.replace("blocks.0.", "blocks.*.")
            counts.setdefault(group, {})[key.removesuffix(".weight")] = shape
        # Real 16 x 16 crops of learned matrices. Each layer has its own
        # samples. For routed tensors store expert 0 as a fixed reference.
        for name, arr in sorted(self.arrays.items()):
            if not name.endswith((".weight", ".A_log", ".dt_bias")) or "vision_tower" in name:
                continue
            name = name.removesuffix(".weight")
            if arr.ndim == 1:
                # Pack up to 256 consecutive vector entries into a grid.
                sample = bf16(arr[:256]).reshape(-1, 16)
            elif "conv1d" in name:
                sample = bf16(arr[:16, :, 0])
            elif arr.ndim == 3:
                sample = self.rows(name, (0, slice(16)))[:, :16]
            else:
                sample = self.rows(name, slice(16))[:, :16]
            key = name.removeprefix("model.")
            patches[key] = [len(raw)//2, *sample.shape]
            raw.extend(sample.astype("<f2").tobytes())
            # The matching 2,048-value inputs are part of every recording.
            # Keep one full row to make the linear transform inspectable.
            if key.endswith((".in_proj_qkv", ".q_proj", ".mlp.gate", ".shared_expert_gate")):
                row = self.rows(name, 0)
                assert row.shape == (2048,)
                patches[key+"[0]"] = [len(raw)//2, 1, len(row)]
                raw.extend(row.astype("<f2").tobytes())
        (dest / "shapes.json").write_text(json.dumps(counts, indent=2) + "\n")
        (dest / "crops.json").write_text(json.dumps(patches, separators=(",", ":")))
        (dest / "crops.bin").write_bytes(raw)


def sigmoid(x):
    return 1.0 / (1.0 + np.exp(-np.clip(x, -80, 80)))


def silu(x):
    return x * sigmoid(x)


def softmax(x):
    p = np.exp(x - x.max(axis=-1, keepdims=True))
    return p / p.sum(axis=-1, keepdims=True)


def normalize(x, scales):
    return x * scales.reshape(-1, x.shape[-1]) / np.sqrt(np.mean(x*x, axis=-1, keepdims=True) + EPSILON)


def rotary(x, position):
    theta = position * (1e7 ** (-np.arange(32, dtype=np.float32)/32))
    a, b = x[:, :32], x[:, 32:64]
    return np.concatenate([a*np.cos(theta)-b*np.sin(theta),
                           b*np.cos(theta)+a*np.sin(theta), x[:, 64:]], axis=1)


class Inference:
    def __init__(self, weights):
        self.w = weights
        self.history = [EOS, EOS]
        self.convolutions = {}
        self.states, self.keys, self.values = {}, {}, {}

    def conv(self, name, vector, dilation=1):
        length = 1 + 3*dilation
        previous = self.convolutions.setdefault(name, np.zeros((length, vector.size), np.float32))
        previous[:-1] = previous[1:]
        previous[-1] = vector.ravel()
        kernel = self.w.get(name+".weight")[:, :, 0]
        return silu((previous[::dilation].T * kernel).sum(axis=1))

    def ple(self, streams, name):
        t0, t1, t2 = self.history[-1:-4:-1]
        bigram = t0*MUL[0] ^ t1*MUL[1]
        trigram = bigram ^ (t2 if t1 != EOS else EOS)*MUL[2]
        rows, vectors = [], []
        for i in range(16):
            table = name+".ple_embedding.ngram_embedding."+str(i)
            row = (bigram if i < 8 else trigram) % self.w.arrays[table+".weight"].shape[0]
            rows.append(row)
            vectors.append(self.w.rows(table, row))
        emb = np.concatenate(vectors)
        k = self.w.project(name+".key_proj", emb).reshape(4, -1)
        key = normalize(k, self.w.get(name+".norm_key.weight"))
        query = normalize(streams, self.w.get(name+".norm_query.weight"))
        value = self.w.project(name+".value_proj", emb)
        a = np.sum(key*query, axis=1, keepdims=True) / math.sqrt(2048)
        read = sigmoid(np.sign(a) * np.sqrt(np.maximum(np.abs(a), EPSILON))) * value
        norm = normalize(read, self.w.get(name+".norm_conv.weight"))
        output = streams + read + self.conv(name+".conv1d", norm, 3).reshape(4, -1)
        return output, rows, emb

    def mix(self, name, streams):
        h = normalize(streams, self.w.get(name+".hc_norm.weight"))
        down = self.w.project(name+".input_mix_weight_down", h) / 4
        gate = sigmoid(self.w.project(name+".input_mix_weight_up", silu(down[:256])))
        return (gate.reshape(4, -1)*h).mean(axis=0), 2*sigmoid(down[256:])

    def delta(self, name, x):
        raw = self.w.project(name+".in_proj_qkv", x)
        qkv = self.conv(name+".conv1d", raw).reshape(64, 128)
        qk = qkv[:32] / np.sqrt(np.sum(qkv[:32]**2, axis=1, keepdims=True) + EPSILON)
        q, k = np.split(np.repeat(qk, 2, axis=0), 2)
        a = self.w.project(name+".in_proj_a", x) + self.w.get(name+".dt_bias")
        decay = np.exp(-np.exp(self.w.get(name+".A_log"))*np.logaddexp(a, 0))
        beta = sigmoid(self.w.project(name+".in_proj_b", x))
        if name not in self.states:
            self.states[name] = np.zeros((32, 128, 128), np.float32)
        mem = self.states[name]
        mem *= decay[:, None, None]
        error = qkv[32:] - np.einsum("bkv,bk->bv", mem, k)
        mem += k[:, :, None] * (beta[:, None]*error)[:, None, :]
        read = np.einsum("bkv,bk->bv", mem, q) / math.sqrt(128)
        z = self.w.project(name+".in_proj_z", x).reshape(32, 128)
        gated = normalize(read, self.w.get(name+".norm.weight")) * sigmoid(z)
        return self.w.project(name+".out_proj", gated), np.r_[decay, beta]

    def attention(self, name, x):
        # All prior keys fit into QSA's budget in these short demos.
        pos = len(self.history)-3
        assert pos < 2048
        q, gate = np.split(self.w.project(name+".q_proj", x).reshape(16, 512), 2, axis=1)
        k = self.w.project(name+".k_proj", x).reshape(2, 256)
        v = self.w.project(name+".v_proj", x).reshape(2, 256)
        q = rotary(normalize(q, self.w.get(name+".q_norm.weight")), pos)
        k = rotary(normalize(k, self.w.get(name+".k_norm.weight")), pos)
        self.keys.setdefault(name, []).append(k)
        self.values.setdefault(name, []).append(v)
        keys = np.repeat(self.keys[name], 8, axis=1)
        values = np.repeat(self.values[name], 8, axis=1)
        weights = softmax(np.einsum("hd,thd->ht", q, keys) / 16)
        joined = np.einsum("ht,thd->hd", weights, values) * sigmoid(gate)
        return self.w.project(name+".o_proj", joined), weights

    def moe(self, name, x):
        logits = self.w.project(name+".gate", x)
        ids = np.argsort(-logits, kind="stable")[:8]
        scores = softmax(logits[ids])

        samples = []

        def run(path, which=...):
            gate = self.w.project(path+".gate_proj", x, which)
            up = self.w.project(path+".up_proj", x, which)
            output = self.w.project(path+".down_proj", silu(gate)*up, which)
            samples.extend((gate[:8], up[:8], output[:8]))
            return output

        share = sigmoid(self.w.project(name+".shared_expert_gate", x))
        out = share * run(name+".shared_expert")
        for i, score in zip(ids, scores):
            out += score * run(name+".switch_mlp", int(i))
        return out, logits, share, np.concatenate(samples)

    def step(self, token):
        self.history.append(token)
        t = self.w.tokenizer
        embedding = self.w.rows("model.embed_tokens", token)
        streams = np.tile(embedding, (4, 1))
        trace = [embedding]
        for layer in range(40):
            p = "model.layers." + str(layer)
            if layer == 1:
                streams, lookups, ngram = self.ple(streams, p+".ple")
            x, attn_scale = self.mix(p+".attn_hyper_connection", streams)
            if layer % 4 == 3:
                update, detail = self.attention(p+".self_attn", x)
            else:
                update, detail = self.delta(p+".linear_attn", x)
            initial = streams[:, 0].copy()
            streams += attn_scale[:, None] * update
            y, moe_scale = self.mix(p+".mlp_hyper_connection", streams)
            delta, logits, shared, samples = self.moe(p+".mlp", y)
            streams += moe_scale[:, None] * delta
            # Both full sublayer inputs and the routing decision. Store
            # expert indices separately so rounding cannot change the top 8.
            ids = np.argsort(-logits, kind="stable")[:8]
            trace.extend([x, y, attn_scale, moe_scale, shared, ids, softmax(logits[ids]),
                          logits, detail.ravel(), samples, initial, update[:1], delta[:1]])
        final, _ = self.mix("model.hyper_connection_mixer", streams)
        trace.extend([final, ngram])
        logits = self.w.project("lm_head", final)
        probs = softmax(logits)
        top = np.argsort(-logits, kind="stable")[:10]
        choices = [[int(i), t.decode([int(i)], skip_special_tokens=False),
                    float(probs[i]), float(logits[i])] for i in top]
        # Keep the winning row so the page can replay one full dot product.
        row = self.w.rows("lm_head", int(top[0]))
        np.testing.assert_allclose(row @ final, logits[top[0]], atol=1e-4, rtol=1e-5)
        trace.append(row)
        # Full-vocabulary denominators, with the maximum subtracted for stability.
        partition = [float(np.exp((logits.astype(np.float64)-logits[top[0]])/t).sum())
                     for t in (.5, 1, 1.5, 2)]
        meta = dict(id=token, text=t.decode([token], skip_special_tokens=False),
                    choices=choices, rows=lookups, partition=partition)
        values = np.concatenate(trace).astype("<f2")
        assert np.isfinite(values).all()
        return meta, values.tobytes()


def portable(metadata, binary):
    """The replay format deliberately contains data only, with no model code."""
    return dict(format="qwen-atlas-v1", **metadata,
                values=base64.b64encode(binary).decode("ascii"))


def record(model, prompt, limit, prefix=None, progress=None):
    run, start = Inference(model), time.monotonic()
    ids = model.tokenizer.encode(prompt, add_special_tokens=False).ids
    n = len(ids)
    if not n or not prompt.strip():
        raise ValueError("Enter a short text prompt.")
    if n > 32 or not 1 <= limit <= 16:
        raise ValueError("Use at most 32 input tokens and 1–16 generated tokens.")
    steps, blob = [], bytearray()
    if progress:
        progress(0, n+limit)
    else:
        print("Prompt", repr(prompt), "·", n, "tokens", flush=True)
    for i in range(n + limit):
        step, data = run.step(ids[i])
        candidate, piece, prob, _ = step["choices"][0]
        step["offset"] = len(blob)//2
        steps.append(step)
        blob.extend(data)
        if progress:
            progress(i+1, n+limit)
        else:
            print(f"{time.monotonic()-start:6.1f}s {i+1:2} {step['text']!r:15} → {piece!r:16} {prob:.3%}", flush=True)
        if i+1 >= n and i+1 < n + limit:
            ids.append(candidate)
            if candidate in (EOS, 248046):
                break
    metadata = dict(prompt=prompt, count=n, steps=steps)
    if prefix:
        prefix.with_suffix(".json").write_text(json.dumps(
            metadata, ensure_ascii=False, separators=(",", ":")))
        prefix.with_suffix(".bin").write_bytes(blob)
    return metadata, blob


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkpoint", type=Path)
    parser.add_argument("--prompt")
    parser.add_argument("--tokens", type=int, default=6)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--portable", type=Path, help="Write an importable recording with extension .qwen.json")
    parser.add_argument("--all", action="store_true", help="Rebuild the four bundled examples")
    parser.add_argument("--inventory", action="store_true")
    args = parser.parse_args()
    weights = Checkpoint(args.checkpoint)
    weights.audit()
    if args.inventory:
        weights.inventory(ROOT/"data")
    if args.all:
        for key, (prompt, length) in json.loads((ROOT/"scripts/examples.json").read_text()).items():
            record(weights, prompt, length, ROOT/"data"/key)
    if args.prompt:
        data, binary = record(weights, args.prompt, args.tokens, args.output)
        if args.portable:
            args.portable.write_text(json.dumps(portable(data, binary), ensure_ascii=False, separators=(",", ":")))


if __name__ == "__main__":
    main()
