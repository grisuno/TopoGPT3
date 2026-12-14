"""Metric registry and null-model helpers for the TopoGPT3 diagnostics.

One definition per symbol, following the revised manuscript:

``sigma_i``
    Leading singular values of the ``r=16`` truncated SVD of the stacked
    spectral kernel tensor ``K(theta)``.  The initialization value must be
    reported alongside every training-time value: stability inside a band is
    not evidence of learned organization if the band is inherited from init.

``gamma_P``
    Pancharatnam phase, ``sum_t arg <K~_t | K~_{t+1}>`` over normalized
    dominant kernels.  The path is **open**, so the quantity is
    gauge-dependent and not quantized.

``W``
    Net angular drift, ``(1/2pi) sum_t d arg <K~_t | K~_{t+1}>``.  It is
    **not a winding number**: ``|W| < 1`` means that less than one complete
    turn was accumulated.

``Delta_F``
    ``lambda_r - lambda_{r+1}`` of the empirical Fisher spectrum.  Positivity
    is generic for distinct eigenvalues, so it is reported together with
    ``lambda_r``, ``lambda_{r+1}``, the normalized gap
    ``Delta_F / (lambda_r + lambda_{r+1})`` and a Marchenko-Pastur null at the
    same aspect ratio.

``r``
    Mean consecutive singular-value spacing ratio
    ``min(s_i, s_{i+1}) / max(s_i, s_{i+1})``.  Reference values: Poisson
    ``0.3863``, GOE ``0.5307``, GUE ``~0.6027``.  A weight covariance follows
    Wishart/Marchenko-Pastur unless the operator is constructed otherwise.

``kappa_eps``
    ``sigma_max / sigma_min`` restricted to singular values above
    ``eps * sigma_max``.  ``kappa_eps -> 1`` as ``eps`` grows is a convergence
    threshold, not isotropy: always report the ``eps`` grid.

``Phi``
    Structural verification against a canonical discrete target.  Undefined
    for code language modeling: there is no canonical discrete target.

The helpers are pure tensor functions so they can be tested without a
checkpoint and reused by the trainer and by ``eval/diag_static.py``.
"""

from __future__ import annotations

import math
from typing import Any, Dict, Iterable, Sequence

import torch

POISSON_SPACING_RATIO = 0.3863
GOE_SPACING_RATIO = 0.5307
GUE_SPACING_RATIO = 0.6027

TWO_PI = 2.0 * math.pi


# ---------------------------------------------------------------------------
# Phase / angular drift on an open checkpoint path
# ---------------------------------------------------------------------------


def _overlap_matrix(u_prev: torch.Tensor, u_next: torch.Tensor) -> torch.Tensor:
    """Overlap ``U_prev^dagger U_next`` on the common row/column support."""
    if u_prev.dim() != 2 or u_next.dim() != 2:
        raise ValueError("subspaces must be 2-D matrices")
    rows = min(u_prev.shape[0], u_next.shape[0])
    cols = min(u_prev.shape[1], u_next.shape[1])
    return u_prev[:rows, :cols].conj().transpose(0, 1) @ u_next[:rows, :cols]


def phase_increment(u_prev: torch.Tensor, u_next: torch.Tensor) -> float:
    """``arg det <U_prev | U_next>`` in radians, wrapped to ``(-pi, pi]``."""
    det = torch.linalg.det(_overlap_matrix(u_prev, u_next))
    return float(torch.atan2(det.imag, det.real).item())


def net_angular_drift(increments: Iterable[float]) -> float:
    """``W = (1/2pi) sum increments``, in turns (not a winding number)."""
    return math.fsum(increments) / TWO_PI


def gauge_fix_columns(u: torch.Tensor) -> torch.Tensor:
    """Canonicalize each column's ``U(1)`` phase.

    The dominant subspace is only defined up to ``U -> U diag(e^{i phi_j})``.
    Each column is multiplied by the conjugate phase of its largest-magnitude
    entry, so the result is invariant under arbitrary per-column phases.
    Zero columns are left untouched.
    """
    if u.numel() == 0:
        return u.clone()
    out = u.clone()
    for j in range(out.shape[1]):
        col = out[:, j]
        idx = int(col.abs().argmax().item())
        mag = col[idx].abs()
        if float(mag) > 0.0:
            out[:, j] = col * (col[idx] / mag).conj()
    return out


