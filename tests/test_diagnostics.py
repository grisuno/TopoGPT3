"""Contract tests for the metric registry and null-model helpers."""

from __future__ import annotations

import math

import torch
import torch.nn as nn

from topogpt3.diagnostics import (
    classify_spacing_ratio,
    gauge_fix_columns,
    kappa_epsilon,
    mp_edges,
    mp_mean_spacing,
    net_angular_drift,
    normalized_gap,
    parameter_count_breakdown,
    phase_increment,
    real_scalar_count,
    spacing_ratio,
    surrogate_phase_test,
)


TWO_PI = 2.0 * math.pi


def _random_subspace(rows: int = 8, cols: int = 4, seed: int = 0) -> torch.Tensor:
    gen = torch.Generator().manual_seed(seed)
    q, _r = torch.linalg.qr(
        torch.randn(rows, cols, dtype=torch.complex64, generator=gen)
    )
    return q


def test_phase_increment_of_diagonal_phases():
    u1 = torch.eye(2, dtype=torch.complex64)
    u2 = torch.diag(
        torch.tensor(
            [
                complex(math.cos(0.3), math.sin(0.3)),
                complex(math.cos(0.4), math.sin(0.4)),
            ],
            dtype=torch.complex64,
        )
    )
    assert abs(phase_increment(u1, u2) - 0.7) < 1e-5


def test_gauge_fix_columns_is_invariant_to_column_phases():
    u = _random_subspace()
    gen = torch.Generator().manual_seed(3)
    angles = torch.rand(4, generator=gen) * TWO_PI
    phases = torch.exp(1j * angles).to(torch.complex64)
    fixed = gauge_fix_columns(u)
    fixed_rotated = gauge_fix_columns(u * phases.unsqueeze(0))
    assert torch.allclose(fixed, fixed_rotated, atol=1e-5)


def test_gauge_fix_columns_handles_zero_column():
    u = torch.zeros(4, 2, dtype=torch.complex64)
    out = gauge_fix_columns(u)
    assert torch.equal(out, u)
    assert not torch.isnan(out.real).any()


def test_phase_increment_is_gauge_dependent_but_fixed_is_not():
    u1 = _random_subspace(seed=1)
    u2 = _random_subspace(seed=2)
    phases = torch.exp(1j * torch.tensor([0.2, 0.5, 0.9, 1.3], dtype=torch.complex64))
    raw = phase_increment(u1, u2)
    rotated = phase_increment(u1 * phases, u2)
    assert abs(raw - rotated) > 1e-3
    fixed = phase_increment(gauge_fix_columns(u1), gauge_fix_columns(u2))
    fixed_rotated = phase_increment(
        gauge_fix_columns(u1 * phases), gauge_fix_columns(u2)
    )
    assert abs(fixed - fixed_rotated) < 1e-5


def test_net_angular_drift_sums_turns():
    increments = [0.5 * math.pi, 0.5 * math.pi]
    assert abs(net_angular_drift(increments) - 0.5) < 1e-9


def test_spacing_ratio_of_geometric_sequence():
    values = torch.tensor([4.0, 2.0, 1.0, 0.5])
    assert abs(spacing_ratio(values) - 0.5) < 1e-6


def test_classify_spacing_ratio():
    assert classify_spacing_ratio(0.3863) == "poisson"
    assert classify_spacing_ratio(0.5307) == "goe"
    assert classify_spacing_ratio(0.6027) == "gue"
    assert classify_spacing_ratio(float("nan")) == "undefined"


def test_kappa_epsilon_reports_threshold_not_isotropy():
    s = torch.tensor([1.0, 0.5, 0.1, 0.01])
    report = kappa_epsilon(s, epsilons=(0.2, 0.05, 0.001))
    entries = {e["epsilon"]: e for e in report["entries"]}
    assert entries[0.2]["effective_rank"] == 2
    assert abs(entries[0.2]["kappa_epsilon"] - 2.0) < 1e-6
    assert entries[0.05]["effective_rank"] == 3
    assert entries[0.001]["effective_rank"] == 4
    assert entries[0.2]["kappa_epsilon"] <= entries[0.001]["kappa_epsilon"]


def test_mp_edges_for_gamma_quarter():
    low, high = mp_edges(4, 1, scale=1.0)
    assert abs(low - 0.25) < 1e-6
    assert abs(high - 2.25) < 1e-6


def test_mp_mean_spacing_positive():
    eigs = torch.tensor([3.0, 2.0, 1.0, 0.5])
    spacing = mp_mean_spacing(4, 16, eigs)
    assert spacing > 0 and math.isfinite(spacing)


def test_normalized_gap_guards():
    assert abs(normalized_gap(2.0, 1.0) - 1.0 / 3.0) < 1e-9
    assert math.isnan(normalized_gap(0.0, 0.0))


def test_surrogate_phase_test_detects_directional_accumulation():
    increments = [0.1] * 10
    report = surrogate_phase_test(increments, n_replicates=1000, seed=0)
    assert abs(report["observed_abs_turns"] - 1.0 / TWO_PI) < 1e-9
    assert report["observed_abs_turns"] > report["null_q95_abs_turns"]
    assert report["p_value"] < 0.01
    assert report["method"] == "sign_randomization"


def test_surrogate_phase_test_empty_is_nan():
    report = surrogate_phase_test([])
    assert math.isnan(report["p_value"])


def test_parameter_counting_real_scalars():
    complex_param = nn.Parameter(torch.zeros(2, dtype=torch.complex64))
    real_param = nn.Parameter(torch.zeros(3))
    assert real_scalar_count(complex_param) == 4
    assert real_scalar_count(real_param) == 3


def test_parameter_count_breakdown_splits_groups():
    class Tiny(nn.Module):
        def __init__(self):
            super().__init__()
            self.token_embed = nn.Linear(2, 2, bias=False)
            self.kr_w = nn.Parameter(torch.zeros(3))
            self.dense = nn.Parameter(torch.zeros(5))

    report = parameter_count_breakdown(Tiny())
    assert report["total"] == 4 + 3 + 5
    assert report["embedding"] == 4
    assert report["spectral"] == 3
    assert report["dense"] == 5
    assert "real scalars" in report["convention"]
