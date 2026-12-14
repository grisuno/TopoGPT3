# Long-context report (T5.3)

Estado de la rama `feat/longctx-ddp` y mediciones. Las filas de diagnostico por
fase las anade el trainer (`--long-ctx`) al final de este fichero.

## Implementado

| Fase | Tarea | Estado |
|---|---|---|
| 0 | T0.1-T0.4 auditoria, devices, probe, env | hecho |
| 1 | T1.1-T1.4 hidden mode, chunked head CE, integracion, tests | hecho |
| 2 | T2.1/T2.3 sliding window O(L*W) + memory tokens | hecho (T2.2 test en `tests/test_window_attention.py`) |
| 3 | T3.1 brain chunked/ckpt, T3.2 fp32 FFT, T3.3 DataLoader workers, T3.4 adamw8bit opcional | hecho |
| 4 | T4.1 sharding asimetrico + resume, T4.2 loss por tokens, T4.3 DDP, T4.4 rank 0, T4.5 `scripts/train_ddp.sh`, T4.6 smoke | implementado; smoke CPU/gloo verde; benchmark GPU pendiente |
| 5 | T5.1 geometria por fase, T5.2 YaRN idempotente, T5.3 diagnostico + gate, T5.4 run real | T5.1-T5.3 implementado; T5.4 pendiente de GPU |
| 6 | Makefile, docs, tests, reporte | hecho salvo numeros GPU |

## Mediciones existentes (Gate 1, `plans/gate1.json`)

| Tarjeta | Baseline ctx max | Chunked-CE ctx max | tok/s | Pico MiB |
|---|---|---|---|---|
| RTX 3060 12 GB | 21 760 | 25 600 | 1157 | 10 404 |
| RTX 2060 6 GB | 10 752 | 13 056 | 1249 | 5168 |

El maximo de contexto sube ~1.18x con chunked CE, no el 4x que pedia el Gate 1;
el cuello restante es el cuerpo del modelo (brain/attention), no el head.

## Smoke tests de esta sesion (CPU)

- `tests/`: 163 passed, 7 skipped, 3 failed por falta de
  `checkpoints_topogpt3/last/model.safetensors` (checkpoint eliminado del
  working tree); no relacionado con long-context.
- DDP gloo 2 ranks, shards 32/16 tokens: loss decrece, gradientes promediados.
- `topogpt3.train --ddp --seq-lens 256,128` end-to-end con datos sinteticos:
  3 epocas, checkpoint y resume a mitad de tier (`reanudando epoca 3 desde batch 5`).
- `topogpt3.train --long-ctx --longctx-seq-lens 512,1024` (micro): fases
  completadas, YaRN aplicado, gate de fase evaluado y filas anadidas abajo.

## Pendiente (requiere GPU)

El interprete disponible hoy (`/home/grisun0/LazyOwn/env/bin/python`) tiene
torch `2.15.0+cu132`, que no inicializa CUDA con el driver 550 (CUDA 12.4).
Hasta usar un torch cu124:

- Gate 3: contexto maximo 3060 >= 32 768 y 2060 >= 8 192 con B=1 (`make probe-ctx-search`).
- Gate 4: >= 1.35x tok/s DDP asimetrico vs 3060 sola (`make train-ddp` + benchmark).
- Gate 5: run real de las fases largas y curva ppl/ctx con diagnosticos.

## Diagnostico por fase

| ctx | window | YaRN | delta_max | delta_mean | Fisher gap | kappa_F | r_eff | val_loss |
|---|---|---|---|---|---|---|---|---|
| 512 | 512 | 2.0 | 0.5000 | 0.2536 | 2.006e-02 | 8.728e+00 | 1 | nan |
| 512 | 512 | 2.0 | 0.5000 | 0.2592 | 2.734e-02 | 1.268e+01 | 1 | 9.8841 |
| 1024 | 512 | 2.0 | 0.5000 | 0.2592 | nan | nan | 0 | nan |
| 1024 | 512 | 2.0 | 0.5000 | 0.2520 | nan | nan | 0 | 9.8096 |
