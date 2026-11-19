# Plan de trabajo para agente — TopoGPT3 long-context en RTX 3060 (12 GB) + RTX 2060 (6 GB)

Ordenado por dependencias: cada fase tiene **tareas, archivos, criterios de aceptación verificables y comandos**. El agente no debe avanzar de fase sin pasar los gates.

> Intérprete con CUDA en esta máquina: `/home/grisun0/LazyOwn/env/bin/python` (torch 2.6.0+cu124).
> El torch del sistema (2.14 cu130) no funciona con el driver 550 (CUDA 12.4). `scripts/env.sh` exporta `TOPO_PY`.

---

## Objetivo y definición de hecho

| Métrica | Gate final |
|---|---|
| Contexto máx. entrenable, B=1, 3060 sola | ≥ 32 768 tokens (stretch: 65 536) |
| Contexto máx. entrenable, B=1, 2060 sola | ≥ 8 192 tokens (stretch: 16 384) |
| Throughput DDP asimétrico vs 3060 sola | ≥ 1.35× tokens/s |
| Equivalencia numérica chunked-CE vs CE completa | loss y gradientes dentro de tolerancia (test fp32) |
| Diagnóstico `phase_collapse_at_ctx` | sin colapso al ctx objetivo, o mitigación documentada |
| Checkpoints | `safetensors` antiguos cargan sin mismatch; resume DDP funciona |
| Tests | `pytest tests/` verde, incluidos heritage tests |

**Invariantes que el agente NO puede tocar:** álgebra de Hamilton / producto de Gauss (`apply_gauss_patch`), layout de parámetros reales (`kr/ki`, `Ww..Wz`) y nombres de tensores en safetensors, semántica de `recon_loss` (AE) y aux-loss MoE, diagnósticos Grassmannianos/Fisher, licencia y headers. Dependencias nuevas: solo `bitsandbytes` como extra opcional; FlexAttention requiere torch ≥ 2.5 (verificar en T0).

---

## Fase 0 — Auditoría y baseline (solo lectura + scripts de medición)

**T0.1 Auditoría de código.** Leer `topogpt3/model.py`, `train.py`, `trainer_utils_topo.py` y responder en `plans/audit.md`:
- ¿`lm_head` es `nn.Linear` plano o cuaterniónico? ¿Weight tying con el embedding?
- ¿Cómo se implementa `ATTN_WINDOW`: máscara densa `[L,L]`, `is_causal`, chunks? ¿Qué backend SDPA se activa en sm75 y sm86?
- ¿`grad_ckpt` envuelve el bloque completo (atención + `QuaternionTorusBrain`) o solo partes?
- ¿El tercer elemento del tuple del forward es el aux-loss MoE? ¿Qué parámetros quedan sin gradiente cuando un experto no recibe tokens (top-2 routing)?
- Versiones: torch, CUDA, NCCL. ¿`torch.cuda.can_device_access_peer(0,1)`?

**T0.2 Detección de dispositivos.** Script `scripts/detect_gpus.py`: con `CUDA_DEVICE_ORDER=PCI_BUS_ID`, mapear índice→nombre→VRAM y emitir `TOPO_GPU_BIG` / `TOPO_GPU_SMALL`. **Prohibido hardcodear "cuda:0 = 3060".**

**T0.3 Sonda de memoria y contexto.** Script `scripts/probe_ctx.py`: dado `--device`, `--seq-len`, `--chunk-ce on|off`, corre 3 pasos fwd+bwd+optimizer con `B=1` y reporta `max_memory_allocated/reserved` y tokens/s. Modo `--binary-search` para encontrar el ctx máximo. Guardar baseline (código actual) en `plans/baseline.json`.

**T0.4 Entorno.** `scripts/env.sh`:
```bash
export CUDA_DEVICE_ORDER=PCI_BUS_ID
export PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
export NCCL_P2P_DISABLE=1   # seguro en GeForce mixto Turing+Ampere
export NCCL_IB_DISABLE=1
export NCCL_DEBUG=INFO      # solo primeras runs DDP
```

