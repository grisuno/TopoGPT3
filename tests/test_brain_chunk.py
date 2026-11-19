"""Token-chunked QuaternionTorusBrain is numerically equivalent (T3.1/T3.2)."""

import pytest
import torch
import torch.nn.functional as F

from topogpt3.model import TopoGPT2, TopoGPT2Config

VOCAB = 300


def _model(brain_chunk: int, ckpt: bool = True) -> TopoGPT2:
    cfg = TopoGPT2Config(SCALE="micro", DEVICE="cpu")
    cfg.VOCAB_SIZE = VOCAB
    cfg.DROPOUT = 0.0
    cfg.BRAIN_CHUNK = brain_chunk
    cfg.GRADIENT_CHECKPOINTING = ckpt
    torch.manual_seed(0)
    return TopoGPT2(cfg).train()


def _step(model, x, y):
    logits, aux, _ = model(x)
    loss = F.cross_entropy(logits.reshape(-1, VOCAB), y.reshape(-1)) + 0.01 * aux
    loss.backward()
    grads = {n: p.grad.clone() for n, p in model.named_parameters() if p.grad is not None}
    return loss.detach(), aux.detach(), grads


@pytest.mark.parametrize("chunk", [7, 32, 1000])
@pytest.mark.parametrize("ckpt", [True, False])
def test_brain_chunk_equivalent(chunk, ckpt):
    g = torch.Generator().manual_seed(2)
    x = torch.randint(0, VOCAB, (2, 45), generator=g)
    y = torch.randint(0, VOCAB, (2, 45), generator=g)
    loss0, aux0, g0 = _step(_model(0, ckpt), x, y)
    loss1, aux1, g1 = _step(_model(chunk, ckpt), x, y)
    torch.testing.assert_close(loss1, loss0, rtol=1e-5, atol=0)
    torch.testing.assert_close(aux1, aux0, rtol=1e-5, atol=1e-8)
    assert g0.keys() == g1.keys()
    for n in g0:
        torch.testing.assert_close(g1[n], g0[n], rtol=1e-4, atol=1e-7, msg=n)


def test_spectral_paths_run_fp32_under_autocast():
    model = _model(0).eval()
    seen = []
    layer = model.layers[0].topo_brain.shared_expert.spectral_ae.torus_spectral[0]
    layer.register_forward_hook(lambda m, i, o: seen.append(o.dtype))
    x = torch.randint(0, VOCAB, (1, 12))
    with torch.no_grad(), torch.autocast("cpu", dtype=torch.bfloat16):
        model(x)
    assert seen and all(d == torch.float32 for d in seen)
