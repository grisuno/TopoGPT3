#!/usr/bin/env bash
# Asymmetric DDP 2:1 (RTX 3060 12 GB : RTX 2060 6 GB), Fase 4.
#
# Usage:
#   scripts/train_ddp.sh                      # curriculum normal en 2 GPUs
#   scripts/train_ddp.sh --long-ctx           # + fases de contexto largo
#
# Env overrides: L_BIG L_SMALL BATCH_SIZE GRAD_ACCUM CE_CHUNK EXTRA_ARGS
set -euo pipefail
cd "$(dirname "$0")/.."

# shellcheck source=scripts/env.sh
source scripts/env.sh

L_BIG="${L_BIG:-32768}"
L_SMALL="${L_SMALL:-16384}"
BATCH_SIZE="${BATCH_SIZE:-1}"
GRAD_ACCUM="${GRAD_ACCUM:-1}"
CE_CHUNK="${CE_CHUNK:-1024}"

exec "$TOPO_PY" -m torch.distributed.run \
  --standalone \
  --nproc_per_node=2 \
  --module topogpt3.train \
  --train \
  --ddp \
  --seq-lens "${L_BIG},${L_SMALL}" \
  --batch-size "${BATCH_SIZE}" \
  --grad-accum "${GRAD_ACCUM}" \
  --ce-chunk "${CE_CHUNK}" \
  "$@"
