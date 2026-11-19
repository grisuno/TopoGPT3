# T0.1 — Audit (long-context readiness)

Read-only audit of `topogpt3/model.py`, `topogpt3/train.py`,
`topogpt3/trainer_utils_topo.py` on commit `f1c2cdc`. Empirical checks were run
with `/home/grisun0/LazyOwn/env/bin/python` (see Environment).

## Environment

| Item | Value |
|---|---|
| Working interpreter | `/home/grisun0/LazyOwn/env/bin/python` (Python 3.13) |
| torch / CUDA runtime | 2.6.0+cu124 / 12.4 |
| Driver | 550.163.01 (max CUDA 12.4) |
| NCCL | 2.21.5, `is_nccl_available()=True` |
| `can_device_access_peer(0,1)` | **False** -> `NCCL_P2P_DISABLE=1` is correct, gradients go through host memory |
| FlexAttention | importable (`torch.nn.attention.flex_attention`, torch >= 2.5 OK) |
| liger_kernel / bitsandbytes | not installed |
| GPUs (PCI order) | `cuda:0` RTX 3060 12 GB sm86, `cuda:1` RTX 2060 6 GB sm75 |
| Desktop usage | ~850 MiB already used on the 3060 by the display server |

The system `python3` (3.14, torch 2.14.1+cu130) **cannot initialise CUDA** with
driver 550. `~/.venvs/torch_cu124` and the repo `.venv` have torch in
`lib/python3.13` but their `python3` symlink now resolves to `/usr/bin/python3`
(3.14), so they no longer see their own site-packages. `scripts/env.sh` exports
`TOPO_PY` pointing at the working interpreter.

Trained checkpoint `checkpoints_topogpt3/last`: SCALE=small (D=256, 6 layers,
8 heads, 2 KV heads, 4 experts top-2), `global_step=51712`, tiers seq_len
`(128,192,256,256)`. The safetensors file **contains** `lm_head.weight`
(`CheckpointStore.save` writes the full `state_dict`, tied tensor included).
No tokenized data (`data_topogpt3/`) is present locally.

## Q1 — `lm_head`

Plain `nn.Linear(D_MODEL, VOCAB_SIZE, bias=False)`, **weight-tied** with
`token_embed.weight` (`model.py:1247-1250`). Not quaternionic. So the head is a
standard dense projection: chunked CE is trivial, and Liger
`fused_linear_cross_entropy` would be applicable (not installed; see Phase 1).

Note: `apply_quantization` (inference only) re-ties to the quantized embedding;
not on the training path.

## Q2 — `ATTN_WINDOW`

`MultiHeadAttention.forward` (`model.py:1108-1125`): when `window_size > 0`,
no KV cache and `S > window`, it builds a **dense boolean `[S, S]` mask**
`(row < col) | (row - col >= W)` and calls SDPA with `is_causal=False`.
Memory O(L^2) per layer (the bool mask plus the additive float mask SDPA
derives from it) and compute O(L^2) — the window saves nothing.

The trainer builds the model once with `ATTN_WINDOW = max(PROGRESSIVE_WINDOW) = 128`
(`train.py:1140`); `PROGRESSIVE_WINDOW` is never applied per tier.

SDPA backend eligibility measured with `sdpa_kernel([backend])`, fp16, L=2048:

| GPU | dense window mask | `is_causal=True`, no mask |
|---|---|---|
| 3060 sm86 | EFFICIENT, MATH (no FLASH) | FLASH, EFFICIENT, MATH |
| 2060 sm75 | EFFICIENT, MATH (no FLASH) | EFFICIENT, MATH (no FLASH on Turing) |

So today both cards run the memory-efficient kernel with an O(L^2) mask; on the
2060 FlashAttention is never available. -> Phase 2 is required (FlexAttention
block mask or block-local SDPA).

GQA: K/V are expanded with `repeat_interleave` before SDPA (extra 4x K/V copy
per layer, O(L·D), minor).

## Q3 — gradient checkpointing

`TopoGPT2Layer.forward` wraps the **whole layer** (`norm1 -> attention ->
residual -> norm2 -> TopoMoEBrain -> residual`) in
`grad_ckpt(..., use_reentrant=False)` when training and no KV cache
(`model.py:1207-1213`). So only the layer input is stored per layer, but during
the backward recompute **one entire layer's activations are materialised at
once**, including the `QuaternionTorusBrain` intermediates, whose per-token
footprint is large: node grid `[L, 8, D]`, message-passing `[L, 24, D]` (+
Hamilton-product temporaries), and the 16 complex64 contractions of the
spectral layer `[L, d_q, R, A//2+1]` per spectral layer.

The brain is **token-wise independent** (it flattens `[B,S,D] -> [B·S, D]`;
only `recon_loss` / MoE aux are reductions over tokens). This allows a nested
checkpoint that processes the brain in token chunks — the main lever for T3.1.

## Q4 — forward return tuple and MoE

`TopoGPT2.forward` returns `(logits, aux, new_kvs)`:
- element 1 (`aux`) = mean over layers of `recon_loss + MOE_AUX_LOSS_WEIGHT * moe_aux`
  (`model.py:1035-1040`, `1291`). The trainer names it `recon_loss` and adds
  `AE_RECON_WEIGHT * aux`, so MoE aux is effectively weighted 0.01·0.01.
  Semantics preserved as-is (invariant).
- element 2 (third) = per-layer KV caches (`None` per layer when checkpointing).
  It is **not** the MoE aux loss.

Experts without tokens: `_route` still calls `self.experts[e](x[empty_idx])`,
so the parameters stay in the autograd graph and receive an **all-zero
gradient, not `None`** (verified: forced routing -> 12 all-zero expert weights,
0 `None`). They do not need `find_unused_parameters`.

The only parameter with `grad=None` in a normal training forward is
**`memory_tokens`** (`N_MEMORY_TOKENS=32` for `small`), which only
`forward_with_memory` uses and the TopoGPT3 trainer never calls. So DDP needs
`find_unused_parameters=True` (or exclude/`static_graph`) because of
`memory_tokens`, not because of MoE routing.

## Q5 — memory tokens

`forward_with_memory` exists but is unused by `TopoGPT3Trainer`; it recurses
over segments with memory tokens prepended (not visible across segments other
than via the recurrent memory state). T2.3 therefore concerns this path only.

## Q6 — trainer hot spots for long context

- `_train_one_tier` / `_evaluate` keep the full `[B, L, V]` fp16 logits alive
  (`F.cross_entropy` on the full tensor + `logits.argmax`); at L=32k that is
  32768·50257·2 B ≈ 3.1 GiB for logits alone, plus fp32 upcast inside CE and its
  gradient.
- DataLoaders: `num_workers=0`, no `pin_memory`.
- `BlockTokenDataset` reads contiguous blocks from the memmap — easy to shard.
- `init_distributed_mode` / `SkipBatchSampler` exist in `trainer_utils_topo.py`
  but `train.py` does not use them (no DDP path today).
- Gauss patch (`apply_gauss_patch`) replaces `QuaternionSpectralLayer._contract`
  globally before the model is built; FFTs run in fp32/complex64 under autocast
  implicitly (cuFFT does not take fp16 for non-power-of-2 shapes).
