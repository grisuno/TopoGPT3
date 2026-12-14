#!/usr/bin/env python3
"""
TopoGPT3: Grassmannian / Berry-Holonomy extension of TopoGPT2

Author: Gris Iscomeback
License: GPL v3

Lo nuevo respecto a model.py
---------------------------------
1. Espacio base: Grassmanniana Gr(r, N) sobre el tensor de kernels espectrales
   K(theta) en C^{N_f x N_c}. El estado geometrico vive en U_r(theta) en St(r,N)/U(r),
   con r elegido dinamicamente por el "elbow" del espectro singular de K.
2. Fisher gap funcional:    Delta_F(theta) = lambda_r(Sigma_F) - lambda_{r+1}(Sigma_F)
   estimado por covarianza empirica de gradientes (mini-batch) o por scores.
3. Conexion de Berry discreta:  A_n = i * U_n^dagger (U_{n+1} - U_n)
   y holonomia acumulada      U_Gamma = P prod_n exp(-i A_n)  en U(r).
4. Distancia de conjugacion en SU(2) (cuaternionico, r=1 efectivo):
       d_conj(U1, U2) = min_{g in SU(2)} || U1 - g U2 g^{-1} ||_F
5. Deriva angular neta W = (1/2pi) sum d arg: proxy barato, NO un numero de
   winding. La trayectoria es abierta (depende de gauge) y |W| < 1 implica que
   no se completo ni una vuelta.
6. Curriculum por dataset, de mas simple a mas dificil:
       Tier 1: CodeAlpaca               (instrucciones cortas)
       Tier 2: Code-Feedback-Filtered   (chat / explicacion paso a paso)
       Tier 3: Magicoder-Evol-Instruct-110K (problemas complejos)
       Tier 4: Tiny-The-Stack           (codigo real multilenguaje)
   Cada tier mantiene splits train / val / holdout *disjuntos*.
   El conjunto HOLDOUT nunca se ve durante entrenamiento; se usa
   solo para medir generalizacion verdadera al final de cada tier
   y al final del pipeline.

Diseno
------
- Reutiliza la arquitectura TopoGPT2 (tokenizador BPE, modelo cuaternionico
  con torus + spectral autoencoder) cargandola dinamicamente desde model.py.
- Anade encima la maquinaria geometrica nueva en GrassmannianTracker.
- Entrenamiento orquestado por TopoGPT3Trainer que itera 4 tiers en orden,
  con seq_len progresivo y evaluacion en holdout disjunto.

CLI
---
    python train.py --prepare-data            descarga + tokeniza los 4 tiers
    python train.py --train                   entrena el curriculum completo
    python train.py --train --start-tier 2    arranca desde un tier concreto
    python train.py --eval-holdout            evalua sobre holdouts disjuntos
    python train.py --resume                  reanuda desde el ultimo checkpoint
"""

from __future__ import annotations

import argparse
import itertools
import json
import logging
import math
import os
import sys
import time
from collections import deque
from contextlib import nullcontext
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

import numpy as np
import torch
import torch.distributed as dist
import torch.nn as nn
import torch.nn.functional as F

from .devices import rank_device_index
from .diagnostics import (
    gauge_fix_columns,
    mp_mean_spacing,
    normalized_gap,
    phase_increment,
)
from .losses import LMLossModule, chunked_head_ce
from .model import (
    BPETokenizer,
    QuaternionSpectralLayer,
    SpectralAutoencoder,
    TopoGPT2,
    TopoGPT2Config,
    set_seed,
    setup_logger,
)


# ============================================================================
# CONFIGURACION
# ============================================================================

@dataclass
class TopoGPT3Config:
    """Configuracion del pipeline TopoGPT3 (Grassmanniana + curriculum)."""

    # --- Modelo: hereda TopoGPT2 ---
    SCALE: str = "small"            # micro | small | medium | gpt2
    DEVICE: str = "cuda" if torch.cuda.is_available() else "cpu"
    RANDOM_SEED: int = 42
    USE_AMP: bool = True
    GRADIENT_CHECKPOINTING: bool = True

    # --- Hyperparams de entrenamiento ---
    BATCH_SIZE: int = 4
    GRAD_ACCUM_STEPS: int = 8
    LEARNING_RATE: float = 3e-4
    WEIGHT_DECAY: float = 0.1
    GRADIENT_CLIP_NORM: float = 1.0
    WARMUP_RATIO: float = 0.05

    # --- Curriculum (tiers x epocas) ---
    TIER_EPOCHS: Tuple[int, int, int, int] = (2, 2, 3, 3)
    TIER_SEQ_LEN: Tuple[int, int, int, int] = (128, 192, 256, 256)
    TIER_NAMES: Tuple[str, str, str, str] = (
        "codealpaca",
        "code_feedback",
        "magicoder_evol",
        "tiny_the_stack",
    )

    # --- Datasets (HuggingFace IDs) ---
    HF_CODEALPACA: str = "sahil2801/CodeAlpaca-20k"
    HF_CODE_FEEDBACK: str = "m-a-p/CodeFeedback-Filtered-Instruction"
    HF_MAGICODER: str = "ise-uiuc/Magicoder-Evol-Instruct-110K"
    HF_TINY_STACK: str = "bigcode/the-stack-smol"
    # Cadena de fallbacks publicos (sin autenticacion HF) si bigcode/the-stack-smol
    # esta gated. Se prueban en orden hasta que uno funcione.
    HF_TINY_STACK_FALLBACKS: Tuple[str, ...] = (
        "codeparrot/codeparrot-clean-valid",
        "flytech/python-codes-25k",
        "iamtarun/python_code_instructions_18k_alpaca",
    )

    # --- Splits ---
    VAL_FRACTION: float = 0.05         # validacion durante entrenamiento
    HOLDOUT_FRACTION: float = 0.05     # NUNCA visto, medicion de generalizacion
    SPLIT_SEED: int = 1337             # determinismo del split por dataset

    # --- Tokens por tier (limites de seguridad) ---
    MAX_TOKENS_PER_TIER: Tuple[int, int, int, int] = (
        20_000_000,    # CodeAlpaca chico
        80_000_000,    # CodeFeedback medio
        100_000_000,   # Magicoder
        500_000_000,   # Tiny-The-Stack ~1GB
    )

    # --- Algebra espectral (arma de arquitectura, mismo state_dict) ---
    # 'hamilton': producto de Hamilton completo (default historico).
    # 'tying':    producto componente a componente (capa real con tying).
    SPECTRAL_ALGEBRA: str = "hamilton"

    # --- Grassmanniana ---
    GRASS_TRACK_EVERY: int = 200       # steps entre snapshots de U_r
    GRASS_MAX_RANK: int = 16           # tope para r (elbow se calcula <=)
    GRASS_ELBOW_RATIO: float = 0.05    # corte relativo del elbow
    GRASS_FISHER_BATCHES: int = 40     # batches para estimar Sigma_F (>= r_max+2)
    GRASS_FISHER_GRADS: int = 64       # gradientes muestrales para Sigma_F

    # --- Optimizacion: Gauss para multiplicacion compleja (3 mults en vez de 4) ---
    USE_GAUSS_COMPLEX_MULT: bool = True

    # --- Mediciones de eficiencia ---
    EFFICIENCY_THROUGHPUT_BATCHES: int = 20   # batches para cronometrar tok/s
    # Factor heuristico para activaciones por token (multiplo de D_MODEL guardado en memoria);
    # 12 corresponde a Q,K,V,attn-out + 2 FFN + residuales por capa.
    GRADIENT_CHECKPOINTING_FACTOR: int = 12

    # --- Progressive Window Sizes (Sliding Window Attention) ---
    PROGRESSIVE_WINDOW: Tuple[int, int, int, int] = (64, 96, 128, 128)

    # --- Paths ---
    DATA_CACHE: str = "data_topogpt3"
    CHECKPOINT_DIR: str = "checkpoints_topogpt3"
    LOG_FILE: str = "topogpt3_history.jsonl"

    # --- Logging / checkpoint ---
    LOG_INTERVAL_STEPS: int = 50
    CHECKPOINT_EVERY_MIN: int = 15
    MAX_CHECKPOINTS: int = 5

    # --- Limites de seguridad ---
    MAX_TRAIN_BATCHES_PER_EPOCH: int = 0   # 0 = sin limite
    MAX_EVAL_BATCHES: int = 200            # cap a evaluacion para no saturar

    # --- Long context ---
    CE_CHUNK: int = 0   # >0: head + CE por trozos de N posiciones (sin logits [B,L,V]); 0 = legacy
    BRAIN_CHUNK: int = 0   # >0: QuaternionTorusBrain por trozos de N tokens (checkpoint anidado)
    ATTN_BACKEND: str = "block"   # ventana: block | flex | dense (ver topogpt3/attention.py)
    OPTIM: str = "adamw"   # adamw | adamw8bit (requiere el extra opcional bitsandbytes)
    DATALOADER_WORKERS: int = 2   # 0 = carga en el proceso principal

    # --- Fases long-context (--long-ctx), despues del curriculum ---
    # Se entrenan sobre el tier LONGCTX_TIER (codigo real, ficheros largos).
    # MAX_SEQ_LEN del modelo sigue siendo max(TIER_SEQ_LEN) (compatibilidad de
    # checkpoints: RoPE reconstruye su cache bajo demanda, sin pesos nuevos).
    LONGCTX_TIER: int = 3
    LONGCTX_SEQ_LENS: Tuple[int, ...] = (8192, 16384, 32768)
    LONGCTX_EPOCHS: Tuple[int, ...] = (1, 1, 1)
    # Ventana y MEMORY_SEGMENT_LEN por fase (escalan con el contexto).
    LONGCTX_WINDOWS: Tuple[int, ...] = (1024, 2048, 4096)
    # YaRN: con ventana deslizante la distancia relativa maxima es la ventana,
    # asi que el factor por defecto (0 = auto) es W / max(TIER_SEQ_LEN).
    LONGCTX_YARN_FACTOR: float = 0.0
    LONGCTX_DIAG: bool = True            # Fisher gap + delta antes/despues de cada fase
    LONGCTX_DIAG_BATCHES: int = 4        # batches (gradientes) para Sigma_F en el diag
    LONGCTX_DELTA_MIN: float = 0.01      # gate de colapso de fase (T5.3)
    LONGCTX_ENABLED: bool = False        # --long-ctx: corre las fases tras el curriculum
    LONGCTX_REPORT: str = "plans/longctx_report.md"

    # --- DDP asimetrico (Fase 4) ---
    DDP: bool = False
    # Longitudes por rank, en orden de rank (0 = GPU grande): (32768, 16384).
    SEQ_LENS: Tuple[int, ...] = ()
    DDP_TIMEOUT_MIN: int = 30

    def build_topogpt2_config(self, max_seq_len: int,
                              attn_window: Optional[int] = None) -> TopoGPT2Config:
        cfg = TopoGPT2Config(
            DEVICE=self.DEVICE,
            RANDOM_SEED=self.RANDOM_SEED,
            USE_AMP=self.USE_AMP,
            SCALE=self.SCALE,
            BATCH_SIZE=self.BATCH_SIZE,
            GRAD_ACCUM_STEPS=self.GRAD_ACCUM_STEPS,
            LEARNING_RATE=self.LEARNING_RATE,
            WEIGHT_DECAY=self.WEIGHT_DECAY,
            GRADIENT_CLIP_NORM=self.GRADIENT_CLIP_NORM,
            WARMUP_RATIO=self.WARMUP_RATIO,
            GRADIENT_CHECKPOINTING=self.GRADIENT_CHECKPOINTING,
            CHECKPOINT_DIR=self.CHECKPOINT_DIR,
            DATA_DIR=self.DATA_CACHE,
        )
        cfg.MAX_SEQ_LEN = max_seq_len
        if attn_window is not None and attn_window > 0:
            cfg.ATTN_WINDOW = attn_window
        cfg.BRAIN_CHUNK = self.BRAIN_CHUNK
        cfg.ATTN_BACKEND = self.ATTN_BACKEND
        cfg.SPECTRAL_ALGEBRA = self.SPECTRAL_ALGEBRA
        return cfg


