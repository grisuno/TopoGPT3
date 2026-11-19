"""Equivalence and memory tests for topogpt3.losses.chunked_head_ce (T1.4)."""

import pytest
import torch
import torch.nn.functional as F

from topogpt3.losses import chunked_head_ce
from topogpt3.model import TopoGPT2, TopoGPT2Config

VOCAB = 512


def _micro_model() -> TopoGPT2:
    cfg = TopoGPT2Config(SCALE="micro", DEVICE="cpu")
    cfg.VOCAB_SIZE = VOCAB
    cfg.DROPOUT = 0.0
    torch.manual_seed(0)
    model = TopoGPT2(cfg)
    model.train()
    return model


def _batch(L: int, B: int = 2):
    g = torch.Generator().manual_seed(1)
    x = torch.randint(0, VOCAB, (B, L), generator=g)
    y = torch.randint(0, VOCAB, (B, L), generator=g)
    return x, y


def _grads(model):
    return {n: p.grad.detach().clone() for n, p in model.named_parameters()
            if p.grad is not None}


def test_return_hidden_matches_logits():
    model = _micro_model()
    x, _ = _batch(24)
    with torch.no_grad():
        logits, aux_a, _ = model(x)
        hidden, aux_b, _ = model(x, return_hidden=True)
    torch.testing.assert_close(model.lm_head(hidden), logits)
    torch.testing.assert_close(aux_a, aux_b)


@pytest.mark.parametrize("chunk", [7, 16, 0, 1000])
def test_chunked_matches_full_loss_and_grads(chunk):
    model = _micro_model()
    x, y = _batch(40)
    w = model.config.AE_RECON_WEIGHT

    logits, aux, _ = model(x)
    full = F.cross_entropy(logits.reshape(-1, VOCAB), y.reshape(-1))
    (full + w * aux).backward()
    ref_grads = _grads(model)
    ref_correct = int((logits.argmax(-1) == y).sum())
    model.zero_grad(set_to_none=True)

    hidden, aux2, _ = model(x, return_hidden=True)
    loss_sum, n_correct, n_tok = chunked_head_ce(hidden, y, model.lm_head, chunk=chunk)
    chunked = loss_sum / n_tok
    (chunked + w * aux2).backward()

    assert n_tok == y.numel()
    assert int(n_correct) == ref_correct
    torch.testing.assert_close(chunked, full, rtol=1e-5, atol=0)
    got = _grads(model)
    assert got.keys() == ref_grads.keys()
    for name, ref in ref_grads.items():
        torch.testing.assert_close(got[name], ref, rtol=1e-4, atol=1e-7, msg=name)


def test_ignore_index_excluded():
    model = _micro_model()
    x, y = _batch(20)
    y[:, :5] = -100
    with torch.no_grad():
        logits, _, _ = model(x)
        hidden, _, _ = model(x, return_hidden=True)
    full = F.cross_entropy(logits.reshape(-1, VOCAB), y.reshape(-1), ignore_index=-100)
    loss_sum, _, n_tok = chunked_head_ce(hidden, y, model.lm_head, chunk=6)
    assert n_tok == int((y != -100).sum())
    torch.testing.assert_close(loss_sum / n_tok, full.to(loss_sum.dtype), rtol=1e-6, atol=0)


@pytest.mark.skipif(not torch.cuda.is_available(), reason="needs CUDA")
def test_head_peak_memory_independent_of_length():
    dev = torch.device("cuda")
    V, D, chunk = 50257, 256, 512
    head = torch.nn.Linear(D, V, bias=False).to(dev)

    def head_peak(L: int) -> int:
        hidden = torch.randn(1, L, D, device=dev, requires_grad=True)
        y = torch.randint(0, V, (1, L), device=dev)
        torch.cuda.synchronize()
        torch.cuda.reset_peak_memory_stats()
        base = torch.cuda.memory_allocated()
        with torch.autocast("cuda", dtype=torch.float16):
            loss_sum, _, n = chunked_head_ce(hidden, y, head, chunk=chunk)
        (loss_sum / n).backward()
        torch.cuda.synchronize()
        peak = torch.cuda.max_memory_allocated() - base
        del hidden, y, loss_sum
        head.weight.grad = None
        return peak

    head_peak(2048)
    p1, p2 = head_peak(4096), head_peak(8192)
    full_logits_growth = 4096 * V * 2
    assert p2 - p1 < 0.1 * full_logits_growth, (p1, p2)


def test_trainer_lm_loss_legacy_vs_chunked():
    from types import SimpleNamespace

    from topogpt3.train import TopoGPT3Trainer

    model = _micro_model()
    x, y = _batch(33)
    out = {}
    for chunk in (0, 8):
        fake = SimpleNamespace(model=model, config=SimpleNamespace(CE_CHUNK=chunk),
                               base_cfg=model.config)
        with torch.no_grad():
            out[chunk] = TopoGPT3Trainer._lm_loss(fake, x, y)
    (l0, a0, c0, n0), (l1, a1, c1, n1) = out[0], out[8]
    torch.testing.assert_close(l1, l0, rtol=1e-5, atol=0)
    torch.testing.assert_close(a1, a0)
    assert int(c0) == int(c1) and n0 == n1 == y.numel()
