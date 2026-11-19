"""Sliding-window attention correctness and memory scaling (T2.2, T2.3)."""

import pytest
import torch
import torch.nn.functional as F

from topogpt3.attention import (
    block_window_attention,
    dense_window_mask,
    window_attention,
)
from topogpt3.model import TopoGPT2, TopoGPT2Config


def _reference(q, k, v, window, n_global=0):
    """Explicit softmax reference: q at p attends k iff k<=p and p-k<W."""
    L = q.shape[2]
    scores = (q @ k.transpose(-1, -2)) * q.shape[-1] ** -0.5
    masked = dense_window_mask(L, L, window, q.device, n_global)
    scores = scores.masked_fill(masked, float("-inf"))
    return torch.softmax(scores, dim=-1) @ v


def _qkv(L, H=4, D=16, B=2, seed=0):
    g = torch.Generator().manual_seed(seed)
    return [torch.randn(B, H, L, D, generator=g) for _ in range(3)]


@pytest.mark.parametrize("L,W", [(512, 128), (500, 128), (130, 64), (64, 64), (37, 8)])
@pytest.mark.parametrize("backend", ["block", "dense"])
def test_window_matches_reference(L, W, backend):
    q, k, v = _qkv(L)
    out = window_attention(q, k, v, W, backend=backend)
    torch.testing.assert_close(out, _reference(q, k, v, W), rtol=1e-4, atol=1e-4)


def test_block_gradients_match_reference():
    q, k, v = (t.requires_grad_() for t in _qkv(200, seed=3))
    block_window_attention(q, k, v, 48).square().sum().backward()
    g_block = [t.grad.clone() for t in (q, k, v)]
    for t in (q, k, v):
        t.grad = None
    _reference(q, k, v, 48).square().sum().backward()
    for a, b in zip(g_block, (q.grad, k.grad, v.grad)):
        torch.testing.assert_close(a, b, rtol=1e-4, atol=1e-4)


def test_global_tokens_visible_outside_window():
    q, k, v = _qkv(96)
    out = window_attention(q, k, v, 16, backend="block", n_global=8)
    torch.testing.assert_close(out, _reference(q, k, v, 16, n_global=8), rtol=1e-4, atol=1e-4)
    masked = dense_window_mask(96, 96, 16, q.device, n_global=8)
    assert not masked[95, :8].any() and masked[95, 8:79].all()
    assert masked[3, 4:].all()


def _micro(window, backend="block", seed=0):
    cfg = TopoGPT2Config(SCALE="micro", DEVICE="cpu")
    cfg.VOCAB_SIZE = 256
    cfg.DROPOUT = 0.0
    cfg.ATTN_WINDOW = window
    cfg.ATTN_BACKEND = backend
    torch.manual_seed(seed)
    return TopoGPT2(cfg).eval()


@pytest.mark.parametrize("backend", ["block", "dense"])
def test_model_is_causal_with_window(backend):
    model = _micro(16, backend)
    x = torch.randint(0, 256, (1, 70))
    x2 = x.clone()
    x2[0, -1] = (x[0, -1] + 1) % 256
    with torch.no_grad():
        a, _, _ = model(x)
        b, _, _ = model(x2)
    assert (a[:, :-1] - b[:, :-1]).abs().max() < 1e-6


def test_model_window_is_local():
    model = _micro(16)
    x = torch.randint(0, 256, (1, 40))
    x2 = x.clone()
    x2[0, 0] = (x[0, 0] + 1) % 256
    with torch.no_grad():
        a, _, _ = model(x)
        b, _, _ = model(x2)
    receptive = model.config.N_LAYERS * (16 - 1)
    assert (a[0, receptive + 1 :] - b[0, receptive + 1 :]).abs().max() < 1e-6
    assert (a[0, 1:receptive] - b[0, 1:receptive]).abs().max() > 1e-6


def test_block_and_dense_models_agree():
    x = torch.randint(0, 256, (2, 90))
    with torch.no_grad():
        a, aux_a, _ = _micro(32, "block")(x)
        b, aux_b, _ = _micro(32, "dense")(x)
    torch.testing.assert_close(a, b, rtol=1e-4, atol=1e-4)
    torch.testing.assert_close(aux_a, aux_b)


def test_full_attention_unchanged_path():
    model = _micro(0)
    x = torch.randint(0, 256, (1, 50))
    with torch.no_grad():
        logits, _, _ = model(x)
    assert logits.shape == (1, 50, 256)


def test_memory_tokens_visible_across_window():
    model = _micro(16)
    cfg = model.config
    cfg.N_MEMORY_TOKENS = 8
    cfg.MEMORY_SEGMENT_LEN = 40
    model.memory_tokens = torch.nn.Parameter(torch.randn(1, 8, cfg.D_MODEL) * 0.02)
    x = torch.randint(0, 256, (1, 80))
    with torch.no_grad():
        base, _ = model.forward_with_memory(x)
        model.memory_tokens.add_(1.0)
        moved, _ = model.forward_with_memory(x)
    assert (base[0, 39] - moved[0, 39]).abs().max() > 1e-6


@pytest.mark.skipif(not torch.cuda.is_available(), reason="needs CUDA")
def test_block_memory_linear_in_length():
    dev = torch.device("cuda")
    H, D, W = 8, 32, 128

    def peak(L):
        q, k, v = (torch.randn(1, H, L, D, device=dev, dtype=torch.float16,
                               requires_grad=True) for _ in range(3))
        torch.cuda.synchronize()
        torch.cuda.reset_peak_memory_stats()
        base = torch.cuda.memory_allocated()
        block_window_attention(q, k, v, W).float().sum().backward()
        torch.cuda.synchronize()
        return torch.cuda.max_memory_allocated() - base

    peak(4096)
    p16, p32 = peak(16384), peak(32768)
    assert p32 / p16 < 2.3, (p16, p32)


@pytest.mark.skipif(not torch.cuda.is_available(), reason="needs CUDA")
def test_flex_matches_block_on_gpu():
    dev = torch.device("cuda")
    q, k, v = (torch.randn(1, 4, 1024, 32, device=dev) for _ in range(3))
    ref = block_window_attention(q, k, v, 128)
    out = window_attention(q, k, v, 128, backend="flex")
    torch.testing.assert_close(out, ref, rtol=2e-3, atol=2e-3)


def test_sdpa_bool_mask_convention():
    """Guards the bug fixed in T2.1: SDPA bool masks mean True = attend."""
    q, k, v = _qkv(8, H=1, D=4, B=1)
    allow_first = torch.zeros(8, 8, dtype=torch.bool)
    allow_first[:, 0] = True
    out = F.scaled_dot_product_attention(q, k, v, attn_mask=allow_first)
    torch.testing.assert_close(out, v[:, :, :1].expand_as(out))
