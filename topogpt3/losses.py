"""Memory-bounded language-model losses for long-context training.

`chunked_head_ce` applies the vocabulary projection and cross-entropy over
slices of the sequence so the full ``[B, L, V]`` logits tensor never exists.
Each slice is recomputed in backward (non-reentrant checkpoint), so the peak
memory of the head is ``O(B * chunk * V)`` instead of ``O(B * L * V)``.
"""

from __future__ import annotations

import torch
import torch.nn.functional as F
from torch import nn
from torch.utils.checkpoint import checkpoint as grad_ckpt


def _head_ce_slice(h: torch.Tensor, y: torch.Tensor, weight: torch.Tensor,
                   bias: torch.Tensor | None, ignore_index: int
                   ) -> tuple[torch.Tensor, torch.Tensor]:
    """Logits for one slice -> (CE sum in fp32, number of correct argmax)."""
    logits = F.linear(h, weight, bias)
    loss = F.cross_entropy(logits.float().reshape(-1, logits.shape[-1]),
                           y.reshape(-1), reduction="sum", ignore_index=ignore_index)
    with torch.no_grad():
        hit = (logits.argmax(dim=-1) == y) & (y != ignore_index)
        correct = hit.sum()
    return loss, correct


def chunked_head_ce(hidden: torch.Tensor, targets: torch.Tensor, head: nn.Linear,
                    chunk: int = 1024, ignore_index: int = -100
                    ) -> tuple[torch.Tensor, torch.Tensor, int]:
    """Cross-entropy of ``head(hidden)`` against ``targets`` without full logits.

    Args:
        hidden: ``[B, L, D]`` final hidden states (after the final norm).
        targets: ``[B, L]`` token ids; positions equal to ``ignore_index``
            are excluded from the loss, the accuracy and the token count.
        head: vocabulary projection (``nn.Linear``; weight tying is fine).
        chunk: sequence positions per slice. ``chunk <= 0`` or ``chunk >= L``
            computes a single slice (still no argmax over a stored tensor).
        ignore_index: target value to ignore.

    Returns:
        ``(loss_sum, n_correct, n_tokens)``: fp32 sum of per-token CE
        (differentiable), integer tensor of argmax hits and the Python int
        count of non-ignored targets. The mean loss is ``loss_sum / n_tokens``.
    """
    L = hidden.shape[1]
    step = L if chunk <= 0 else min(chunk, L)
    use_ckpt = torch.is_grad_enabled() and (hidden.requires_grad or head.weight.requires_grad)
    loss_sum = hidden.new_zeros((), dtype=torch.float32)
    n_correct = torch.zeros((), dtype=torch.long, device=hidden.device)
    for s in range(0, L, step):
        h = hidden[:, s:s + step]
        y = targets[:, s:s + step]
        if use_ckpt:
            loss, correct = grad_ckpt(_head_ce_slice, h, y, head.weight, head.bias,
                                      ignore_index, use_reentrant=False)
        else:
            loss, correct = _head_ce_slice(h, y, head.weight, head.bias, ignore_index)
        loss_sum = loss_sum + loss
        n_correct = n_correct + correct
    n_tokens = int((targets != ignore_index).sum().item())
    return loss_sum, n_correct, n_tokens


class LMLossModule(nn.Module):
    """``forward(bx, by) -> (lm_sum, aux, n_correct, n_tokens)`` around a TopoGPT2.

    Exists so that DistributedDataParallel can wrap *the whole loss*: the
    tied ``lm_head`` / embedding weight is then used only inside the wrapped
    forward, which keeps DDP's used-parameter bookkeeping exact.

    ``lm_sum`` is the fp32 sum of token CE, ``aux`` the model's mean
    auxiliary loss (spectral recon + weighted MoE balance, unchanged).
    """

    def __init__(self, model: nn.Module, ce_chunk: int):
        super().__init__()
        self.model = model
        self.ce_chunk = int(ce_chunk)

    def forward(self, bx: torch.Tensor, by: torch.Tensor
                ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor, int]:
        if self.ce_chunk > 0:
            hidden, aux, _ = self.model(bx, return_hidden=True)
            loss_sum, n_correct, n_tok = chunked_head_ce(
                hidden, by, self.model.lm_head, chunk=self.ce_chunk)
            return loss_sum, aux, n_correct, n_tok
        logits, aux, _ = self.model(bx)
        loss_sum = F.cross_entropy(logits.reshape(-1, logits.shape[-1]).float(),
                                   by.reshape(-1), reduction="sum")
        with torch.no_grad():
            n_correct = (logits.argmax(dim=-1) == by).sum()
        return loss_sum, aux, n_correct, int(by.numel())