**Gate 0:** auditoría escrita + baseline medido en ambas tarjetas.

---

## Fase 1 — Chunked Cross-Entropy (la palanca #1)

**T1.1 API de hidden.** Añadir a `TopoGPT2.forward` un modo `return_hidden=True` (o método `forward_hidden`) que devuelva `(hidden, recon_loss, aux_loss)` sin materializar logits. Sin romper la firma actual.

**T1.2 Head+CE por chunks.** Nuevo `topogpt3/losses.py` con `chunked_head_ce(hidden, targets, head, chunk=1024)`:
- Trocea dimensión secuencia; por chunk: logits → CE en fp32 con `reduction="sum"` → `argmax` para acumular aciertos.
- Envolver cada chunk en `grad_ckpt(..., use_reentrant=False)`.
- Devolver `(loss_sum, n_correct, n_tokens)`; el caller divide por `n_tokens` y suma `AE_RECON_WEIGHT*recon + aux` como hoy.
- Si el head es `nn.Linear` plano: evaluar Liger `fused_linear_cross_entropy` como alternativa; si es cuaterniónico, chunking manual.

**T1.3 Integración.** Parchear `TopoGPT3Trainer._train_one_tier` y `_evaluate` en `train.py`. Flag `--ce-chunk N` (0 = legacy).

**T1.4 Test de equivalencia.** `tests/test_chunked_ce.py`: config micro, fp32, CPU, semilla fija → loss chunked ≈ loss completa (rtol 1e-5) y gradientes equivalentes. Test de memoria en GPU: pico del head constante al duplicar L.

**Gate 1:** tests verdes + `probe_ctx.py` muestra que el pico de memoria del head deja de crecer con L; ctx máximo de la 3060 sube ≥ 4× vs baseline.

---

## Fase 2 — Sliding window con memoria O(L)

**T2.1 (condicional a T0.1).** Si la máscara de window es densa `[L,L]`: eliminarla. Preferido: **FlexAttention** con `BlockMask` sliding-window+causal. Fallback si compile falla en Turing: SDPA por bloques locales (ventanas con solape W).

**T2.2 Test de correctitud.** `tests/test_window_attention.py`: nueva vs referencia densa en L=512, W=128 (fp32, tol 1e-4). Memoria a L=16k vs 32k crece lineal.

**T2.3 Interacción con memory tokens.** `N_MEMORY_TOKENS`/`MEMORY_SEGMENT_LEN` siguen visibles globalmente tras el cambio.

**Gate 2:** `ATTN_WINDOW=0` (full) sigue funcionando vía SDPA; con window, memoria lineal en L medida; tests verdes.

---

## Fase 3 — Checkpointing y micro-optimizaciones

**T3.1** Cobertura de `grad_ckpt` al bloque completo, incluyendo las 16 contracciones complejas del `QuaternionTorusBrain`. Medir antes/después.

**T3.2** Higiene AMP: `torch.fft.*` y einsum complejo en `autocast(enabled=False)` con entradas fp32, explícito y documentado. `GradScaler` intacto.

**T3.3** DataLoader: `num_workers=2..4`, `pin_memory=True`, `persistent_workers=True`.

**T3.4 (opcional, flag)** `--optim adamw8bit` vía bitsandbytes (extra opcional). Si no aporta, cerrar como "no merge".

**Gate 3:** ctx máximo 3060 ≥ 32 768 y 2060 ≥ 8 192 con B=1 (sonda); overhead de checkpointing documentado.

---

## Fase 4 — DDP asimétrico 2:1 (3060:2060)

**T4.1 Sharding del token stream.** `--ddp --seq-lens L_BIG,L_SMALL`: super-bloque = `L_BIG + L_SMALL` tokens; rank 0 toma los primeros `L_BIG`, rank 1 los siguientes `L_SMALL`. Mismo nº de optimizer steps en ambos ranks (truncar al mínimo común). Resume con `SkipBatchSampler`.

