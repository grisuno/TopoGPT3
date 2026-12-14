#!/usr/bin/env python3
"""Diagnostico estatico de un checkpoint TopoGPT3 congelado.

Calcula sobre los pesos espectrales congelados (sin reentrenar):

  kappa_F   = sigma_max / sigma_min  del kernel espectral apilado
              (proxy del condition number de la Grassmanniana)
  kappa_eps = sigma_max / sigma_min restringido a sigma_i >= eps*sigma_max
              para una grilla de eps (umbral de convergencia, no isotropia)
  delta     = max |theta - round(theta)|  sobre los arg de overlaps entre
              subespacios dominantes de ventanas de frecuencia consecutivas
  W         = (1/2pi) sum arg det <U_n | U_{n+1}>  (deriva angular neta
              sobre barridos en frecuencia). NO es un numero de winding:
              |W| < 1 significa que no se completo ni una vuelta.
  r         = rango dominante por elbow de los valores singulares
  sigma_*   = valores singulares principales
  spacing   = ratio medio de espaciados singulares consecutivos
              (Poisson 0.3863, GOE 0.5307, GUE ~0.6027)

NOTA IMPORTANTE: Este script NO reentrena. Trabaja unicamente con los
kernels espectrales cuaternionicos ya aprendidos. La "trayectoria" W
se define barriendo sobre los modos de frecuencia (no sobre pasos de
entrenamiento), asi que W aqui mide coherencia de fase intra-modelo,
no deriva temporal. Esta distincion se reporta explicitamente en
el JSONL de salida.

Con --controls anade los controles baratos del programa pre-registrado:
espectro en inicializacion y ablacion de pesos aleatorios, test de
surrogates para W, fijado de gauge, y un lazo cerrado init -> entrenado ->
init con comprobacion de invariancia de gauge.

Salida: eval/runs/diag_static_<timestamp>.jsonl
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import torch

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from topogpt3 import GrassmannianTracker  # noqa: E402
from topogpt3.diagnostics import (  # noqa: E402
    classify_spacing_ratio,
    gauge_fix_columns,
    kappa_epsilon,
    mp_mean_spacing,
    net_angular_drift,
    normalized_gap,
    phase_increment,
    spacing_ratio,
    surrogate_phase_test,
)
from topogpt3.model import TopoGPT2, TopoGPT2Config  # noqa: E402
from safetensors.torch import load_file  # noqa: E402


# ---------------------------------------------------------------------------
# Barrido sintetico sobre modos de frecuencia
# ---------------------------------------------------------------------------


def _sweep_subspaces(
    K: torch.Tensor,
    n_windows: int = 16,
    window_size: Optional[int] = None,
    gauge_fix: bool = False,
    rank: int = 32,
) -> List[torch.Tensor]:
    """Subespacios dominantes de ventanas consecutivas sobre las filas de K.

    El checkpoint es estatico, asi que la pseudo-trayectoria desliza una
    ventana sobre los modos de frecuencia. Cada ventana se reduce por SVD
    local a su subespacio dominante. Con ``gauge_fix`` cada subespacio se
    canonicaliza columna a columna (fase U(1) fijada).
    """
    U, _S, _Vh = torch.linalg.svd(K, full_matrices=False)
    N = U.shape[0]
    r = min(U.shape[1], rank)
    U = U[:, :r]
    if window_size is None:
        window_size = max(1, N // n_windows)
    subspaces: List[torch.Tensor] = []
    for w0 in range(0, N - window_size, window_size):
        chunk = U[w0 : w0 + window_size, :]
        try:
            u, _s, _vh = torch.linalg.svd(chunk, full_matrices=False)
        except RuntimeError:
            continue
        U_w = u[:, : min(r, u.shape[1])]
        if gauge_fix:
            U_w = gauge_fix_columns(U_w)
        subspaces.append(U_w)
    return subspaces


def synthetic_sweep_increments(
    K: torch.Tensor,
    n_windows: int = 16,
    window_size: Optional[int] = None,
    gauge_fix: bool = False,
) -> List[float]:
    """Incrementos ``arg det <U_n | U_{n+1}>`` entre ventanas consecutivas."""
    subspaces = _sweep_subspaces(
        K,
        n_windows=n_windows,
        window_size=window_size,
        gauge_fix=gauge_fix,
    )
    return [
        phase_increment(prev, cur) for prev, cur in zip(subspaces[:-1], subspaces[1:])
    ]


def synthetic_angular_drift(
    K: torch.Tensor,
    n_windows: int = 16,
    window_size: Optional[int] = None,
    gauge_fix: bool = False,
) -> float:
    """Deriva angular neta (vueltas) del barrido de frecuencias. No es winding."""
    return net_angular_drift(
        synthetic_sweep_increments(
            K,
            n_windows=n_windows,
            window_size=window_size,
            gauge_fix=gauge_fix,
        )
    )


# ---------------------------------------------------------------------------
# delta: concentracion de fases sobre ventanas consecutivas
# ---------------------------------------------------------------------------


def phase_discretization(
    K: torch.Tensor,
    n_samples: int = 1024,
    seed: int = 0,
    gauge_fix: bool = False,
) -> Dict[str, float]:
    """Cuantifica cuanto se alejan las fases del retículo ``2*pi*Z``.

    ``delta = max |theta/2pi - round(theta/2pi)|`` sobre los incrementos entre
    subespacios dominantes de ventanas consecutivas. Se usan ventanas
    consecutivas (no pares de vectores singulares ortogonales del mismo SVD,
    cuyo overlap es cero por construccion). ``n_samples`` se conserva por
    compatibilidad de CLI y limita el numero de incrementos analizados.
    """
    increments = synthetic_sweep_increments(K, gauge_fix=gauge_fix)
    if not increments:
        return {
            "delta_max": 0.0,
            "delta_mean": 0.0,
            "delta_median": 0.0,
            "frac_near_integer": 1.0,
            "n_samples": 0,
        }
    increments = increments[: max(1, n_samples)]
    norm = [abs(x / (2 * math.pi) - round(x / (2 * math.pi))) for x in increments]
    norm_t = torch.tensor(norm)
    return {
        "delta_max": float(norm_t.max().item()),
        "delta_mean": float(norm_t.mean().item()),
        "delta_median": float(norm_t.median().item()),
        "frac_near_integer": float((norm_t < 0.05).float().mean().item()),
        "n_samples": len(increments),
        "gauge_fixed": bool(gauge_fix),
    }


# ---------------------------------------------------------------------------
# kappa y singulares
# ---------------------------------------------------------------------------


def static_kappa(K: torch.Tensor) -> Dict[str, Any]:
    try:
        _U, S, _Vh = torch.linalg.svd(K, full_matrices=False)
    except RuntimeError:
        return {
            "kappa": float("inf"),
            "sigma_max": 0.0,
            "sigma_min": 0.0,
            "n_singular": 0,
        }
    S_abs = S.abs().float()
    nz = S_abs[S_abs > 1e-12]
    if nz.numel() == 0:
        return {
            "kappa": float("inf"),
            "sigma_max": 0.0,
            "sigma_min": 0.0,
            "n_singular": int(S_abs.numel()),
        }
    return {
        "kappa": float(nz[0].item() / nz[-1].item()),
        "sigma_max": float(nz[0].item()),
        "sigma_min": float(nz[-1].item()),
        "n_singular": int(S_abs.numel()),
        "sigma_top16": [float(x) for x in S_abs[:16].tolist()],
    }


def spacing_report(S: torch.Tensor) -> Dict[str, Any]:
    """Ratio de espaciados consecutivos y su ensemble de referencia."""
    ratio = spacing_ratio(S)
    return {
        "spacing_ratio": ratio,
        "classification": classify_spacing_ratio(ratio),
        "reference": {"poisson": 0.3863, "goe": 0.5307, "gue": 0.6027},
        "note": "medido sobre el operador espectral construido, no sobre una "
        "covarianza de pesos; sin unfolding el ratio puede estar sesgado",
    }


# ---------------------------------------------------------------------------
# Controles del programa pre-registrado
# ---------------------------------------------------------------------------


def fresh_kernel(config: TopoGPT2Config, seed: int) -> torch.Tensor:
    """K(theta) de un modelo recien inicializado con ``seed``."""
    torch.manual_seed(seed)
    model = TopoGPT2(config).eval()
    try:
        with torch.no_grad():
            return GrassmannianTracker._stack_spectral_kernels(model)
    finally:
        del model


def spectrum_comparison(
    trained_S: torch.Tensor, reference_K: torch.Tensor, label: str
) -> Dict[str, Any]:
    """Compara el espectro entrenado con un espectro de referencia."""
    _U, S_ref, _Vh = torch.linalg.svd(reference_K, full_matrices=False)
    S_ref = S_ref.abs().float()
    trained = trained_S.detach().float().flatten()
    lead = float(trained[0].item())
    band = (float(S_ref[:16].min().item()), float(S_ref[:16].max().item()))
    return {
        "label": label,
        "sigma_top16": [float(x) for x in S_ref[:16].tolist()],
        "sigma_lead": float(S_ref[0].item()),
        "spacing_ratio": spacing_ratio(S_ref),
        "band_top16": list(band),
        "trained_sigma_lead": lead,
        "trained_inside_reference_band": bool(band[0] <= lead <= band[1]),
        "note": "si el lead entrenado cae en la banda de referencia, la "
        "estabilidad es heredada y no aprendida",
    }


def gauge_comparison(K: torch.Tensor) -> Dict[str, Any]:
    """Deriva angular cruda vs gauge fijado sobre el barrido sintetico."""
    raw = synthetic_sweep_increments(K, gauge_fix=False)
    fixed = synthetic_sweep_increments(K, gauge_fix=True)
    return {
        "raw_angular_drift": net_angular_drift(raw),
        "gauge_fixed_angular_drift": net_angular_drift(fixed),
        "raw_abs_max_increment": max((abs(x) for x in raw), default=0.0),
        "gauge_fixed_abs_max_increment": max((abs(x) for x in fixed), default=0.0),
        "prediction": "con gauge fijado, gamma_P colapsa hacia 0 si la "
        "estadistica es un modo de gauge",
    }


def _loop_drift(
    K_start: torch.Tensor, K_end: torch.Tensor, n_steps: int, gauge_fix: bool
) -> float:
    """Deriva acumulada sobre el lazo K_start -> K_end -> K_start."""
    increments: List[float] = []
    prev: Optional[torch.Tensor] = None
    for t in list(range(n_steps + 1)) + list(range(n_steps - 1, -1, -1)):
        alpha = t / max(n_steps, 1)
        K = (1.0 - alpha) * K_start + alpha * K_end
        U, _S, _Vh = torch.linalg.svd(K, full_matrices=False)
        U = U[:, : min(16, U.shape[1])]
        if gauge_fix:
            U = gauge_fix_columns(U)
        if prev is not None:
            increments.append(phase_increment(prev, U))
        prev = U
    return net_angular_drift(increments)


def closed_loop_report(
    K_start: torch.Tensor, K_end: torch.Tensor, n_steps: int = 32
) -> Dict[str, Any]:
    """Lazo cerrado init -> entrenado -> init con y sin gauge fijado.

    El total de un lazo cerrado debe ser un entero de vueltas (2*pi*k) si la
    estadistica es gauge-invariante. Se reporta el residuo al entero mas
    cercano para ambas variantes.
    """
    raw = _loop_drift(K_start, K_end, n_steps, gauge_fix=False)
    fixed = _loop_drift(K_start, K_end, n_steps, gauge_fix=True)
    return {
        "n_steps": n_steps,
        "raw_loop_turns": raw,
        "gauge_fixed_loop_turns": fixed,
        "raw_residual_to_integer": raw - round(raw),
        "gauge_fixed_residual_to_integer": fixed - round(fixed),
        "note": "un residuo no nulo mide dependencia de gauge o ruido de "
        "interpolacion, no un invariante topologico",
    }


# ---------------------------------------------------------------------------
# Context-length diagnostics: Fisher gap + phase drift vs sequence length
# ---------------------------------------------------------------------------

_CONTEXT_LENGTHS = (128, 256, 512, 1024, 2048)


def context_length_diagnostic(
    model: TopoGPT2,
    tracker: GrassmannianTracker,
    device: str = "cuda",
    lengths: tuple[int, ...] = _CONTEXT_LENGTHS,
) -> Dict[str, Any]:
    runtime_cfg = model.config
    original_seq = runtime_cfg.MAX_SEQ_LEN

    results: Dict[str, Any] = {
        "context_lengths": list(lengths),
        "fisher_gap": [],
        "fisher_gap_normalized": [],
        "fisher_gap_vs_mp": [],
        "kappa_F": [],
        "delta_max": [],
        "delta_mean": [],
        "sigma_top4": [],
        "note": "Fisher gap and phase concentration as function of input "
        "context length. delta is measured between consecutive "
        "frequency-window subspaces, not on orthogonal vectors.",
    }

    for ctx_len in lengths:
        if ctx_len > original_seq and original_seq > 0:
            current_len = original_seq
        else:
            current_len = ctx_len

        print(f"  ctx_len={current_len} ...")
        B = 4
        dummy_ids = torch.randint(
            0,
            runtime_cfg.VOCAB_SIZE,
            (B, current_len),
            dtype=torch.long,
            device=device,
        )
        dummy_targets = torch.randint(
            0,
            runtime_cfg.VOCAB_SIZE,
            (B, current_len),
            dtype=torch.long,
            device=device,
        )
        dummy_loader = [(dummy_ids, dummy_targets)]

        try:
            gap, eigs, r_eff = tracker.estimate_fisher_gap(
                model,
                dummy_loader,
                vocab_size=runtime_cfg.VOCAB_SIZE,
                r_target=runtime_cfg.D_MODEL // 4,
            )
            if eigs.numel() > 1:
                kappa_f = float(eigs[0].item() / max(eigs[-1].item(), 1e-12))
            else:
                kappa_f = float("inf")
        except Exception as exc:
            print(f"    WARN: Fisher gap failed at ctx_len={current_len}: {exc}")
            gap, kappa_f, eigs = float("nan"), float("nan"), torch.zeros(2)
            r_eff = 0

        lambda_r = (
            float(eigs[r_eff - 1].item()) if eigs.numel() >= r_eff > 0 else float("nan")
        )
        lambda_r1 = (
            float(eigs[r_eff].item()) if eigs.numel() > r_eff > 0 else float("nan")
        )
        gap_norm = normalized_gap(lambda_r, lambda_r1)
        mp_spacing = mp_mean_spacing(tracker.fisher_samples, tracker.fisher_dim, eigs)
        gap_vs_mp = (
            gap / mp_spacing
            if math.isfinite(gap) and math.isfinite(mp_spacing) and mp_spacing > 0
            else float("nan")
        )

        results["fisher_gap"].append(float(gap) if math.isfinite(gap) else None)
        results["fisher_gap_normalized"].append(
            float(gap_norm) if math.isfinite(gap_norm) else None
        )
        results["fisher_gap_vs_mp"].append(
            float(gap_vs_mp) if math.isfinite(gap_vs_mp) else None
        )
        results["kappa_F"].append(float(kappa_f) if math.isfinite(kappa_f) else None)
        results["sigma_top4"].append(
            [float(x) for x in eigs[:4].tolist()]
            if eigs.numel() >= 4
            else [float(x) for x in eigs.tolist()]
        )

        K = tracker._stack_spectral_kernels(model)
        d = phase_discretization(K, n_samples=512)
        results["delta_max"].append(d["delta_max"])
        results["delta_mean"].append(d["delta_mean"])

    runtime_cfg.MAX_SEQ_LEN = original_seq

    collapse_at = None
    for i, (ctx, dm) in enumerate(zip(lengths, results["delta_max"])):
        if dm is not None and dm < 0.01 and i > 0:
            collapse_at = ctx
            break
    results["phase_collapse_at_ctx"] = collapse_at

    return results


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--checkpoint-dir", default="checkpoints_topogpt3")
    parser.add_argument("--checkpoint-name", default="last")
    parser.add_argument("--out", default=None)
    parser.add_argument("--n-phase-samples", type=int, default=1024)
    parser.add_argument(
        "--controls",
        action="store_true",
        help="Run the cheap pre-registered controls: init spectrum, "
        "random-weight ablation, surrogate W, gauge fixing, closed loop.",
    )
    parser.add_argument(
        "--n-surrogates",
        type=int,
        default=1000,
        help="Sign-randomization replicates for the W surrogate test.",
    )
    parser.add_argument(
        "--closed-loop-steps",
        type=int,
        default=32,
        help="Interpolation steps for the init -> trained -> init loop.",
    )
    parser.add_argument(
        "--context-diagnostic",
        action="store_true",
        help="Run Fisher gap vs context-length analysis "
        "(requires model forward passes at increasing lengths).",
    )
    args = parser.parse_args()

    out_path = (
        Path(args.out)
        if args.out
        else (REPO_ROOT / "eval" / "runs" / f"diag_static_{int(time.time())}.jsonl")
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)

    print(f"Loading checkpoint: {args.checkpoint_dir}/{args.checkpoint_name}")
    cfg = TopoGPT2Config(SCALE="small")
    model = TopoGPT2(cfg)
    state_path = Path(args.checkpoint_dir) / args.checkpoint_name / "model.safetensors"
    state = load_file(state_path)
    # Inyectar fp32 / float en caso de que el checkpoint guarde fp16
    state = {k: v.float() for k, v in state.items()}
    missing, unexpected = model.load_state_dict(state, strict=False)
    if missing:
        print(f"  WARN missing keys: {len(missing)} (showing first 5) {missing[:5]}")
    if unexpected:
        print(
            f"  WARN unexpected keys: {len(unexpected)} (showing first 5) {unexpected[:5]}"
        )
    model.eval()
    n_params = sum(p.numel() for p in model.parameters())
    print(f"  loaded: {n_params:,} parameters, {len(state)} tensors")

    print("Stacking spectral kernels K(theta)...")
    K = GrassmannianTracker._stack_spectral_kernels(model)
    print(f"  K shape: {tuple(K.shape)}, dtype: {K.dtype}")

    print("Computing static kappa / singulars...")
    k = static_kappa(K)
    print(
        f"  kappa = {k['kappa']:.4e}   sigma_max = {k['sigma_max']:.4e}   sigma_min = {k['sigma_min']:.4e}"
    )

    U, S, _Vh = torch.linalg.svd(K, full_matrices=False)
    spacing = spacing_report(S)
    keps = kappa_epsilon(S)
    print(
        f"  spacing ratio = {spacing['spacing_ratio']:.4f} "
        f"({spacing['classification']})"
    )
    keps_1e4 = next((e for e in keps["entries"] if e["epsilon"] == 1e-4), None)
    if keps_1e4 is not None:
        print(
            f"  kappa_eps(eps=1e-4) = {keps_1e4['kappa_epsilon']:.4e} "
            f"(rank {keps_1e4['effective_rank']})"
        )

    print("Computing delta (phase concentration)...")
    d = phase_discretization(K, n_samples=args.n_phase_samples)
    print(
        f"  delta_max = {d['delta_max']:.4f}   delta_mean = {d['delta_mean']:.4f}   frac_near_integer = {d['frac_near_integer']:.3f}"
    )

    print("Computing synthetic angular drift W (frequency-window sweep)...")
    drift = synthetic_angular_drift(K)
    print(f"  W = {drift:+.4f} turns (not a winding number)")

    sv_top = [float(x) for x in S.abs()[:32].tolist()]

    record = {
        "timestamp": time.time(),
        "checkpoint": f"{args.checkpoint_dir}/{args.checkpoint_name}",
        "n_params": n_params,
        "K_shape": list(K.shape),
        "K_dtype": str(K.dtype),
        "kappa": k["kappa"],
        "sigma_max": k["sigma_max"],
        "sigma_min": k["sigma_min"],
        "n_singular": k["n_singular"],
        "sigma_top16": k["sigma_top16"],
        "spacing": spacing,
        "kappa_epsilon": keps,
        "delta_max": d["delta_max"],
        "delta_mean": d["delta_mean"],
        "delta_median": d["delta_median"],
        "frac_near_integer": d["frac_near_integer"],
        "delta_n_samples": d["n_samples"],
        "angular_drift_synthetic": drift,
        "angular_drift_note": "synthetic: window sweep over frequency modes, "
        "NOT a temporal training trajectory and NOT a "
        "winding number",
        "sv_top32": sv_top,
    }

    if args.controls:
        print("\n=== Pre-registered controls ===")
        K_init = fresh_kernel(cfg, cfg.RANDOM_SEED)
        K_random = fresh_kernel(cfg, cfg.RANDOM_SEED + 1)
        trained_S = S.abs()
        controls = {
            "init_spectrum": spectrum_comparison(
                trained_S, K_init, f"init(seed={cfg.RANDOM_SEED})"
            ),
            "random_weight_ablation": spectrum_comparison(
                trained_S, K_random, f"random(seed={cfg.RANDOM_SEED + 1})"
            ),
            "surrogate_angular_drift": surrogate_phase_test(
                synthetic_sweep_increments(K),
                n_replicates=args.n_surrogates,
                seed=0,
            ),
            "gauge_comparison": gauge_comparison(K),
            "closed_loop_init_to_trained": closed_loop_report(
                K_init, K, n_steps=args.closed_loop_steps
            ),
        }
        record["controls"] = controls
        for key in ("init_spectrum", "random_weight_ablation"):
            c = controls[key]
            print(
                f"  {key}: sigma_lead={c['sigma_lead']:.4f} "
                f"band=[{c['band_top16'][0]:.4f},{c['band_top16'][1]:.4f}] "
                f"trained_inside={c['trained_inside_reference_band']}"
            )
        sur = controls["surrogate_angular_drift"]
        print(
            f"  surrogate W: observed={sur['observed_abs_turns']:.4f} "
            f"null95={sur['null_q95_abs_turns']:.4f} p={sur['p_value']:.4f}"
        )
        gc = controls["gauge_comparison"]
        print(
            f"  gauge: raw={gc['raw_angular_drift']:+.4f} "
            f"fixed={gc['gauge_fixed_angular_drift']:+.4f}"
        )
        cl = controls["closed_loop_init_to_trained"]
        print(
            f"  closed loop: raw={cl['raw_loop_turns']:+.4f} "
            f"fixed={cl['gauge_fixed_loop_turns']:+.4f} "
            f"residual(raw)={cl['raw_residual_to_integer']:+.4f} "
            f"residual(fixed)={cl['gauge_fixed_residual_to_integer']:+.4f}"
        )
        del K_init, K_random

    if args.context_diagnostic:
        print("\n=== Context-Length Diagnostic ===")
        from topogpt3.train import TopoGPT3Config

        tracker_cfg = TopoGPT3Config(
            SCALE="small", GRASS_FISHER_BATCHES=40, GRASS_FISHER_GRADS=64
        )
        tracker = GrassmannianTracker(
            tracker_cfg, __import__("logging").getLogger("ctx_diag")
        )
        dev = str(next(model.parameters()).device)
        ctx_results = context_length_diagnostic(model, tracker, device=dev)
        record["context_diagnostic"] = ctx_results
        print("  Fisher gap vs context:")
        for i, ctx_len in enumerate(ctx_results["context_lengths"]):
            fg = ctx_results["fisher_gap"][i]
            fgn = ctx_results["fisher_gap_normalized"][i]
            fgm = ctx_results["fisher_gap_vs_mp"][i]
            dm = ctx_results["delta_max"][i]
            print(
                f"    ctx={ctx_len:>5}  fisher_gap={fg!s:>16} "
                f"norm={fgn!s:>10} MP={fgm!s:>10} delta_max={dm:.4f}"
            )

        if ctx_results.get("phase_collapse_at_ctx"):
            print(
                f"  WARNING: phase collapse detected at "
                f"ctx={ctx_results['phase_collapse_at_ctx']}"
            )
        else:
            print("  No phase collapse detected within tested lengths.")

    with open(out_path, "w") as f:
        f.write(json.dumps(record) + "\n")
    print(f"\nWrote: {out_path}")
    print()
    print("=" * 60)
    print("INTERPRETATION (ver registro de metricas):")
    print("=" * 60)
    if k["kappa"] < 10:
        print(f"  kappa = {k['kappa']:.2e}  -> espectro bien condicionado")
    elif k["kappa"] < 1e4:
        print(f"  kappa = {k['kappa']:.2e}  -> condicionamiento intermedio")
    else:
        print(f"  kappa = {k['kappa']:.2e}  -> espectro mal condicionado")
    if d["delta_max"] < 0.05:
        print(
            f"  delta_max = {d['delta_max']:.4f}  -> fases concentradas "
            f"cerca del retículo"
        )
    elif d["delta_max"] < 0.25:
        print(f"  delta_max = {d['delta_max']:.4f}  -> fases parcialmente concentradas")
    else:
        print(f"  delta_max = {d['delta_max']:.4f}  -> fases difusas")
    print(
        "  Nota: concentracion de fase no implica orden topologico; "
        "Phi es indefinido para modelado de codigo."
    )


if __name__ == "__main__":
    main()
