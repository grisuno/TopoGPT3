"""T4.2: LMLossModule returns token sums that DDP can average exactly."""

import torch
import torch.nn.functional as F

from topogpt3.losses import LMLossModule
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


def test_sums_match_full_ce():
    model = _micro_model()
    x, y = _batch(24)
    logits, aux, _ = model(x)
    ref_sum = F.cross_entropy(
        logits.reshape(-1, VOCAB).float(), y.reshape(-1), reduction="sum"
    )
    ref_hits = int((logits.argmax(-1) == y).sum())

    for chunk in (0, 7, 24, 1000):
        lm_sum, aux_m, hits, n_tok = LMLossModule(model, chunk)(x, y)
        torch.testing.assert_close(lm_sum, ref_sum, rtol=1e-5, atol=1e-4)
        torch.testing.assert_close(aux_m, aux)
        assert int(hits) == ref_hits
        assert n_tok == y.numel()


def test_gradients_match_full_ce():
    model = _micro_model()
    x, y = _batch(20)

    logits, aux, _ = model(x)
    ref = F.cross_entropy(logits.reshape(-1, VOCAB).float(), y.reshape(-1))
    (ref + aux).backward()
    ref_grads = {
        n: p.grad.clone() for n, p in model.named_parameters() if p.grad is not None
    }
    model.zero_grad(set_to_none=True)

    lm_sum, aux_m, _, n_tok = LMLossModule(model, 6)(x, y)
    ((lm_sum / n_tok) + aux_m).backward()
    for name, p in model.named_parameters():
        if name in ref_grads:
            torch.testing.assert_close(p.grad, ref_grads[name], rtol=1e-5, atol=1e-5)


def test_token_weighting_of_two_ranks_equals_global_mean():
    """Sum of per-rank weighted losses == global token mean (T4.2 formula)."""
    model = _micro_model()
    x, y = _batch(16)

    logits, _, _ = model(x)
    ref = (
        F.cross_entropy(
            logits.reshape(-1, VOCAB).float(), y.reshape(-1), reduction="sum"
        )
        / y.numel()
    )

    world, t_step = 2, y.numel()
    module = LMLossModule(model, 8)
    lm_sum, aux, _, n_tok = module(x, y)
    rank_local = (world / t_step) * (
        lm_sum + model.config.AE_RECON_WEIGHT * aux * n_tok
    )
    # DDP averages gradients: mean over ranks of rank_local == global mean.
    torch.testing.assert_close(
        rank_local / world,
        ref + model.config.AE_RECON_WEIGHT * aux,
        rtol=1e-5,
        atol=1e-5,
    )