# ---------------------------------------------------------------------------
# Singular-value statistics
# ---------------------------------------------------------------------------


def spacing_ratio(values: torch.Tensor) -> float:
    """Mean consecutive spacing ratio ``min/max`` (Poisson 0.39, GOE 0.53)."""
    s = values.detach().float().flatten().abs()
    s = s[s > 1e-12].sort(descending=True).values
    if s.numel() < 2:
        return float("nan")
    lo = torch.minimum(s[:-1], s[1:])
    hi = torch.maximum(s[:-1], s[1:])
    return float((lo / hi).mean().item())


def classify_spacing_ratio(value: float) -> str:
    """Nearest reference ensemble for a spacing ratio."""
    if not math.isfinite(value):
        return "undefined"
    refs = {
        "poisson": POISSON_SPACING_RATIO,
        "goe": GOE_SPACING_RATIO,
        "gue": GUE_SPACING_RATIO,
    }
    name = min(refs, key=lambda k: abs(refs[k] - value))
    return name if abs(refs[name] - value) < 0.05 else "intermediate"


def kappa_epsilon(
    singular_values: torch.Tensor,
    epsilons: Sequence[float] = (1e-2, 1e-4, 1e-6, 1e-8, 1e-10),
) -> Dict[str, Any]:
    """Condition number restricted to ``sigma_i >= eps * sigma_max``.

    Returns one entry per ``eps`` with the effective rank and ``kappa_eps``.
    A value that collapses to 1 as ``eps`` grows indicates a convergence
    threshold (few modes above the cut), not isotropy of the full spectrum.
    """
    s = singular_values.detach().float().flatten().abs()
    s = s[s > 0].sort(descending=True).values
    if s.numel() == 0:
        return {"epsilons": list(epsilons), "entries": []}
    sigma_max = float(s[0].item())
    entries = []
    for eps in epsilons:
        kept = s[s >= float(eps) * sigma_max]
        kappa = (
            float((sigma_max / kept[-1]).item()) if kept.numel() > 0 else float("inf")
        )
        entries.append(
            {
                "epsilon": float(eps),
                "effective_rank": int(kept.numel()),
                "kappa_epsilon": kappa,
                "sigma_min_kept": float(kept[-1].item()) if kept.numel() else 0.0,
            }
        )
    return {
        "epsilons": [float(e) for e in epsilons],
        "sigma_max": sigma_max,
        "entries": entries,
        "note": "kappa_eps -> 1 as eps grows is a convergence threshold, not isotropy",
    }


# ---------------------------------------------------------------------------
# Marchenko-Pastur null for the empirical Fisher gap
# ---------------------------------------------------------------------------


def mp_edges(
    n_samples: int, n_features: int, scale: float = 1.0
) -> tuple[float, float]:
    """Marchenko-Pastur support edges for aspect ratio ``gamma = D / M``.

    ``scale`` is the noise variance (mean of the covariance eigenvalues).
    For ``gamma >= 1`` the lower edge is clipped at zero.
    """
    if n_samples <= 0 or n_features <= 0:
        return float("nan"), float("nan")
    gamma = float(n_features) / float(n_samples)
    root = math.sqrt(gamma)
    low = max(0.0, scale * (1.0 - root) ** 2)
    high = scale * (1.0 + root) ** 2
    return low, high


def mp_mean_spacing(
    n_samples: int, n_features: int, eigenvalues: torch.Tensor | None = None
) -> float:
    """Mean eigenvalue spacing of the MP null over the ``M`` sampled modes."""
    if eigenvalues is not None and eigenvalues.numel() > 0:
        scale = float(eigenvalues.detach().float().mean().item())
    else:
        scale = 1.0
    low, high = mp_edges(n_samples, n_features, scale)
    if not (math.isfinite(low) and math.isfinite(high)):
        return float("nan")
    return (high - low) / max(n_samples - 1, 1)


