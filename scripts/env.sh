# Source this file before long-context probes or DDP runs:  source scripts/env.sh
#
# TOPO_PY: interpreter with a CUDA build that matches the installed driver
# (driver 550 -> CUDA 12.4; the system torch cu130 cannot initialise CUDA).
# Override by exporting TOPO_PY before sourcing.
export TOPO_PY="${TOPO_PY:-/home/grisun0/LazyOwn/env/bin/python}"

export CUDA_DEVICE_ORDER=PCI_BUS_ID
export PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
export NCCL_P2P_DISABLE=1   # mixed GeForce Turing+Ampere: no reliable P2P
export NCCL_IB_DISABLE=1
export NCCL_DEBUG="${NCCL_DEBUG:-WARN}"   # set INFO for the first DDP runs

eval "$("$TOPO_PY" "$(dirname "${BASH_SOURCE[0]:-$0}")/detect_gpus.py" --export)"