def build_optimizer(model: nn.Module, config: TopoGPT3Config) -> torch.optim.Optimizer:
    """AdamW (default) or bitsandbytes AdamW8bit when OPTIM == 'adamw8bit'.

    All parameters are real fp32 tensors (complex kernels are stored as kr/ki
    pairs), so 8-bit optimizer states are applicable without special cases.
    """
    kwargs = dict(lr=config.LEARNING_RATE, weight_decay=config.WEIGHT_DECAY,
                  betas=(0.9, 0.95))
    if config.OPTIM == "adamw":
        return torch.optim.AdamW(model.parameters(), **kwargs)
    if config.OPTIM == "adamw8bit":
        try:
            import bitsandbytes as bnb
        except ImportError as exc:
            raise RuntimeError(
                "OPTIM=adamw8bit requiere bitsandbytes: pip install -e '.[bnb]'"
            ) from exc
        return bnb.optim.AdamW8bit(model.parameters(), **kwargs)
    raise ValueError(f"OPTIM desconocido: {config.OPTIM!r} (adamw|adamw8bit)")


# ============================================================================
# GRASSMANNIAN TRACKER
# ============================================================================

class GrassmannianTracker:
    """
    Observables geometricos sobre la trayectoria SGD.

    En cada snapshot:
      - Apila los kernels espectrales (kr_*, ki_*) del modelo en
        K(theta) en C^{N_f x N_c}.
      - SVD truncada -> U_r(theta) en St(r,N).
      - Rango r dinamico por elbow de los valores singulares.
      - Gap funcional Delta_F estimado por covarianza de gradientes
        muestrales (proxy de la matriz de Fisher).
      - Conexion de Berry discreta entre snapshots consecutivos:
           A_n = i * U_n^dagger (U_{n+1} - U_n)
        Holonomia acumulada U_Gamma = P prod_n exp(-i A_n) en U(r).
      - Distancia de conjugacion en SU(2) (r=1 efectivo cuaternionico).
      - Deriva angular neta W (trayectoria abierta, dependiente de gauge;
        NO es un numero de winding) y su version con gauge fijado.

    Registro de metricas (una definicion por simbolo):
      sigma_i  valores singulares dominantes del SVD truncado r=16 de K.
               Siempre se reporta tambien el valor en inicializacion.
      gamma_P  fase de Pancharatnam en camino abierto: dependiente de gauge,
               no cuantizada.
      W        (1/2pi) sum d arg <U_n|U_{n+1}> en vueltas. |W|<1 = ninguna
               vuelta completa.
      Delta_F  lambda_r - lambda_{r+1} de Fisher empirica. La positividad es
               generica; se reporta normalizada y contra nulo Marchenko-Pastur.
      r        ratio medio de espaciados singulares consecutivos.

    Todos los calculos viven en CPU/float32 para no contaminar AMP.
    """

    def __init__(self, config: TopoGPT3Config, logger: logging.Logger):
        self.config = config
        self.logger = logger
        self.U_prev: Optional[torch.Tensor] = None
        self.U_holo: Optional[torch.Tensor] = None     # holonomia acumulada
        self.U_init: Optional[torch.Tensor] = None     # subespacio inicial
        self.U_prev_drift: Optional[torch.Tensor] = None
        self.U_prev_gauge: Optional[torch.Tensor] = None
        self.angular_drift: float = 0.0
        self.angular_drift_gauge: float = 0.0
        self.sigma_init: Optional[torch.Tensor] = None
        self.rank_init: Optional[int] = None
        self.fisher_samples: int = 0
        self.fisher_dim: int = 0
        self.history: List[Dict[str, Any]] = []

    # ------------------------------------------------------------------
    # Construccion del tensor de kernels K(theta)
    # ------------------------------------------------------------------

    @staticmethod
    def _stack_spectral_kernels(model: nn.Module) -> torch.Tensor:
        """
        Devuelve K(theta) en C^{N_f x N_c}:
          - filas = frecuencias planas (todos los modos espaciales de todos los kernels)
          - columnas = canales (in_q * out_q por componente cuaternionico, sumados)
        """
        rows: List[torch.Tensor] = []
        with torch.no_grad():
            for name, mod in model.named_modules():
                if isinstance(mod, QuaternionSpectralLayer):
                    in_q = mod.in_q
                    out_q = mod.out_q
                    for c in ("w", "x", "y", "z"):
                        kr = getattr(mod, f"kr_{c}").detach().cpu().float()
                        ki = getattr(mod, f"ki_{c}").detach().cpu().float()
                        K = torch.complex(kr, ki)            # [in_q, out_q, H, W']
                        K = K.permute(2, 3, 0, 1).contiguous()
                        H, Wp, Iq, Oq = K.shape
                        K = K.reshape(H * Wp, Iq * Oq)
                        rows.append(K)
        if not rows:
            return torch.zeros(1, 1, dtype=torch.complex64)
        max_cols = max(r.shape[1] for r in rows)
        padded = []
        for r in rows:
            if r.shape[1] < max_cols:
                pad = torch.zeros(
                    r.shape[0], max_cols - r.shape[1], dtype=r.dtype
                )
                r = torch.cat([r, pad], dim=1)
            padded.append(r)
        return torch.cat(padded, dim=0)

    # ------------------------------------------------------------------
    # SVD truncada + eleccion de rango por elbow
    # ------------------------------------------------------------------

    def _elbow_rank(self, sigmas: torch.Tensor) -> int:
        """Punto donde el valor singular cae por debajo de elbow_ratio * sigma_max."""
        s = sigmas.float()
        if s.numel() == 0:
            return 1
        cutoff = self.config.GRASS_ELBOW_RATIO * float(s[0])
        r = int((s > cutoff).sum().item())
        return max(1, min(r, self.config.GRASS_MAX_RANK))

    def _dominant_subspace(self, K: torch.Tensor) -> Tuple[torch.Tensor, torch.Tensor, int]:
        """
        SVD compacta y truncada.
        Devuelve (U_r, sigmas, r) con U_r en C^{N_f x r} ortonormal.
        """
        try:
            U, S, _Vh = torch.linalg.svd(K, full_matrices=False)
        except RuntimeError as exc:
            self.logger.warning(f"SVD fallida en K({tuple(K.shape)}): {exc}")
            return torch.eye(K.shape[0], 1, dtype=K.dtype), torch.tensor([1.0]), 1
        r = self._elbow_rank(S.abs())
        return U[:, :r].contiguous(), S[:r].abs(), r

    # ------------------------------------------------------------------
    # Fisher gap por covarianza de gradientes (proxy de Sigma_F)
    # ------------------------------------------------------------------

    @staticmethod
    def _flatten_grads(model: nn.Module, max_per_tensor: int = 256) -> Optional[torch.Tensor]:
        """Concatena un sub-sample de gradientes para mantener costo acotado."""
        parts: List[torch.Tensor] = []
        for p in model.parameters():
            if p.grad is None or not p.is_floating_point():
                continue
            g = p.grad.detach()
            if torch.isnan(g).any() or torch.isinf(g).any():
                continue
            flat = g.flatten().float().cpu()
            if flat.numel() > max_per_tensor:
                step = max(1, flat.numel() // max_per_tensor)
                flat = flat[::step][:max_per_tensor]
            parts.append(flat)
        if not parts:
            return None
        return torch.cat(parts)

    def estimate_fisher_gap(
        self,
        model: nn.Module,
        dataloader: Iterable,
        vocab_size: int,
        r_target: int,
    ) -> Tuple[float, torch.Tensor, int]:
        """
        Sigma_F ~= (1/M) sum_m g_m g_m^T  (covarianza muestral de gradientes).
        Delta_F = lambda_{r_eff} - lambda_{r_eff+1}, donde r_eff = min(r_target, M-2)
        para no salir del rango efectivo del estimador con M gradientes.
        Devuelve (gap, eigs_desc, r_eff).
        """
        device = next(model.parameters()).device
        was_training = model.training
        model.train()
        samples: List[torch.Tensor] = []
        n_batches = 0
        for batch in dataloader:
            if n_batches >= self.config.GRASS_FISHER_BATCHES:
                break
            if len(samples) >= self.config.GRASS_FISHER_GRADS:
                break
            bx, by = batch
            bx = bx.to(device, non_blocking=True)
            by = by.to(device, non_blocking=True)
            model.zero_grad(set_to_none=True)
            try:
                if getattr(self.config, "CE_CHUNK", 0) > 0:
                    # Misma CE media, sin materializar [B, L, V] (contexto largo).
                    hidden, _, _ = model(bx, return_hidden=True)
                    loss_sum, _, n_tok = chunked_head_ce(
                        hidden, by, model.lm_head, chunk=self.config.CE_CHUNK)
                    loss = loss_sum / max(n_tok, 1)
                else:
                    logits, _, _ = model(bx)
                    loss = F.cross_entropy(
                        logits.view(-1, vocab_size), by.view(-1)
                    )
                loss.backward()
            except RuntimeError as exc:
                self.logger.warning(f"Fisher backward fallido: {exc}")
                model.zero_grad(set_to_none=True)
                continue
            g = self._flatten_grads(model)
            if g is not None:
                samples.append(g)
            n_batches += 1
        model.zero_grad(set_to_none=True)
        if not was_training:
            model.eval()
        M = len(samples)
        if M < 3:
            empty = torch.zeros(1)
            return float("nan"), empty, 0
        D = min(s.numel() for s in samples)
        G = torch.stack([s[:D] for s in samples], dim=0)
        self.fisher_samples = int(G.shape[0])
        self.fisher_dim = int(D)
        gram = (G @ G.t()) / max(G.shape[0] - 1, 1)
        try:
            eigs = torch.linalg.eigvalsh(gram).real.clamp(min=0)
        except RuntimeError:
            empty = torch.zeros(1)
            return float("nan"), empty, 0
        eigs, _ = torch.sort(eigs, descending=True)
        r_eff = max(1, min(r_target, M - 2))
        if r_eff >= eigs.numel():
            r_eff = max(1, eigs.numel() - 1)
        gap = float((eigs[r_eff - 1] - eigs[r_eff]).item())
        return gap, eigs, r_eff

    # ------------------------------------------------------------------
    # Berry connection y holonomia discreta
    # ------------------------------------------------------------------

    @staticmethod
    def _project_unitary(M: torch.Tensor) -> torch.Tensor:
        """Proyeccion a U(r) por descomposicion polar (M ~= U H -> retorna U)."""
        U_l, _S, Vh = torch.linalg.svd(M, full_matrices=False)
        return U_l @ Vh

    def update_holonomy(self, U_new: torch.Tensor) -> Optional[torch.Tensor]:
        """
        Holonomia discreta:
            T_n = U_n^dagger U_{n+1}  en C^{r x r}  (transporte paralelo discreto)
            U_Gamma <- T_n * U_Gamma  (acumulado)
        Tras cada paso, U_Gamma se proyecta a U(r) para evitar deriva numerica.
        """
        if self.U_prev is None:
            self.U_prev = U_new
            self.U_init = U_new
            self.U_holo = torch.eye(U_new.shape[1], dtype=U_new.dtype)
            return self.U_holo
        # Asegurar misma forma (kernel puede haber cambiado de tamano si r vario)
        r_min = min(self.U_prev.shape[1], U_new.shape[1])
        rows = min(self.U_prev.shape[0], U_new.shape[0])
        Up = self.U_prev[:rows, :r_min]
        Un = U_new[:rows, :r_min]
        T = Up.conj().transpose(0, 1) @ Un
        T = self._project_unitary(T)
        if self.U_holo is None or self.U_holo.shape != T.shape:
            self.U_holo = torch.eye(T.shape[0], dtype=T.dtype)
        self.U_holo = self._project_unitary(T @ self.U_holo)
        self.U_prev = U_new
        return self.U_holo

    @staticmethod
    def conjugation_distance_su2(U1: torch.Tensor, U2: torch.Tensor) -> float:
        """
        Para U1, U2 en U(1)/U(2):  d_conj(U1, U2) = min_g || U1 - g U2 g^{-1} ||_F.
        En U(1) coincide con |U1 - U2|.
        En SU(2) se reduce a comparar |Tr(U1)| con |Tr(U2)| (clase de conjugacion).
        """
        n = U1.shape[0]
        if n == 1:
            return float(torch.linalg.norm(U1 - U2).real.item())
        t1 = torch.trace(U1)
        t2 = torch.trace(U2)
        return float(abs(abs(t1) - abs(t2)).item())

    # ------------------------------------------------------------------
    # Deriva angular neta (NO winding)
    # ------------------------------------------------------------------

    def _accumulate_angular_drift(
        self,
        u_new: torch.Tensor,
        previous: Optional[torch.Tensor],
        accumulator: float,
    ) -> Tuple[float, torch.Tensor]:
        """Acumula ``d arg <U_prev | U_new> / 2pi`` en vueltas.

        Devuelve ``(acumulado, U_new)``. El primer snapshot no tiene
        incremento: no hay trayectoria previa. El valor es dependiente de
        gauge porque el camino de checkpoints es abierto.
        """
        if previous is None:
            return accumulator, u_new
        increment = phase_increment(previous, u_new)
        return accumulator + increment / (2 * math.pi), u_new

    # ------------------------------------------------------------------
    # Snapshot completo
    # ------------------------------------------------------------------

    def snapshot(
        self,
        model: nn.Module,
        step: int,
        dataloader: Optional[Iterable] = None,
        vocab_size: Optional[int] = None,
    ) -> Dict[str, Any]:
        K = self._stack_spectral_kernels(model)
        U_r, sigmas, r = self._dominant_subspace(K)

        if self.sigma_init is None and sigmas.numel() > 0:
            self.sigma_init = sigmas.detach().clone()
            self.rank_init = int(r)
        sigma_lead = float(sigmas[0].item()) if sigmas.numel() > 0 else 0.0
        sigma_lead_init = (
            float(self.sigma_init[0].item())
            if self.sigma_init is not None
            else sigma_lead
        )
        sigma_lead_rel = (
            sigma_lead / sigma_lead_init if sigma_lead_init > 0 else float("nan")
        )

        self.angular_drift, self.U_prev_drift = self._accumulate_angular_drift(
            U_r, self.U_prev_drift, self.angular_drift
        )
        U_gauge = gauge_fix_columns(U_r)
        self.angular_drift_gauge, self.U_prev_gauge = self._accumulate_angular_drift(
            U_gauge, self.U_prev_gauge, self.angular_drift_gauge
        )
        holo = self.update_holonomy(U_r)
        d_conj_init = (
            self.conjugation_distance_su2(self.U_init.conj().transpose(0, 1) @ self.U_init,
                                          U_r.conj().transpose(0, 1) @ U_r)
            if self.U_init is not None else 0.0
        )

        # Berry phase = arg det(U_Gamma). Dependiente de gauge en camino abierto.
        if holo is not None and holo.numel() > 0:
            det_holo = torch.linalg.det(holo)
            berry = float(torch.atan2(det_holo.imag, det_holo.real).item())
            holo_norm = float(torch.linalg.norm(holo).real.item())
        else:
            berry = 0.0
            holo_norm = 0.0

        delta_f = float("nan")
        lambda_r = float("nan")
        lambda_r1 = float("nan")
        gap_normalized = float("nan")
        mp_gamma = float("nan")
        mp_spacing = float("nan")
        gap_vs_mp = float("nan")
        r_eff_fisher = 0
        if dataloader is not None and vocab_size is not None:
            delta_f, eigs, r_eff_fisher = self.estimate_fisher_gap(
                model, dataloader, vocab_size, r
            )
            sigma_max = float(eigs[0].item()) if eigs.numel() > 0 else 0.0
            sigma_min = float(eigs[eigs > 1e-12].min().item()) if (eigs > 1e-12).any() else 0.0
            kappa_F = (sigma_max / sigma_min) if sigma_min > 0 else float("inf")
            if r_eff_fisher >= 1 and eigs.numel() > r_eff_fisher:
                lambda_r = float(eigs[r_eff_fisher - 1].item())
                lambda_r1 = float(eigs[r_eff_fisher].item())
                gap_normalized = normalized_gap(lambda_r, lambda_r1)
                mp_spacing = mp_mean_spacing(
                    self.fisher_samples, self.fisher_dim, eigs
                )
                mp_gamma = self.fisher_dim / max(self.fisher_samples, 1)
                if math.isfinite(mp_spacing) and mp_spacing > 0:
                    gap_vs_mp = delta_f / mp_spacing
        else:
            kappa_F = float("inf")

        snap = {
            "step": step,
            "rank_r": int(r),
            "rank_init": int(self.rank_init) if self.rank_init is not None else 0,
            "rank_changed": bool(
                self.rank_init is not None and int(r) != int(self.rank_init)
            ),
            "fisher_r_eff": int(r_eff_fisher),
            "sigma_max": float(sigmas[0].item()) if sigmas.numel() > 0 else 0.0,
            "sigma_min": float(sigmas[-1].item()) if sigmas.numel() > 0 else 0.0,
            "sigma_lead_init": sigma_lead_init,
            "sigma_lead_rel_change": sigma_lead_rel,
            "fisher_gap": delta_f,
            "fisher_lambda_r": lambda_r,
            "fisher_lambda_r1": lambda_r1,
            "fisher_gap_normalized": gap_normalized,
            "fisher_mp_gamma": mp_gamma,
            "fisher_mp_mean_spacing": mp_spacing,
            "fisher_gap_vs_mp": gap_vs_mp,
            "fisher_kappa": kappa_F,
            "berry_phase": berry,
            "angular_drift": self.angular_drift,
            "angular_drift_gauge_fixed": self.angular_drift_gauge,
            "holo_frobenius": holo_norm,
            "d_conj_to_init": d_conj_init,
        }
        self.history.append(snap)
        return snap

    def format_log(self, snap: Dict[str, Any]) -> str:
        df = snap.get("fisher_gap", float("nan"))
        r_eff = snap.get("fisher_r_eff", 0)
        if r_eff <= 0:
            df_str = "skip"
            r_str = "-"
            extra = ""
        elif math.isfinite(df):
            df_str = f"{df:.3e}"
            r_str = str(r_eff)
            extra = (
                f" norm={snap['fisher_gap_normalized']:+.3f}"
                f" MP={snap['fisher_gap_vs_mp']:.2f}x"
            )
        else:
            df_str = "nan"
            r_str = str(r_eff)
            extra = ""
        return (
            f"r={snap['rank_r']:>2d}/{snap['rank_init']:>2d} "
            f"sig=[{snap['sigma_max']:.3e},{snap['sigma_min']:.3e}] "
            f"rel={snap['sigma_lead_rel_change']:.3f} "
            f"Delta_F@r{r_str}={df_str}{extra} "
            f"W={snap['angular_drift']:+.3f} Wgf={snap['angular_drift_gauge_fixed']:+.3f} "
            f"berry={snap['berry_phase']:+.3f} "
            f"||U_G||={snap['holo_frobenius']:.3f} "
            f"d_conj={snap['d_conj_to_init']:.3e}"
        )

    def save(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as f:
            for s in self.history:
                f.write(json.dumps(s) + "\n")


# ============================================================================
# GAUSS / KARATSUBA: 3 multiplicaciones reales por multiplicacion compleja
# ============================================================================

def _gauss_complex_contract(self, W: torch.Tensor, X: torch.Tensor) -> torch.Tensor:
    """Sustituye QuaternionSpectralLayer._contract usando el truco de Gauss.

    Para (Wr + i Wi)(Xr + i Xi) la version naive requiere 4 productos reales:
        Yr = Wr Xr - Wi Xi
        Yi = Wr Xi + Wi Xr
    Gauss (Karatsuba) baja a 3 productos reales:
        m1 = Wr * Xr
        m2 = Wi * Xi
        m3 = (Wr + Wi) * (Xr + Xi)
        Yr = m1 - m2
        Yi = m3 - m1 - m2

    Importante (AMP): el _contract original opera sobre complex64 y PyTorch no
    autocastea operaciones complejas; el resultado es complex64. Si dejamos que
    autocast convierta nuestros einsums reales a fp16, la dtype de salida cambia
    y rompe el scatter_add_ corriente abajo en QuaternionTorusBrain. Por eso
    desactivamos autocast aqui y forzamos fp32 para preservar la semantica.
    """
    device_type = W.device.type if W.device.type in ("cuda", "cpu") else "cpu"
    with torch.amp.autocast(device_type=device_type, enabled=False):
        Wr = W.real.float()
        Wi = W.imag.float()
        Xr = X.real.float()
        Xi = X.imag.float()
        m1 = torch.einsum("iohw,bihw->bohw", Wr, Xr)
        m2 = torch.einsum("iohw,bihw->bohw", Wi, Xi)
        m3 = torch.einsum("iohw,bihw->bohw", Wr + Wi, Xr + Xi)
        Yr = m1 - m2
        Yi = m3 - m1 - m2
        return torch.complex(Yr, Yi)


_GAUSS_PATCH_APPLIED = False


def apply_gauss_patch(logger: Optional[logging.Logger] = None) -> None:
    """Activa la version Gauss de _contract en QuaternionSpectralLayer.
    Idempotente: solo parchea una vez por proceso."""
    global _GAUSS_PATCH_APPLIED
    if _GAUSS_PATCH_APPLIED:
        return
    QuaternionSpectralLayer._contract_original = QuaternionSpectralLayer._contract  # type: ignore[attr-defined]
    QuaternionSpectralLayer._contract = _gauss_complex_contract  # type: ignore[assignment]
    _GAUSS_PATCH_APPLIED = True
    if logger is not None:
        logger.info("Gauss complex-mult patch aplicado: 3 productos reales por contraccion.")


# ============================================================================
# EFFICIENCY METRICS: performance / param, / FLOP, / bandwidth
# ============================================================================

class EfficiencyMetrics:
    """
    Mide y calcula los tres ratios pedidos:

      perf_per_param  =  (1 / val_ppl) / params_M
      perf_per_FLOP   =  tokens_per_sec / FLOPs_per_sec_aprox
      perf_per_BW     =  tokens_per_sec / bytes_moved_per_sec_aprox

    FLOPs estimados con la heuristica de Kaplan/Hoffmann:
        FLOPs_forward_per_token ~= 2 * N_no_embed
        FLOPs_total_per_token  ~= 6 * N_no_embed       (forward + backward)
    Bandwidth estimada como params_bytes leidos + activations_bytes movidas por step.
    tokens_per_sec se cronometra empiricamente sobre el dataloader.
    """

    def __init__(self, model: nn.Module, config: TopoGPT3Config,
                 logger: logging.Logger, gauss_enabled: bool):
        self.model = model
        self.config = config
        self.logger = logger
        self.gauss_enabled = gauss_enabled
        self.total_params = sum(p.numel() for p in model.parameters())
        self.embed_params = self._embed_params(model)
        self.non_embed_params = self.total_params - self.embed_params

    @staticmethod
    def _embed_params(model: nn.Module) -> int:
        n = 0
        for name, mod in model.named_modules():
            if isinstance(mod, nn.Embedding):
                n += sum(p.numel() for p in mod.parameters())
        return n

    @torch.no_grad()
    def _forward_no_grad(self, bx: torch.Tensor) -> None:
        """Forward sin grafo autograd. Con CE_CHUNK > 0 se omite la cabeza
        (logits [B, L, V] no caben a contexto largo); mide el cuerpo."""
        if getattr(self.config, "CE_CHUNK", 0) > 0:
            self.model(bx, return_hidden=True)
        else:
            self.model(bx)

    def measure_throughput(self, dataloader, vocab_size: int) -> Tuple[float, float]:
        """Devuelve (tokens_por_segundo, segundos_por_step)."""
        self.model.eval()
        device = self.config.DEVICE
        n_batches = self.config.EFFICIENCY_THROUGHPUT_BATCHES
        # Warmup
        warmup_done = False
        for bx, by in dataloader:
            bx = bx.to(device, non_blocking=True)
            self._forward_no_grad(bx)
            if "cuda" in device:
                torch.cuda.synchronize()
            warmup_done = True
            break
        if not warmup_done:
            return 0.0, 0.0
        total_tokens = 0
        t0 = time.time()
        seen = 0
        for bx, by in dataloader:
            if seen >= n_batches:
                break
            bx = bx.to(device, non_blocking=True)
            self._forward_no_grad(bx)
            total_tokens += int(bx.numel())
            seen += 1
        if "cuda" in device:
            torch.cuda.synchronize()
        dt = max(time.time() - t0, 1e-6)
        self.model.train()
        return total_tokens / dt, dt / max(seen, 1)

    def estimate_flops_per_step(self, batch_size: int, seq_len: int) -> int:
        """Heuristica: 6 * N_no_embed * tokens (forward + backward)."""
        tokens = batch_size * seq_len
        return int(6 * self.non_embed_params * tokens)

    def estimate_bytes_per_step(self, batch_size: int, seq_len: int,
                                 dtype_bytes: int = 2) -> int:
        """Bandwidth aproximada: lectura de pesos + activaciones por step.
        Asume AMP fp16 (2 bytes); pesos fp32 (4 bytes) leidos una vez."""
        weight_bytes = self.total_params * 4
        activation_bytes = batch_size * seq_len * self.config.GRADIENT_CHECKPOINTING_FACTOR * dtype_bytes
        return weight_bytes + activation_bytes

    def compute(self, dataloader, vocab_size: int, val_loss: float,
                val_ppl: float, val_acc: float, batch_size: int,
                seq_len: int) -> Dict[str, Any]:
        tok_per_sec, sec_per_step = self.measure_throughput(dataloader, vocab_size)
        flops_step = self.estimate_flops_per_step(batch_size, seq_len)
        bytes_step = self.estimate_bytes_per_step(batch_size, seq_len)
        flops_per_sec = flops_step / max(sec_per_step, 1e-9)
        bytes_per_sec = bytes_step / max(sec_per_step, 1e-9)

        params_M = self.total_params / 1e6
        perf_quality = (1.0 / max(val_ppl, 1e-6))

        return {
            "params_total": self.total_params,
            "params_non_embed": self.non_embed_params,
            "params_embed": self.embed_params,
            "gauss_complex": self.gauss_enabled,
            "tokens_per_sec": tok_per_sec,
            "sec_per_step": sec_per_step,
            "flops_per_step": flops_step,
            "flops_per_sec": flops_per_sec,
            "bytes_per_step": bytes_step,
            "bytes_per_sec": bytes_per_sec,
            "val_loss": val_loss,
            "val_ppl": val_ppl,
            "val_acc": val_acc,
            # Los tres ratios pedidos:
            "perf_per_param":     perf_quality / max(params_M, 1e-9),
            "perf_per_GFLOP_sec": tok_per_sec / max(flops_per_sec / 1e9, 1e-9),
            "perf_per_GBs":       tok_per_sec / max(bytes_per_sec / 1e9, 1e-9),
        }

    def format_log(self, m: Dict[str, Any]) -> str:
        return (
            f"params={m['params_total']/1e6:.2f}M (non-embed {m['params_non_embed']/1e6:.2f}M) "
            f"gauss={m['gauss_complex']} "
            f"tok/s={m['tokens_per_sec']:.1f} "
            f"GFLOPS={m['flops_per_sec']/1e9:.2f} "
            f"GB/s={m['bytes_per_sec']/1e9:.2f}\n"
            f"  ratios: 1/ppl_per_Mparam={m['perf_per_param']:.4e} | "
            f"tok/s_per_GFLOP={m['perf_per_GFLOP_sec']:.3e} | "
            f"tok/s_per_GB={m['perf_per_GBs']:.3e}"
        )


# ============================================================================
# CURRICULUM DATA LOADER
# ============================================================================

class CodeCurriculumLoader:
    """
    Carga los 4 datasets, normaliza cada ejemplo a una unica cadena de texto,
    tokeniza con BPE y produce splits train / val / holdout disjuntos.

    Politica de normalizacion por dataset:
      - CodeAlpaca:           "### Instruction\n{i}\n### Input\n{x}\n### Response\n{o}"
      - Code-Feedback:        concat de turnos: "<usr> ... </usr>\n<asst> ... </asst>"
      - Magicoder-Evol:       "### Problem\n{p}\n### Solution\n{s}"
      - Tiny-The-Stack:       texto crudo del archivo (truncado a 32k chars/file)

    Cache en disco: tokens_{tier}_{split}.bin (int32 memmap) + manifest .json.
    El HOLDOUT se separa con seed fija antes de tokenizar para garantizar
    que la misma muestra nunca aparezca en train o val entre corridas.
    """

    def __init__(
        self,
        config: TopoGPT3Config,
        tokenizer: BPETokenizer,
        logger: logging.Logger,
    ):
        self.config = config
        self.tokenizer = tokenizer
        self.logger = logger
        self.cache_dir = Path(config.DATA_CACHE)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # Normalizacion por dataset
    # ------------------------------------------------------------------

    @staticmethod
    def _format_codealpaca(ex: Dict[str, Any]) -> Optional[str]:
        instr = (ex.get("instruction") or "").strip()
        inp = (ex.get("input") or "").strip()
        out = (ex.get("output") or "").strip()
        if not instr or not out:
            return None
        if inp:
            return f"### Instruction\n{instr}\n### Input\n{inp}\n### Response\n{out}\n"
        return f"### Instruction\n{instr}\n### Response\n{out}\n"

    @staticmethod
    def _format_code_feedback(ex: Dict[str, Any]) -> Optional[str]:
        # m-a-p/CodeFeedback-Filtered-Instruction usa columnas query/answer
        q = (ex.get("query") or ex.get("question") or ex.get("instruction") or "").strip()
        a = (ex.get("answer") or ex.get("response") or ex.get("output") or "").strip()
        if q and a:
            return f"<|user|>\n{q}\n<|assistant|>\n{a}\n"
        # Fallback: forma multi-turno (chat)
        msgs = ex.get("messages") or ex.get("conversations") or []
        parts: List[str] = []
        for m in msgs:
            role = (m.get("role") or m.get("from") or "user").strip().lower()
            content = (m.get("content") or m.get("value") or "").strip()
            if not content:
                continue
            tag = "user" if role in ("user", "human") else "assistant"
            parts.append(f"<|{tag}|>\n{content}\n")
        joined = "".join(parts).strip()
        return joined or None

    @staticmethod
    def _format_magicoder(ex: Dict[str, Any]) -> Optional[str]:
        prob = (ex.get("instruction") or ex.get("problem") or "").strip()
        sol = (ex.get("response") or ex.get("solution") or ex.get("output") or "").strip()
        if not prob or not sol:
            return None
        return f"### Problem\n{prob}\n### Solution\n{sol}\n"

    @staticmethod
    def _format_tiny_stack(ex: Dict[str, Any]) -> Optional[str]:
        # bigcode/the-stack-smol usa 'content'; nampdn-ai/tiny-codes usa prompt/response
        content = ex.get("content") or ex.get("text") or ex.get("code") or ""
        if isinstance(content, str) and len(content) >= 30:
            return content[:32_000]
        prompt = (ex.get("prompt") or "").strip()
        response = (ex.get("response") or "").strip()
        if prompt and response:
            return f"### Prompt\n{prompt}\n### Response\n{response}\n"[:32_000]
        return None

    @classmethod
    def _get_formatter(cls, tier: str):
        return {
            "codealpaca":     cls._format_codealpaca,
            "code_feedback":  cls._format_code_feedback,
            "magicoder_evol": cls._format_magicoder,
            "tiny_the_stack": cls._format_tiny_stack,
        }[tier]

    # Por dataset: (attr_de_id, kwargs_extra_para_load_dataset)
    _HF_KWARGS: Dict[str, Tuple[str, Dict[str, Any]]] = {
        "codealpaca":     ("HF_CODEALPACA",    {}),
        "code_feedback":  ("HF_CODE_FEEDBACK", {}),
        "magicoder_evol": ("HF_MAGICODER",     {}),
        # Tiny-The-Stack: bigcode/the-stack-smol esta organizado por
        # data/<lenguaje>; tomamos python como muestra por defecto.
        "tiny_the_stack": ("HF_TINY_STACK",    {"data_dir": "data/python"}),
    }

    # ------------------------------------------------------------------
    # Tokenizacion + memmap por tier/split
    # ------------------------------------------------------------------

    def _tier_paths(self, tier: str) -> Dict[str, Path]:
        return {
            split: self.cache_dir / f"tokens_{tier}_{split}.bin"
            for split in ("train", "val", "holdout")
        }

    def _manifest_path(self, tier: str) -> Path:
        return self.cache_dir / f"manifest_{tier}.json"

    def _already_prepared(self, tier: str) -> bool:
        """True solo si los 3 splits existen, son no-vacios y el manifest concuerda."""
        paths = self._tier_paths(tier)
        manifest = self._manifest_path(tier)
        if not manifest.exists():
            return False
        if not all(p.exists() for p in paths.values()):
            return False
        try:
            with open(manifest, "r", encoding="utf-8") as f:
                meta = json.load(f)
            sizes = meta.get("sizes", {})
        except (json.JSONDecodeError, OSError):
            return False
        for split, p in paths.items():
            disk_n = p.stat().st_size // 4
            if disk_n == 0:
                self.logger.warning(
                    f"[{tier}] cache invalido: {p.name} esta vacio; re-preparando."
                )
                return False
            expected = sizes.get(split, 0)
            if expected > 0 and abs(disk_n - expected) > 4:
                self.logger.warning(
                    f"[{tier}] cache inconsistente: {p.name} disk={disk_n} "
                    f"manifest={expected}; re-preparando."
                )
                return False
        return True

    def _load_hf_with_fallback(self, tier: str):
        """Carga el dataset HF; para tiny_the_stack prueba una cadena de fallbacks
        publicos hasta que uno funcione."""
        try:
            from datasets import load_dataset
        except ImportError as exc:
            raise RuntimeError(
                "Requiere `datasets` de HuggingFace: pip install datasets"
            ) from exc

        attr, extra_kwargs = self._HF_KWARGS[tier]
        hf_id = getattr(self.config, attr)
        candidates: List[Tuple[str, Dict[str, Any]]] = [(hf_id, extra_kwargs)]
        if tier == "tiny_the_stack":
            for alt in self.config.HF_TINY_STACK_FALLBACKS:
                candidates.append((alt, {}))

        last_exc: Optional[Exception] = None
        for cand_id, cand_kwargs in candidates:
            self.logger.info(f"[{tier}] intentando {cand_id} {cand_kwargs} ...")
            try:
                return load_dataset(cand_id, split="train", **cand_kwargs)
            except Exception as exc:
                last_exc = exc
                msg = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
                self.logger.warning(
                    f"[{tier}] {cand_id} no accesible: {msg}; probando siguiente."
                )

        raise RuntimeError(
            f"[{tier}] todos los datasets candidates fallaron. Ultimo error: {last_exc}"
        )

    def prepare_tier(self, tier_index: int, force: bool = False) -> Dict[str, int]:
        tier = self.config.TIER_NAMES[tier_index]
        if not force and self._already_prepared(tier):
            with open(self._manifest_path(tier), "r", encoding="utf-8") as f:
                return json.load(f)["sizes"]

        ds = self._load_hf_with_fallback(tier)
        attr, extra_kwargs = self._HF_KWARGS[tier]
        hf_id = getattr(self.config, attr)
        formatter = self._get_formatter(tier)
        rng = np.random.default_rng(self.config.SPLIT_SEED + tier_index)
        n = len(ds)
        idx = np.arange(n)
        rng.shuffle(idx)
        n_hold = max(1, int(n * self.config.HOLDOUT_FRACTION))
        n_val = max(1, int(n * self.config.VAL_FRACTION))
        hold_idx = set(idx[:n_hold].tolist())
        val_idx = set(idx[n_hold:n_hold + n_val].tolist())
        # train_idx implicito = el resto

        eot = self.tokenizer.eot_token()
        max_tokens = self.config.MAX_TOKENS_PER_TIER[tier_index]
        sizes = {"train": 0, "val": 0, "holdout": 0}
        files = {
            split: open(self._tier_paths(tier)[split], "wb")
            for split in ("train", "val", "holdout")
        }

        batch_tokens: Dict[str, List[int]] = {k: [] for k in files}
        CHUNK = 1_000_000

        def flush(split: str) -> None:
            arr = np.array(batch_tokens[split], dtype=np.int32)
            files[split].write(arr.tobytes())
            sizes[split] += arr.size
            batch_tokens[split] = []

        train_cap_hit = False
        for i, ex in enumerate(ds):
            if i in hold_idx:
                split = "holdout"
            elif i in val_idx:
                split = "val"
            else:
                if train_cap_hit:
                    continue
                split = "train"

            text = formatter(ex)
            if not text:
                continue
            try:
                ids = self.tokenizer.encode(text)
            except Exception:
                continue
            batch_tokens[split].extend(ids)
            batch_tokens[split].append(eot)

            if len(batch_tokens[split]) >= CHUNK:
                flush(split)
            if sizes["train"] >= max_tokens > 0:
                train_cap_hit = True

        for split in files:
            if batch_tokens[split]:
                flush(split)
            files[split].close()

        if sizes["train"] == 0:
            for p in self._tier_paths(tier).values():
                try:
                    p.unlink()
                except OSError:
                    pass
            raise RuntimeError(
                f"[{tier}] el formateador no produjo ejemplos validos. "
                f"Revisa el esquema del dataset (columnas esperadas vs reales)."
            )

        manifest = {
            "tier": tier,
            "hf_id": hf_id,
            "hf_kwargs": extra_kwargs,
            "sizes": sizes,
            "split_seed": self.config.SPLIT_SEED + tier_index,
            "saved_at": datetime.utcnow().isoformat(),
        }
        with open(self._manifest_path(tier), "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2)
        self.logger.info(
            f"[{tier}] train={sizes['train']:,} val={sizes['val']:,} "
            f"holdout={sizes['holdout']:,} tokens"
        )
        return sizes

    def open_memmap(self, tier: str, split: str) -> np.memmap:
        path = self._tier_paths(tier)[split]
        if not path.exists():
            raise FileNotFoundError(
                f"Falta {path}. Corre --prepare-data primero."
            )
        n = path.stat().st_size // 4
        return np.memmap(path, dtype=np.int32, mode="r", shape=(n,))


# ============================================================================
# DATASET DE BLOQUES SOBRE TOKEN STREAM
# ============================================================================

class BlockTokenDataset(torch.utils.data.Dataset):
    """
    Dataset autoregresivo sobre un stream de tokens.
    Cada item es (x, y) con shape [seq_len].
    """

    def __init__(self, tokens: np.memmap, seq_len: int):
        self.tokens = tokens
        self.seq_len = seq_len
        self.n_blocks = max(0, (len(tokens) - 1) // seq_len)

    def __len__(self) -> int:
        return self.n_blocks

    def __getitem__(self, idx: int) -> Tuple[torch.Tensor, torch.Tensor]:
        start = idx * self.seq_len
        end = start + self.seq_len + 1
        block = np.array(self.tokens[start:end], dtype=np.int64)
        x = torch.from_numpy(block[:-1])
        y = torch.from_numpy(block[1:])
        return x, y

    def __getstate__(self) -> Dict[str, Any]:
        """Pickle a memmap by path (spawned DataLoader workers reopen it)
        instead of serialising the whole token array."""
        state = dict(self.__dict__)
        tok = state["tokens"]
        if isinstance(tok, np.memmap) and getattr(tok, "filename", None):
            state["tokens"] = ("__memmap__", tok.filename, tok.dtype.str,
                               tok.shape, int(tok.offset))
        return state

    def __setstate__(self, state: Dict[str, Any]) -> None:
        tok = state["tokens"]
        if isinstance(tok, tuple) and tok and tok[0] == "__memmap__":
            _, path, dtype, shape, offset = tok
            state["tokens"] = np.memmap(path, dtype=np.dtype(dtype), mode="r",
                                        shape=tuple(shape), offset=offset)
        self.__dict__.update(state)


class AsymmetricShardDataset(BlockTokenDataset):
    """Disjoint, contiguous, deterministic per-rank shards of a token stream.

    The stream is cut into super-blocks of ``sum(shard_lens)`` tokens. Rank
    ``r`` reads ``shard_lens[r]`` tokens starting at offset
    ``sum(shard_lens[:r])`` inside every super-block (plus one token for the
    shifted target). Every rank therefore has exactly the same number of
    items, ``(len(tokens) - 1) // sum(shard_lens)``, which keeps the number
    of optimizer steps identical across ranks (required by NCCL).

    Example (``shard_lens=(32768, 16384)``): rank 0 (3060) gets tokens
    ``[0, 32768)`` of each 49152-token super-block, rank 1 (2060) gets
    ``[32768, 49152)``.
    """

    def __init__(self, tokens: np.memmap, shard_lens: Tuple[int, ...], rank: int):
        super().__init__(tokens, shard_lens[rank])
        self.super_len = int(sum(shard_lens))
        self.offset = int(sum(shard_lens[:rank]))
        self.n_blocks = max(0, (len(tokens) - 1) // self.super_len)

    def __getitem__(self, idx: int) -> Tuple[torch.Tensor, torch.Tensor]:
        start = idx * self.super_len + self.offset
        block = np.array(self.tokens[start:start + self.seq_len + 1], dtype=np.int64)
        return torch.from_numpy(block[:-1]), torch.from_numpy(block[1:])


# ============================================================================
# CHECKPOINTING
# ============================================================================

class CheckpointStore:
    """Persiste pesos del modelo + estado del trainer (sin AMP scaler para portabilidad)."""

    def __init__(self, root: str, max_keep: int, logger: logging.Logger):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.max_keep = max_keep
        self.logger = logger
        self.last_save_time = time.time()

    def save(self, tag: str, model: nn.Module, optimizer: torch.optim.Optimizer,
             state: Dict[str, Any]) -> None:
        """Guarda checkpoint atomico en <root>/last/ sobreescribiendo el anterior.

        El argumento `tag` se conserva por compatibilidad pero se ignora: solo
        existe un checkpoint llamado `last` y los pesos en safetensors.
        """
        from safetensors.torch import save_model as st_save_model
        del tag
        out = self.root / "last"
        out.mkdir(parents=True, exist_ok=True)
        model_path = out / "model.safetensors"
        optim_path = out / "optim.pt"
        state_path = out / "state.json"
        tmp_model = model_path.with_suffix(".safetensors.tmp")
        tmp_optim = optim_path.with_suffix(".pt.tmp")
        tmp_state = state_path.with_suffix(".json.tmp")

        # save_model deduplica tensores con memoria compartida (weight tying
        # lm_head <-> token_embed); save_file los rechaza.
        st_save_model(model, str(tmp_model))
        torch.save(optimizer.state_dict(), tmp_optim)
        with open(tmp_state, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2, default=str)
        os.replace(tmp_model, model_path)
        os.replace(tmp_optim, optim_path)
        os.replace(tmp_state, state_path)

        self.last_save_time = time.time()
        size_mb = model_path.stat().st_size / 1024 / 1024
        self.logger.info(
            f"[checkpoint] guardado en {model_path} "
            f"({size_mb:.1f} MB, step={state.get('global_step', '?')})"
        )

    def load_latest(self, model: nn.Module, optimizer: torch.optim.Optimizer
                    ) -> Optional[Dict[str, Any]]:
        from safetensors.torch import load_file as st_load
        latest = self.root / "last"
        if not (latest / "model.safetensors").exists():
            legacy = sorted(
                [p for p in self.root.iterdir()
                 if p.is_dir() and p.name.startswith("step_")
                 and (p / "model.safetensors").exists()],
                key=lambda p: p.stat().st_mtime,
            )
            if not legacy:
                return None
            latest = legacy[-1]
            self.logger.info(f"No existe 'last/', cargando legacy: {latest.name}")
        sd = st_load(str(latest / "model.safetensors"))
        model.load_state_dict(sd, strict=False)
        if (latest / "optim.pt").exists():
            optimizer.load_state_dict(torch.load(latest / "optim.pt", map_location="cpu", weights_only=True))
        with open(latest / "state.json", "r", encoding="utf-8") as f:
            state = json.load(f)
        self.logger.info(f"Reanudado desde {latest}")
        return state

    def should_save(self, interval_min: int) -> bool:
        return (time.time() - self.last_save_time) >= interval_min * 60


# ============================================================================
# TRAINER CURRICULAR
# ============================================================================

class TopoGPT3Trainer:
    """
    Orquesta el curriculum sobre los 4 tiers.

    Pipeline por tier:
      1. Abre memmap de tokens (train/val/holdout).
      2. Construye DataLoaders con seq_len(tier).
      3. Entrena TIER_EPOCHS[tier] epocas con AMP + grad accum.
      4. Cada GRASS_TRACK_EVERY steps: snapshot Grassmanniano.
      5. Al final de cada epoca: eval en VAL.
      6. Al final del tier: eval en HOLDOUT (datos nunca vistos).
      7. Checkpoint y avanza al siguiente tier.

    Al final del pipeline: eval en HOLDOUT *combinado* de los 4 tiers.
    """

    def __init__(self, config: TopoGPT3Config, start_tier: Optional[int] = None,
                 rank: int = 0, world_size: int = 1):
        self.config = config
        self.rank = int(rank)
        self.world_size = int(world_size)
        self.is_ddp = bool(config.DDP)
        self.ddp_loss: Optional[nn.Module] = None
        # Progreso dentro del tier para reanudar DDP sin repetir batches.
        self.resume_progress: Optional[Dict[str, Any]] = None
        self._progress: Optional[Dict[str, Any]] = None
        self.logger = setup_logger("TopoGPT3", "INFO")
        if self.rank != 0:
            self.logger.setLevel(logging.WARNING)
        self.start_tier_explicit = start_tier is not None
        self.start_tier = 0 if start_tier is None else int(start_tier)
        if not (0 <= self.start_tier < len(config.TIER_NAMES)):
            raise ValueError(
                f"start_tier fuera de rango: {self.start_tier} "
                f"(valido 0..{len(config.TIER_NAMES) - 1})"
            )
        set_seed(config.RANDOM_SEED, config.DEVICE)

        # Activa el truco de Gauss ANTES de instanciar el modelo para que
        # todas las QuaternionSpectralLayer ya usen 3 productos reales.
        if config.USE_GAUSS_COMPLEX_MULT:
            apply_gauss_patch(self.logger)

        # max_seq fijo sobre TODOS los tiers: la forma del embedding posicional
        # queda estable y los safetensors guardados se cargan sin mismatch
        # aunque se cambie start_tier entre runs.
        max_seq = max(config.TIER_SEQ_LEN)
        max_window = max(config.PROGRESSIVE_WINDOW)
        self.base_cfg = config.build_topogpt2_config(max_seq, attn_window=max_window)
        self.tokenizer = BPETokenizer()
        self.model = TopoGPT2(self.base_cfg).to(config.DEVICE)
        self.optimizer = torch.optim.AdamW(
            self.model.parameters(),
            lr=config.LEARNING_RATE,
            weight_decay=config.WEIGHT_DECAY,
            betas=(0.9, 0.95),
        )

        dev = config.DEVICE
        self.amp_dtype = torch.float16 if "cuda" in dev else torch.bfloat16
        self.scaler = torch.amp.GradScaler(
            dev.split(":")[0],
            enabled=config.USE_AMP and "cuda" in dev,
        )

        self.loader = CodeCurriculumLoader(config, self.tokenizer, self.logger)
        self.tracker = GrassmannianTracker(config, self.logger)
        self.ckpt = CheckpointStore(config.CHECKPOINT_DIR, config.MAX_CHECKPOINTS, self.logger)
        self.efficiency = EfficiencyMetrics(
            self.model, config, self.logger,
            gauss_enabled=config.USE_GAUSS_COMPLEX_MULT,
        )

        self.global_step = 0
        self.completed_tiers: List[str] = []
        self.tier_metrics: Dict[str, Dict[str, float]] = {}

    # ------------------------------------------------------------------
    # DDP asimetrico (Fase 4)
    # ------------------------------------------------------------------

    def _device_index(self) -> int:
        dev = self.config.DEVICE
        return int(dev.split(":")[1]) if ":" in dev else torch.cuda.current_device()

    def _barrier(self) -> None:
        if self.is_ddp and dist.is_available() and dist.is_initialized():
            dist.barrier()

    def _tokens_per_optim_step(self) -> int:
        """Tokens globales por step de optimizador: GRAD_ACCUM * B * sum(SEQ_LENS)."""
        return (self.config.GRAD_ACCUM_STEPS * self.config.BATCH_SIZE
                * int(sum(self.config.SEQ_LENS)))

    def enable_ddp(self) -> None:
        """Wrap loss+model in DDP. Call *after* loading the checkpoint on rank 0.

        The DDP constructor broadcasts parameters from rank 0, so every rank
        starts from the same weights without a manual broadcast.
        """
        if not self.is_ddp:
            return
        if len(self.config.SEQ_LENS) != self.world_size:
            raise ValueError(
                f"--seq-lens tiene {len(self.config.SEQ_LENS)} valores para "
                f"world_size={self.world_size}")
        device_ids = ([self._device_index()]
                      if "cuda" in self.config.DEVICE else None)
        self.ddp_loss = nn.parallel.DistributedDataParallel(
            LMLossModule(self.model, self.config.CE_CHUNK),
            device_ids=device_ids,
            find_unused_parameters=True,
            gradient_as_bucket_view=True,
            broadcast_buffers=False,
        )
        # T4.2: DDP promedia gradientes sobre ranks. Con
        # L_r = (world / T_step) * sum_loss_r, el promedio da exactamente
        # la CE media por token global. T_step = GRAD_ACCUM*B*sum(SEQ_LENS).
        self.ddp_scale = self.world_size / float(self._tokens_per_optim_step())
        self.logger.info(
            f"[ddp] rank={self.rank}/{self.world_size} "
            f"device={self.config.DEVICE} seq_lens={self.config.SEQ_LENS} "
            f"tokens/step={self._tokens_per_optim_step()}")

    # ------------------------------------------------------------------
    # Preparacion de datos
    # ------------------------------------------------------------------

    def prepare_all(self, force: bool = False) -> None:
        """Prepara cada tier; un fallo en uno no detiene los demas."""
        for i, tier in enumerate(self.config.TIER_NAMES):
            self.logger.info(
                f"=== preparando tier {i+1}/{len(self.config.TIER_NAMES)}: {tier} ==="
            )
            try:
                self.loader.prepare_tier(i, force=force)
            except RuntimeError as exc:
                self.logger.error(f"[{tier}] preparacion fallida: {exc}")
                self.logger.error(f"[{tier}] se omite; otros tiers continuan.")

    # ------------------------------------------------------------------
    # Loaders por tier
    # ------------------------------------------------------------------

    def _build_loaders(self, tier_index: int, seq_len: Optional[int] = None
                       ) -> Tuple[
        torch.utils.data.DataLoader,
        torch.utils.data.DataLoader,
        torch.utils.data.DataLoader,
    ]:
        tier = self.config.TIER_NAMES[tier_index]
        seq_len = self.config.TIER_SEQ_LEN[tier_index] if seq_len is None else seq_len

        train_tok = self.loader.open_memmap(tier, "train")
        val_tok = self.loader.open_memmap(tier, "val")
        hold_tok = self.loader.open_memmap(tier, "holdout")

        # T4.1: en DDP cada rank lee su shard contiguo del mismo super-bloque.
        if self.is_ddp:
            train_ds = AsymmetricShardDataset(
                train_tok, self.config.SEQ_LENS, self.rank)
        else:
            train_ds = BlockTokenDataset(train_tok, seq_len)
        val_ds = BlockTokenDataset(val_tok, seq_len)
        hold_ds = BlockTokenDataset(hold_tok, seq_len)

        bs = self.config.BATCH_SIZE
        workers = max(0, int(self.config.DATALOADER_WORKERS))
        # persistent_workers requiere al menos un worker.
        common = dict(num_workers=workers, pin_memory="cuda" in self.config.DEVICE,
                      persistent_workers=workers > 0)
        train_dl = torch.utils.data.DataLoader(
            train_ds, batch_size=bs, shuffle=True, drop_last=True,
            prefetch_factor=2 if workers > 0 else None, **common
        )
        val_dl = torch.utils.data.DataLoader(
            val_ds, batch_size=bs, shuffle=False, drop_last=True,
            prefetch_factor=2 if workers > 0 else None, **common
        )
        hold_dl = torch.utils.data.DataLoader(
            hold_ds, batch_size=bs, shuffle=False, drop_last=True,
            prefetch_factor=2 if workers > 0 else None, **common
        )
        return train_dl, val_dl, hold_dl

    # ------------------------------------------------------------------
    # LR schedule (cosine con warmup)
    # ------------------------------------------------------------------

    def _cosine_lr(self, step: int, total_steps: int) -> float:
        warmup = max(1, int(total_steps * self.config.WARMUP_RATIO))
        if step < warmup:
            return self.config.LEARNING_RATE * step / warmup
        t = (step - warmup) / max(total_steps - warmup, 1)
        return self.config.LEARNING_RATE * 0.5 * (1.0 + math.cos(math.pi * t))

    def _set_lr(self, lr: float) -> None:
        for pg in self.optimizer.param_groups:
            pg["lr"] = lr

    # ------------------------------------------------------------------
    # Train loop por tier
    # ------------------------------------------------------------------

    def _share_metrics(self, values: List[float]) -> List[float]:
        """Broadcast scalars from rank 0 (eval solo corre en rank 0, T4.4)."""
        if not self.is_ddp or not dist.is_available() or not dist.is_initialized():
            return values
        box = [values]
        dist.broadcast_object_list(box, src=0)
        return list(box[0])

    def _train_one_tier(self, tier_index: int, seq_len: Optional[int] = None,
                        epochs: Optional[int] = None,
                        tag: Optional[str] = None) -> Optional[Dict[str, float]]:
        tier = tag or self.config.TIER_NAMES[tier_index]
        epochs = self.config.TIER_EPOCHS[tier_index] if epochs is None else epochs
        seq_len = (self.config.TIER_SEQ_LEN[tier_index]
                   if seq_len is None else seq_len)
        try:
            train_dl, val_dl, hold_dl = self._build_loaders(tier_index, seq_len)
        except (FileNotFoundError, ValueError) as exc:
            self.logger.warning(
                f"[{tier}] saltado: no hay datos preparados ({exc})."
            )
            return None
        if len(train_dl.dataset) == 0:
            self.logger.warning(f"[{tier}] saltado: train_blocks=0.")
            return None

        steps_per_epoch = len(train_dl) // self.config.GRAD_ACCUM_STEPS
        if self.config.MAX_TRAIN_BATCHES_PER_EPOCH > 0:
            steps_per_epoch = min(
                steps_per_epoch,
                self.config.MAX_TRAIN_BATCHES_PER_EPOCH // self.config.GRAD_ACCUM_STEPS,
            )
        total_steps = steps_per_epoch * epochs
        self.logger.info(
            f"### TIER {tier_index+1}/{len(self.config.TIER_NAMES)}: {tier} "
            f"| epochs={epochs} seq_len={seq_len} "
            f"| train_blocks={len(train_dl.dataset)} val={len(val_dl.dataset)} "
            f"hold={len(hold_dl.dataset)} optim_steps={total_steps}"
        )

        step_in_tier = 0
        last_val_loss = float("inf")
        last_val_acc = 0.0
        hold_loss, hold_ppl, hold_acc = float("inf"), float("inf"), 0.0
        eff: Dict[str, Any] = {}

        for epoch in range(1, epochs + 1):
            prog = self.resume_progress
            if (prog and prog.get("tier_index") == tier_index
                    and epoch < int(prog.get("epoch", 0))):
                self.logger.info(f"[{tier}] reanudando: epoca {epoch} ya completada.")
                continue
            self.model.train()
            self.optimizer.zero_grad(set_to_none=True)
            running_loss = 0.0
            running_correct = 0
            running_total = 0
            seen = 0
            batches_since_step = 0

            # Shuffle determinista por epoca: permite reanudar saltando batches.
            if isinstance(train_dl.sampler, torch.utils.data.RandomSampler):
                train_dl.sampler.generator = torch.Generator().manual_seed(
                    self.config.RANDOM_SEED + 1000 * tier_index + epoch)

            # T4.1 resume: saltar los batches ya consumidos de esta epoca.
            skip = 0
            if prog and prog.get("tier_index") == tier_index and prog.get("epoch") == epoch:
                skip = int(prog.get("batch", 0))
                batches_since_step = int(prog.get("accum", 0))
                step_in_tier = skip // max(self.config.GRAD_ACCUM_STEPS, 1)
                self.resume_progress = None
                self.logger.info(
                    f"[{tier}] reanudando epoca {epoch} desde batch {skip} "
                    f"(accum={batches_since_step})")
            batches = itertools.islice(iter(train_dl), skip, None)

            for batch_idx, (bx, by) in enumerate(batches, start=skip):
                if (self.config.MAX_TRAIN_BATCHES_PER_EPOCH > 0
                        and batch_idx >= self.config.MAX_TRAIN_BATCHES_PER_EPOCH):
                    break
                bx = bx.to(self.config.DEVICE, non_blocking=True)
                by = by.to(self.config.DEVICE, non_blocking=True)

                lr = self._cosine_lr(step_in_tier, total_steps)
                self._set_lr(lr)

                last_micro = batches_since_step + 1 >= self.config.GRAD_ACCUM_STEPS
                sync_ctx = (self.ddp_loss.no_sync()
                            if self.is_ddp and not last_micro else nullcontext())
                with torch.amp.autocast(
                    device_type=self.config.DEVICE.split(":")[0],
                    dtype=self.amp_dtype,
                    enabled=self.config.USE_AMP,
                ), sync_ctx:
                    if self.is_ddp:
                        lm_sum, aux, n_correct, n_tok = self.ddp_loss(bx, by)
                        # T4.2: ver enable_ddp() para la formula completa.
                        loss = self.ddp_scale * (
                            lm_sum + self.base_cfg.AE_RECON_WEIGHT * aux * n_tok
                        ) / self.config.GRAD_ACCUM_STEPS
                        lm_log = float(lm_sum.detach().item()) / max(n_tok, 1)
                    else:
                        lm_loss, recon_loss, n_correct, n_tok = self._lm_loss(bx, by)
                        loss = (lm_loss + self.base_cfg.AE_RECON_WEIGHT * recon_loss
                                ) / self.config.GRAD_ACCUM_STEPS
                        lm_log = float(lm_loss.item())

                    self.scaler.scale(loss).backward()
                running_loss += lm_log
                running_correct += int(n_correct)
                running_total += n_tok
                seen += 1
                batches_since_step += 1
                self._progress = {
                    "tier_index": tier_index, "epoch": epoch,
                    "batch": batch_idx + 1, "accum": batches_since_step,
                }

                if batches_since_step >= self.config.GRAD_ACCUM_STEPS:
                    self.scaler.unscale_(self.optimizer)
                    torch.nn.utils.clip_grad_norm_(
                        self.model.parameters(), self.config.GRADIENT_CLIP_NORM
                    )
                    self.scaler.step(self.optimizer)
                    self.scaler.update()
                    self.optimizer.zero_grad(set_to_none=True)
                    self.global_step += 1
                    step_in_tier += 1
                    batches_since_step = 0

                    if self.rank == 0 and self.global_step % self.config.GRASS_TRACK_EVERY == 0:
                        snap = self.tracker.snapshot(
                            self.model,
                            self.global_step,
                            dataloader=val_dl,
                            vocab_size=self.base_cfg.VOCAB_SIZE,
                        )
                        self.logger.info(
                            f"[grass step={self.global_step}] "
                            + self.tracker.format_log(snap)
                        )

                    if self.global_step % self.config.LOG_INTERVAL_STEPS == 0:
                        train_acc = running_correct / max(running_total, 1)
                        self.logger.info(
                            f"[tier={tier} ep={epoch} step={self.global_step}] "
                            f"lm={running_loss/max(seen,1):.4f} "
                            f"acc={train_acc*100:.2f}% "
                            f"lr={lr:.2e}"
                        )

                if self.rank == 0 and self.ckpt.should_save(self.config.CHECKPOINT_EVERY_MIN):
                    self.ckpt.save(
                        f"step_{self.global_step:07d}",
                        self.model, self.optimizer,
                        self._state_dict(),
                    )

            avg_train = running_loss / max(seen, 1)
            train_acc = running_correct / max(running_total, 1)
            if self.rank == 0:
                val_loss, val_ppl, val_acc = self._evaluate(val_dl)
            else:
                val_loss, val_ppl, val_acc = float("inf"), float("inf"), 0.0
            val_loss, val_ppl, val_acc = self._share_metrics(
                [val_loss, val_ppl, val_acc])
            self._barrier()
            last_val_loss = val_loss
            last_val_acc = val_acc
            self.logger.info(
                f"[tier={tier} epoch {epoch}/{epochs}] "
                f"train_lm={avg_train:.4f} train_acc={train_acc*100:.2f}% | "
                f"val_lm={val_loss:.4f} val_acc={val_acc*100:.2f}% val_ppl={val_ppl:.2f}"
            )

        # Holdout: datos del tier que nunca se vieron durante entrenamiento ni en val
        if self.rank == 0:
            hold_loss, hold_ppl, hold_acc = self._evaluate(hold_dl)
        hold_loss, hold_ppl, hold_acc = self._share_metrics(
            [hold_loss, hold_ppl, hold_acc])
        self._barrier()
        self.logger.info(
            f"[tier={tier} HOLDOUT-no-visto] "
            f"hold_lm={hold_loss:.4f} hold_acc={hold_acc*100:.2f}% hold_ppl={hold_ppl:.2f}"
        )

        # Mediciones de eficiencia (perf/param, perf/FLOP, perf/BW)
        if self.rank == 0:
            eff = self.efficiency.compute(
                dataloader=val_dl, vocab_size=self.base_cfg.VOCAB_SIZE,
                val_loss=last_val_loss, val_ppl=math.exp(min(last_val_loss, 20.0)),
                val_acc=last_val_acc,
                batch_size=self.config.BATCH_SIZE, seq_len=seq_len,
            )
            self.logger.info(f"[tier={tier} EFFICIENCY] " + self.efficiency.format_log(eff))
        self._barrier()

        if self.rank == 0:
            self._progress = None
            self.ckpt.save(
                f"step_{self.global_step:07d}_end_{tier}",
                self.model, self.optimizer,
                self._state_dict(),
            )
        self._barrier()
        return {
            "tier": tier,
            "val_loss": last_val_loss,
            "val_acc": last_val_acc,
            "holdout_loss": hold_loss,
            "holdout_acc": hold_acc,
            "holdout_ppl": hold_ppl,
            "efficiency": eff,
        }

    # ------------------------------------------------------------------
    # Eval
    # ------------------------------------------------------------------

    def _lm_loss(self, bx: torch.Tensor, by: torch.Tensor
                 ) -> Tuple[torch.Tensor, torch.Tensor, torch.Tensor, int]:
        """Mean token CE, model aux loss, argmax hits and token count.

        With CE_CHUNK > 0 the head and CE run over sequence slices
        (topogpt3.losses.chunked_head_ce) so [B, L, V] logits never exist;
        otherwise the legacy full-logits path is used. Both give the same
        mean CE (tests/test_chunked_ce.py).
        """
        chunk = self.config.CE_CHUNK
        if chunk > 0:
            hidden, aux, _ = self.model(bx, return_hidden=True)
            loss_sum, n_correct, n_tok = chunked_head_ce(
                hidden, by, self.model.lm_head, chunk=chunk)
            return loss_sum / max(n_tok, 1), aux, n_correct, n_tok
        logits, aux, _ = self.model(bx)
        lm_loss = F.cross_entropy(
            logits.view(-1, self.base_cfg.VOCAB_SIZE), by.view(-1))
        with torch.no_grad():
            n_correct = (logits.argmax(dim=-1) == by).sum()
        return lm_loss, aux, n_correct, int(by.numel())

    @torch.no_grad()
    def _evaluate(self, dl: torch.utils.data.DataLoader) -> Tuple[float, float, float]:
        """Devuelve (avg_loss, perplexity, token_accuracy)."""
        self.model.eval()
        total_loss = 0.0
        n_batches = 0
        n_correct = 0
        n_tokens = 0
        for i, (bx, by) in enumerate(dl):
            if i >= self.config.MAX_EVAL_BATCHES:
                break
            bx = bx.to(self.config.DEVICE, non_blocking=True)
            by = by.to(self.config.DEVICE, non_blocking=True)
            with torch.amp.autocast(
                device_type=self.config.DEVICE.split(":")[0],
                dtype=self.amp_dtype,
                enabled=self.config.USE_AMP,
            ):
                loss, _, hits, n_tok = self._lm_loss(bx, by)
            total_loss += float(loss.item())
            n_correct += int(hits)
            n_tokens += n_tok
            n_batches += 1
        self.model.train()
        if n_batches == 0:
            return float("inf"), float("inf"), 0.0
        avg = total_loss / n_batches
        acc = n_correct / max(n_tokens, 1)
        return avg, math.exp(min(avg, 20.0)), acc

    # ------------------------------------------------------------------
    # Estado / checkpoint
    # ------------------------------------------------------------------

    def _state_dict(self) -> Dict[str, Any]:
        return {
            "global_step": self.global_step,
            "completed_tiers": self.completed_tiers,
            "tier_metrics": self.tier_metrics,
            "tier_progress": self._progress,
            "world_size": self.world_size,
            "config": asdict(self.config),
            "saved_at": datetime.utcnow().isoformat(),
        }

    # ------------------------------------------------------------------
    # Loops publicos
    # ------------------------------------------------------------------

    def run(self) -> None:
        if self.start_tier_explicit:
            # El usuario fija el tier inicial: se honra tal cual y se recortan
            # los completed_tiers a [0, start_tier) para que el rerun no quede
            # marcado como "ya hecho" en el state.json del checkpoint.
            effective_start = self.start_tier
            allowed = set(self.config.TIER_NAMES[:effective_start])
            dropped = [t for t in self.completed_tiers if t not in allowed]
            if dropped:
                self.logger.info(
                    f"--start-tier={effective_start} explicito: "
                    f"se reentrenan tiers previamente completados: {dropped}"
                )
            self.completed_tiers = [t for t in self.completed_tiers if t in allowed]
        else:
            # Comportamiento por defecto: si hubo auto-resume, avanza
            # start_tier mas alla de los tiers ya completados.
            effective_start = self.start_tier
            for i, name in enumerate(self.config.TIER_NAMES):
                if name in self.completed_tiers and i == effective_start:
                    effective_start = i + 1

        self.logger.info("=" * 70)
        self.logger.info("TopoGPT3 - curriculum sobre Grassmanniana")
        p = self.model.count_params()
        self.logger.info(f"Parametros: {p['total']:,}")
        self.logger.info(f"Device: {self.config.DEVICE} | AMP: {self.config.USE_AMP}")
        if self.completed_tiers:
            self.logger.info(f"Tiers ya completados: {self.completed_tiers}")
        self.logger.info(
            f"Tiers a entrenar: {list(self.config.TIER_NAMES[effective_start:])}"
        )
        self.logger.info("=" * 70)

        # Snapshot inicial geometrico (referencia U_ref)
        if self.rank == 0:
            snap0 = self.tracker.snapshot(self.model, step=0)
            self.logger.info("[grass init] " + self.tracker.format_log(snap0))

        for tier_index in range(effective_start, len(self.config.TIER_NAMES)):
            res = self._train_one_tier(tier_index)
            tier = self.config.TIER_NAMES[tier_index]
            if res is None:
                self.logger.warning(f"[{tier}] tier saltado por falta de datos.")
                continue
            if tier not in self.completed_tiers:
                self.completed_tiers.append(tier)
            self.tier_metrics[tier] = res

        # Fase 5: contexto largo util (curriculum + YaRN + validacion de fase).
        if self.config.LONGCTX_ENABLED:
            self._run_longctx()

        # Generalizacion combinada: concatenamos todos los holdouts
        if self.rank == 0:
            self._eval_combined_holdout()
            self.tracker.save(str(Path(self.config.CHECKPOINT_DIR) / "grass_history.jsonl"))
            with open(Path(self.config.CHECKPOINT_DIR) / self.config.LOG_FILE, "w") as f:
                json.dump({
                    "tier_metrics": self.tier_metrics,
                    "global_step": self.global_step,
                }, f, indent=2)
        self._barrier()

    def _eval_combined_holdout(self) -> None:
        self.logger.info("=" * 70)
        self.logger.info("EVALUACION FINAL: holdout combinado (datos NUNCA vistos)")
        results: Dict[str, Tuple[float, float, float]] = {}
        for i, tier in enumerate(self.config.TIER_NAMES):
            try:
                hold = self.loader.open_memmap(tier, "holdout")
            except (FileNotFoundError, ValueError):
                continue
            seq_len = self.config.TIER_SEQ_LEN[i]
            ds = BlockTokenDataset(hold, seq_len)
            if len(ds) == 0:
                continue
            dl = torch.utils.data.DataLoader(
                ds, batch_size=self.config.BATCH_SIZE,
                shuffle=False, drop_last=True, num_workers=0,
            )
            loss, ppl, acc = self._evaluate(dl)
            results[tier] = (loss, ppl, acc)
            self.logger.info(
                f"  {tier:<20s} loss={loss:.4f}  acc={acc*100:.2f}%  ppl={ppl:.2f}"
            )
        self.tier_metrics["__combined_holdout__"] = {
            t: {"loss": l, "ppl": p, "acc": a} for t, (l, p, a) in results.items()
        }
        self.logger.info("=" * 70)

    # ------------------------------------------------------------------
    # Fase 5: contexto largo util (T5.1-T5.3)
    # ------------------------------------------------------------------

    def _apply_longctx_geometry(self, seq_len: int, window: int) -> float:
        """Escala MAX_SEQ_LEN/ATTN_WINDOW/MEMORY_SEGMENT_LEN y aplica YaRN.

        La ventana vive en cada MultiHeadAttention (se fija al construir), asi
        que se actualiza capa a capa. ``set_yarn`` es idempotente: recalcula
        desde la formula base de RoPE, sin componer factores entre fases.
        """
        orig_max = max(self.config.TIER_SEQ_LEN)
        factor = (self.config.LONGCTX_YARN_FACTOR
                  if self.config.LONGCTX_YARN_FACTOR > 0
                  else max(1.0, window / max(orig_max, 1)))
        cfg = self.model.config
        cfg.MAX_SEQ_LEN = int(seq_len)
        cfg.ATTN_WINDOW = int(window)
        cfg.MEMORY_SEGMENT_LEN = int(window)
        for layer in self.model.layers:
            layer.attn.window_size = int(window)
            layer.attn.rope.set_yarn(factor, orig_max)
        return factor

    def _context_diagnostic(self, val_dl, seq_len: int, window: int,
                            yarn_factor: float) -> Dict[str, Any]:
        """delta de fase + Fisher gap a un contexto dado (T5.3).

        Reutiliza ``phase_discretization`` de eval/diag_static.py para que la
        metrica sea exactamente la del diagnostico estandar del repo.
        """
        eval_dir = str(Path(__file__).resolve().parent.parent / "eval")
        if eval_dir not in sys.path:
            sys.path.insert(0, eval_dir)
        from diag_static import phase_discretization  # noqa: PLC0415

        K = GrassmannianTracker._stack_spectral_kernels(self.model)
        d = phase_discretization(K, n_samples=512)
        batches = list(itertools.islice(
            val_dl, max(1, self.config.LONGCTX_DIAG_BATCHES)))
        gap, kappa, r_eff, eigs = float("nan"), float("nan"), 0, torch.zeros(1)
        if batches:
            gap, eigs, r_eff = self.tracker.estimate_fisher_gap(
                self.model, batches, vocab_size=self.base_cfg.VOCAB_SIZE,
                r_target=self.base_cfg.D_MODEL // 4)
            if eigs.numel() > 1:
                kappa = float(eigs[0].item() / max(eigs[-1].item(), 1e-12))
        return {
            "ctx": seq_len, "window": window, "yarn": round(yarn_factor, 3),
            "delta_max": d["delta_max"], "delta_mean": d["delta_mean"],
            "fisher_gap": gap, "kappa_F": kappa, "r_eff": r_eff,
            "val_loss": float("nan"),
        }

    def _append_longctx_report(self, row: Dict[str, Any]) -> None:
        path = Path(self.config.LONGCTX_REPORT)
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_text(
                "# Long-context report (T5.3)\n\n"
                "Gate: `delta_max < LONGCTX_DELTA_MIN` a ctx objetivo = fase en rojo.\n\n"
                "| ctx | window | YaRN | delta_max | delta_mean | Fisher gap | "
                "kappa_F | r_eff | val_loss |\n"
                "|---|---|---|---|---|---|---|---|---|\n",
                encoding="utf-8")
        with open(path, "a", encoding="utf-8") as f:
            f.write(
                f"| {row['ctx']} | {row['window']} | {row['yarn']} | "
                f"{row['delta_max']:.4f} | {row['delta_mean']:.4f} | "
                f"{row['fisher_gap']:.3e} | {row['kappa_F']:.3e} | "
                f"{row['r_eff']} | {row['val_loss']:.4f} |\n")

    def _run_longctx(self) -> None:
        if self.config.CE_CHUNK <= 0:
            self.logger.warning(
                "[longctx] CE_CHUNK=0: el head completo [B,L,V] puede OOM; "
                "usa --ce-chunk N.")
        phases = list(zip(self.config.LONGCTX_SEQ_LENS,
                          self.config.LONGCTX_EPOCHS,
                          self.config.LONGCTX_WINDOWS))
        tier_index = self.config.LONGCTX_TIER
        self.logger.info("=" * 70)
        self.logger.info(
            f"[longctx] {len(phases)} fases sobre tier "
            f"{self.config.TIER_NAMES[tier_index]}: {phases}")
        for i, (seq_len, epochs, window) in enumerate(phases):
            name = f"longctx:{seq_len}"
            if name in self.completed_tiers:
                self.logger.info(f"[longctx] {name} ya completada; se omite.")
                continue
            factor = self._apply_longctx_geometry(seq_len, window)
            self.logger.info(
                f"[longctx] fase {i+1}/{len(phases)} ctx={seq_len} "
                f"window={window} yarn={factor:.3f} epochs={epochs}")
            pre: Optional[Dict[str, Any]] = None
            if self.rank == 0 and self.config.LONGCTX_DIAG:
                try:
                    _, val_dl, _ = self._build_loaders(tier_index, seq_len)
                    pre = self._context_diagnostic(val_dl, seq_len, window, factor)
                    self._append_longctx_report(pre)
                    self.logger.info(f"[longctx diag pre] {pre}")
                except Exception as exc:  # noqa: BLE001 - diag no debe tumbar el run
                    self.logger.warning(f"[longctx] diagnostico pre fallido: {exc}")
            self._barrier()

            res = self._train_one_tier(
                tier_index, seq_len=seq_len, epochs=epochs, tag=name)
            if res is None:
                self.logger.error(f"[longctx] {name}: sin datos; se detiene.")
                break

            post: Optional[Dict[str, Any]] = None
            if self.rank == 0 and self.config.LONGCTX_DIAG:
                try:
                    _, val_dl, _ = self._build_loaders(tier_index, seq_len)
                    post = self._context_diagnostic(val_dl, seq_len, window, factor)
                    post["val_loss"] = float(res["val_loss"])
                    self._append_longctx_report(post)
                    self.logger.info(f"[longctx diag post] {post}")
                except Exception as exc:  # noqa: BLE001
                    self.logger.warning(f"[longctx] diagnostico post fallido: {exc}")
            self._barrier()

            gate = post if post is not None else pre
            if gate is not None and gate["delta_max"] < self.config.LONGCTX_DELTA_MIN:
                self.logger.error(
                    f"[longctx] GATE 5 ROJO: delta_max={gate['delta_max']:.4f} < "
                    f"{self.config.LONGCTX_DELTA_MIN} a ctx={seq_len}; se detiene.")
                break
            if self.rank == 0:
                self.completed_tiers.append(name)
                self.tier_metrics[name] = {
                    "seq_len": seq_len, "window": window, "yarn": factor,
                    "val_loss": res["val_loss"], "holdout_ppl": res["holdout_ppl"],
                }
            self._barrier()


# ============================================================================
# CLI
# ============================================================================

def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="TopoGPT3 Grassmannian + curriculum")
    p.add_argument("--prepare-data", action="store_true",
                   help="Descarga y tokeniza los 4 datasets en cache local.")
    p.add_argument("--train", action="store_true",
                   help="Entrena el pipeline curricular completo.")
    p.add_argument("--eval-holdout", action="store_true",
                   help="Evalua solo en los holdouts (datos nunca vistos).")
    p.add_argument("--start-tier", type=int, default=None,
                   help="Tier inicial explicito (0..3). Si se omite, arranca "
                        "en 0 o avanza automaticamente saltando tiers ya "
                        "completados en el checkpoint. Si se pasa, se honra "
                        "tal cual y los tiers >= start_tier se re-entrenan.")
    p.add_argument("--scale", type=str, default="small",
                   choices=["micro", "small", "medium", "gpt2"],
                   help="Escala del modelo TopoGPT2 base.")
    p.add_argument("--resume", action="store_true",
                   help="(legacy) Equivalente al comportamiento por defecto: "
                        "reanuda si existe checkpoint. Mantenido por compat.")
    p.add_argument("--from-scratch", action="store_true",
                   help="Ignora el checkpoint existente y arranca desde cero. "
                        "Por defecto se hace auto-resume si existe 'last/'.")
    p.add_argument("--force-prepare", action="store_true",
                   help="Fuerza re-tokenizacion ignorando cache.")
    p.add_argument("--ce-chunk", type=int, default=0,
                   help="Head+CE por trozos de N posiciones (0 = legacy, logits completos).")
    p.add_argument("--device", type=str, default=None,
                   help="Override de device (cuda|cpu|cuda:0|...)")
    p.add_argument("--long-ctx", action="store_true",
                   help="Corre las fases de contexto largo (Fase 5) tras el curriculum.")
    p.add_argument("--longctx-seq-lens", type=str, default=None,
                   help="Override de LONGCTX_SEQ_LENS, p.ej. 8192,16384,32768.")
    p.add_argument("--ddp", action="store_true",
                   help="Entrenamiento DDP asimetrico 2:1 (requiere torchrun).")
    p.add_argument("--seq-lens", type=str, default=None,
                   help="Tokens por rank en DDP, p.ej. 32768,16384 (rank 0 = GPU grande).")
    p.add_argument("--grad-accum", type=int, default=None,
                   help="Override de GRAD_ACCUM_STEPS.")
    p.add_argument("--batch-size", type=int, default=None,
                   help="Override de BATCH_SIZE (micro-batch por rank).")
    return p.parse_args()


def _init_ddp(cfg: TopoGPT3Config, args: argparse.Namespace) -> Tuple[int, int]:
    """Init process group and pin this rank to its GPU (PCI order, T0.2/T4.5)."""
    local_rank = int(os.environ.get("LOCAL_RANK", 0))
    world_size = int(os.environ.get("WORLD_SIZE", 1))
    if args.seq_lens:
        cfg.SEQ_LENS = tuple(int(x) for x in args.seq_lens.split(","))
    if len(cfg.SEQ_LENS) != world_size:
        raise SystemExit(
            f"--seq-lens necesita {world_size} valores (world_size), "
            f"recibido {cfg.SEQ_LENS}")
    backend = "nccl" if torch.cuda.is_available() else "gloo"
    dist.init_process_group(backend=backend,
                            timeout=timedelta(minutes=cfg.DDP_TIMEOUT_MIN))
    if torch.cuda.is_available():
        idx = rank_device_index(local_rank, world_size)
        torch.cuda.set_device(idx)
        cfg.DEVICE = f"cuda:{idx}"
    else:
        cfg.DEVICE = "cpu"
    return local_rank, world_size


def main() -> None:
    args = parse_args()
    cfg = TopoGPT3Config(SCALE=args.scale)
    if args.device:
        cfg.DEVICE = args.device
    cfg.CE_CHUNK = max(0, int(args.ce_chunk))
    cfg.LONGCTX_ENABLED = bool(args.long_ctx)
    if args.longctx_seq_lens:
        cfg.LONGCTX_SEQ_LENS = tuple(
            int(x) for x in args.longctx_seq_lens.split(","))
        cfg.LONGCTX_EPOCHS = tuple(1 for _ in cfg.LONGCTX_SEQ_LENS)
        cfg.LONGCTX_WINDOWS = tuple(
            min(4096, max(512, s // 8)) for s in cfg.LONGCTX_SEQ_LENS)
    if args.grad_accum:
        cfg.GRAD_ACCUM_STEPS = int(args.grad_accum)
    if args.batch_size:
        cfg.BATCH_SIZE = int(args.batch_size)
    if cfg.LONGCTX_ENABLED and cfg.CE_CHUNK <= 0:
        cfg.CE_CHUNK = 1024
        print("[longctx] CE_CHUNK=0 -> usando --ce-chunk 1024", file=sys.stderr)

    if not (args.prepare_data or args.train or args.eval_holdout):
        print("Nada que hacer. Pasa --prepare-data, --train o --eval-holdout.",
              file=sys.stderr)
        sys.exit(1)

    rank, world_size = 0, 1
    cfg.DDP = bool(args.ddp)
    if cfg.DDP:
        rank, world_size = _init_ddp(cfg, args)
        rank = dist.get_rank()
        world_size = dist.get_world_size()

    trainer = TopoGPT3Trainer(cfg, start_tier=args.start_tier,
                              rank=rank, world_size=world_size)

    if args.prepare_data and rank == 0:
        trainer.prepare_all(force=args.force_prepare)

    ckpt_exists = (Path(cfg.CHECKPOINT_DIR) / "last" / "model.safetensors").exists()
    legacy_exists = any(
        (Path(cfg.CHECKPOINT_DIR) / d.name / "model.safetensors").exists()
        for d in Path(cfg.CHECKPOINT_DIR).iterdir()
        if d.is_dir() and d.name.startswith("step_")
    ) if Path(cfg.CHECKPOINT_DIR).exists() else False

    should_resume = (not args.from_scratch) and (ckpt_exists or legacy_exists)
    if args.from_scratch and (ckpt_exists or legacy_exists):
        trainer.logger.info(
            "--from-scratch: ignorando checkpoints existentes y arrancando random."
        )

    if should_resume:
        # T4.4: solo rank 0 toca disco; pesos, optimizador y estado llegan
        # al resto por broadcast (el DDP constructor re-difunde parametros).
        state, opt_state = None, None
        if rank == 0:
            state = trainer.ckpt.load_latest(trainer.model, trainer.optimizer)
            opt_state = trainer.optimizer.state_dict()
        payload = [state, opt_state]
        if cfg.DDP:
            dist.broadcast_object_list(payload, src=0)
        state, opt_state = payload
        if state is not None and rank != 0 and opt_state is not None:
            trainer.optimizer.load_state_dict(opt_state)
        if state is not None:
            trainer.global_step = state.get("global_step", 0)
            trainer.completed_tiers = state.get("completed_tiers", [])
            trainer.resume_progress = state.get("tier_progress")
            trainer.logger.info(
                f"Auto-resume desde step={trainer.global_step} "
                f"completed_tiers={trainer.completed_tiers}"
            )

    # Checkpoint cargado: ahora DDP puede difundir parametros desde rank 0.
    trainer.enable_ddp()

    if args.train:
        trainer.run()

    if args.eval_holdout:
        if rank == 0:
            trainer._eval_combined_holdout()
        trainer._barrier()

    if cfg.DDP and dist.is_initialized():
        dist.destroy_process_group()


if __name__ == "__main__":
    main()