def normalized_gap(lambda_r: float, lambda_r1: float) -> float:
    """``(lambda_r - lambda_r1) / (lambda_r + lambda_r1)`` with guards."""
    denom = abs(lambda_r) + abs(lambda_r1)
    if not math.isfinite(denom) or denom <= 0.0:
        return float("nan")
    return (lambda_r - lambda_r1) / denom


# ---------------------------------------------------------------------------
# Surrogate test for the angular drift
# ---------------------------------------------------------------------------


def surrogate_phase_test(
    increments: Iterable[float],
    n_replicates: int = 1000,
    seed: int = 0,
) -> Dict[str, Any]:
    """Sign-randomization null for the net angular drift.

    Each ``d arg`` increment is multiplied by a random sign.  This is the
    appropriate surrogate for ``W``: a plain shuffle leaves the sum invariant
    (and therefore tests nothing), while a sign flip destroys the directional
    accumulation that ``W`` is supposed to detect.

    Returns the observed absolute drift (in turns), the null envelope and a
    two-sided Monte-Carlo p-value with the usual ``+1`` correction.
    """
    inc = torch.as_tensor([float(x) for x in increments], dtype=torch.float64)
    n = inc.numel()
    observed = abs(float(inc.sum().item())) / TWO_PI
    if n == 0 or n_replicates <= 0:
        return {
            "observed_abs_turns": observed,
            "null_mean_abs_turns": float("nan"),
            "null_std_abs_turns": float("nan"),
            "null_q95_abs_turns": float("nan"),
            "p_value": float("nan"),
            "n_replicates": int(n_replicates),
            "method": "sign_randomization",
            "note": "shuffle is invariant for a sum; signs are randomized instead",
        }
    gen = torch.Generator().manual_seed(seed)
    signs = (torch.randint(0, 2, (n_replicates, n), generator=gen) * 2 - 1).double()
    null = (signs * inc.unsqueeze(0)).sum(dim=1).abs() / TWO_PI
    p_value = float(((null >= observed).sum().item() + 1) / (n_replicates + 1))
    return {
        "observed_abs_turns": observed,
        "null_mean_abs_turns": float(null.mean().item()),
        "null_std_abs_turns": float(null.std(unbiased=False).item()),
        "null_q95_abs_turns": float(torch.quantile(null, 0.95).item()),
        "p_value": p_value,
        "n_replicates": int(n_replicates),
        "method": "sign_randomization",
        "note": "shuffle is invariant for a sum; signs are randomized instead",
    }


# ---------------------------------------------------------------------------
# Parameter counting
# ---------------------------------------------------------------------------


def real_scalar_count(p: torch.Tensor) -> int:
    """Real scalars stored: a complex parameter counts twice."""
    return 2 * p.numel() if torch.is_complex(p) else p.numel()


def parameter_count_breakdown(model: torch.nn.Module) -> Dict[str, Any]:
    """Count real scalars stored, split into spectral, dense and embedding.

    Complex kernels are stored as real ``kr``/``ki`` pairs in this model, so
    their ``numel`` is already the real-scalar count; the helper still guards
    against genuinely complex parameters.  Iso-parameter comparisons are
    invalid without this split and the counting convention.
    """
    spectral = 0
    embedding = 0
    total = 0
    for name, p in model.named_parameters():
        n = real_scalar_count(p)
        total += n
        if name.startswith("token_embed") or name.startswith("lm_head"):
            embedding += n
        elif (
            "kr_" in name or "ki_" in name or name.endswith("kr") or name.endswith("ki")
        ):
            spectral += n
    return {
        "total": int(total),
        "spectral": int(spectral),
        "embedding": int(embedding),
        "dense": int(total - spectral - embedding),
        "convention": "real scalars stored; a complex weight counts as 2",
    }