**T4.2 Ponderación de loss por tokens.** Cada rank escala su loss-sum por `world_size / T_step`, `T_step = GRAD_ACCUM × B × (L_BIG + L_SMALL)`. `recon_loss` y aux MoE convertidos a sumas por tokens locales. Fórmula en docstring.

**T4.3 Wrapping DDP.** `DistributedDataParallel(model, device_ids=[local_rank], find_unused_parameters=True, gradient_as_bucket_view=True)`; `no_sync()` salvo último micro-batch; `init_process_group(timeout=timedelta(minutes=30))`.

**T4.4 Rango 0 vs resto.** Checkpoint, `GrassmannianTracker.snapshot`, `EfficiencyMetrics`, logging y eval: solo rank 0 sobre `model.module`, con `dist.barrier()`.

**T4.5 Lanzamiento.** `scripts/train_ddp.sh` con `torchrun --nproc_per_node=2`; mapeo rank→GPU desde `detect_gpus.py`.

**T4.6 Test de humo DDP.** 100 pasos micro: loss decrece, sin hangs, resume tras kill -9, ambas GPUs activas. Benchmark tokens/s.

**Gate 4:** ≥ 1.35× tokens/s vs 3060 sola; resume correcto; sin OOM en la 2060.

**Plan B:** `--role-split`: 3060 entrena; 2060 corre `api_server` + `eval/diag_static.py` + rollouts HRM. `make train-solo` + `make serve-aux`.

---

## Fase 5 — Contexto largo *útil*: curriculum + YaRN + validación de fase

**T5.1** Tier/phase final long-ctx en `TIER_SEQ_LEN`/`PROGRESSIVE_WINDOW` (8k→16k→32k), `MAX_SEQ_LEN = max(TIER_SEQ_LEN)`. Escalar `ATTN_WINDOW` y `MEMORY_SEGMENT_LEN`.

**T5.2** YaRN: `rope.enable_yarn(factor=..., orig_max=max_tier_original)` en la transición (solo frecuencias RoPE).

**T5.3 Validación científica.** `python eval/diag_static.py --context-diagnostic` antes/después de cada salto; registrar `phase_collapse_at_ctx`, δ, κ, gap de Fisher en `plans/longctx_report.md`. **Si δ < 0.01 al ctx objetivo, el gate no pasa.**

**T5.4** Run real desde `checkpoints_topogpt3/last`, tier largo 1 época; comparar val/holdout ppl.

**Gate 5:** reporte con curvas ppl/ctx y diagnósticos; sin colapso de fase o mitigación validada.

---

## Fase 6 — Cierre

- Makefile: `make probe-ctx`, `make train-long`, `make train-ddp`, `make diag-ctx`, `make test-longctx`.
- `README.md` / `cheatsheet.md`: sección long-context con números medidos.
- `pytest tests/` + heritage verdes; `ruff` limpio.
- Tabla baseline→final en `plans/longctx_report.md`.

## Reglas operativas del agente

1. Un commit por tarea, `feat(longctx): T1.2 chunked head CE`, rama `feat/longctx-ddp`. Nada de force-push.
2. Prohibido avanzar de fase con gates en rojo; reportar bloqueo con logs y medición.
3. Toda afirmación de memoria/velocidad sale de `probe_ctx.py` o `torch.cuda.max_memory_allocated`.
4. Si una tarea toca el forward, test de equivalencia numérica antes de commitear.
5. Riesgos: OOM en 2060 → bajar `L_SMALL`; hang NCCL → `NCCL_DEBUG=INFO`, mismo nº de steps; fp16 → vigilar `scaler.get_scale()`; compile lento en Turing → SDPA por bloques.

Orden crítico: F1 → F2 → F3 secuenciales y baratas; F4 riesgo de ingeniería; F5 decide si el contexto largo sirve.
