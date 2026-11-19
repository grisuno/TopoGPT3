"""Sliding-window causal attention with O(L * W) memory.

Semantics (identical to the legacy dense mask in ``MultiHeadAttention``):
query at position ``p`` attends key ``k`` iff ``k <= p`` and ``p - k < W``.
Optionally the first ``n_global`` positions (latent memory tokens) are
visible to every later query regardless of the window.

Backends
--------
``dense``  legacy ``[L, L]`` boolean mask (reference; O(L^2) memory).
``block``  queries split in blocks of ``W``; each block attends the previous
           and current key block through SDPA with a ``[W, 2W]`` mask.
           Exact, no compilation, works on sm75 and sm86.
``flex``   ``torch.nn.attention.flex_attention`` with a sliding-window
           ``BlockMask`` (torch >= 2.5, compiled lazily). Falls back to
           ``block`` if compilation is unavailable.
"""

from __future__ import annotations

import logging
from functools import lru_cache

import torch
import torch.nn.functional as F

_LOG = logging.getLogger("TopoGPT2.attention")
_FLEX_STATE: dict[str, object] = {"fn": None, "failed": False}


def dense_window_mask(s_q: int, s_kv: int, window: int, device: torch.device,
                      n_global: int = 0) -> torch.Tensor:
    """Boolean ``[s_q, s_kv]`` mask, True = masked (legacy convention)."""
    row = torch.arange(s_q, device=device).unsqueeze(1)
    col = torch.arange(s_kv, device=device).unsqueeze(0)
    masked = (row < col) | ((row - col) >= window)
    if n_global > 0:
        masked = masked & ~((col < n_global) & (row >= col))
    return masked


def _sdpa(q, k, v, mask_allowed, dropout_p, scale):
    return F.scaled_dot_product_attention(q, k, v, attn_mask=mask_allowed,
                                          dropout_p=dropout_p, scale=scale)


@lru_cache(maxsize=32)
def _block_masks(n_blocks: int, window: int, device_str: str) -> torch.Tensor:
    """Allowed-mask ``[n_blocks, 1, W, 2W]`` (True = attend) for block attention."""
    device = torch.device(device_str)
    qi = torch.arange(window, device=device).unsqueeze(1) + window
    kj = torch.arange(2 * window, device=device).unsqueeze(0)
    base = (kj <= qi) & ((qi - kj) < window)
    masks = base.unsqueeze(0).repeat(n_blocks, 1, 1)
    masks[0, :, :window] = False
    return masks.unsqueeze(1)


def block_window_attention(q: torch.Tensor, k: torch.Tensor, v: torch.Tensor,
                           window: int, dropout_p: float = 0.0,
                           scale: float | None = None) -> torch.Tensor:
    """Exact sliding-window causal attention in blocks of ``window``.

    Args:
        q, k, v: ``[B, H, L, D]`` (K/V already expanded to H heads).
        window: window size ``W`` (> 0).
    Returns:
        ``[B, H, L, D]``.

    Memory is ``O(B * H * L * D + (L / W) * W * 2W)`` — linear in ``L``.
    """
    B, H, L, D = q.shape
    W = window
    n_blocks = -(-L // W)
    pad = n_blocks * W - L
    if pad:
        q = F.pad(q, (0, 0, 0, pad))
        k = F.pad(k, (0, 0, 0, pad))
        v = F.pad(v, (0, 0, 0, pad))
    k = F.pad(k, (0, 0, W, 0))
    v = F.pad(v, (0, 0, W, 0))
    qb = q.view(B, H, n_blocks, W, D)
    kb = k.unfold(2, 2 * W, W).permute(0, 1, 2, 4, 3)
    vb = v.unfold(2, 2 * W, W).permute(0, 1, 2, 4, 3)
    qb = qb.permute(0, 2, 1, 3, 4).reshape(B * n_blocks, H, W, D)
    kb = kb.permute(0, 2, 1, 3, 4).reshape(B * n_blocks, H, 2 * W, D)
    vb = vb.permute(0, 2, 1, 3, 4).reshape(B * n_blocks, H, 2 * W, D)
    mask = _block_masks(n_blocks, W, str(q.device)).repeat(B, 1, 1, 1)
    out = _sdpa(qb, kb, vb, mask, dropout_p, scale)
    out = out.view(B, n_blocks, H, W, D).permute(0, 2, 1, 3, 4).reshape(B, H, n_blocks * W, D)
    return out[:, :, :L]


def _flex_fn():
    if _FLEX_STATE["fn"] is None and not _FLEX_STATE["failed"]:
        try:
            from torch.nn.attention.flex_attention import flex_attention

            _FLEX_STATE["fn"] = torch.compile(flex_attention, dynamic=False)
        except Exception as exc:  # noqa: BLE001 - any import/compile failure -> fallback
            _LOG.warning(f"FlexAttention unavailable ({exc}); using block backend")
            _FLEX_STATE["failed"] = True
    return _FLEX_STATE["fn"]


@lru_cache(maxsize=16)
def _flex_block_mask(L: int, window: int, device_str: str):
    from torch.nn.attention.flex_attention import create_block_mask

    def sliding(b, h, q_idx, kv_idx):
        return (kv_idx <= q_idx) & (q_idx - kv_idx < window)

    return create_block_mask(sliding, B=None, H=None, Q_LEN=L, KV_LEN=L,
                             device=device_str)


def flex_window_attention(q, k, v, window: int, dropout_p: float = 0.0,
                          scale: float | None = None) -> torch.Tensor:
    """FlexAttention sliding window; falls back to ``block`` on failure/dropout."""
    fn = _flex_fn()
    if fn is None or dropout_p > 0.0:
        return block_window_attention(q, k, v, window, dropout_p, scale)
    try:
        bm = _flex_block_mask(q.shape[2], window, str(q.device))
        return fn(q, k, v, block_mask=bm, scale=scale)
    except Exception as exc:  # noqa: BLE001 - compile errors surface at first call
        _LOG.warning(f"FlexAttention failed ({exc}); switching to block backend")
        _FLEX_STATE["failed"] = True
        _FLEX_STATE["fn"] = None
        return block_window_attention(q, k, v, window, dropout_p, scale)


def window_attention(q, k, v, window: int, backend: str = "block",
                     dropout_p: float = 0.0, scale: float | None = None,
                     n_global: int = 0) -> torch.Tensor:
    """Dispatch sliding-window causal self-attention (no KV cache, S_q == S_kv).

    ``n_global > 0`` (memory tokens) uses the dense path: it only occurs in
    ``forward_with_memory`` whose segments are short (``MEMORY_SEGMENT_LEN``).
    """
    L = q.shape[2]
    if backend == "dense" or n_global > 0:
        masked = dense_window_mask(L, L, window, q.device, n_global)
        return _sdpa(q, k, v, ~masked, dropout_p, scale)
    if backend == "flex":
        return flex_window_attention(q, k, v, window, dropout_p, scale)
    if backend == "block":
        return block_window_attention(q, k, v, window, dropout_p, scale)
    raise ValueError(f"unknown ATTN_BACKEND {backend!r} (dense|block|flex)")
