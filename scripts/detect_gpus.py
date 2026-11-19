#!/usr/bin/env python3
"""Map CUDA device indices (PCI bus order) to name and VRAM.

Emits TOPO_GPU_BIG / TOPO_GPU_SMALL (indices of the largest and smallest
VRAM device) so no script has to assume which index is which card.

Usage:
    python scripts/detect_gpus.py            human-readable table + JSON
    python scripts/detect_gpus.py --export   shell `export` lines (for eval)
"""

from __future__ import annotations

import argparse
import json
import os
import sys

os.environ.setdefault("CUDA_DEVICE_ORDER", "PCI_BUS_ID")

import torch


def detect() -> dict:
    """Return {"devices": [...], "big": idx, "small": idx} in PCI bus order."""
    if not torch.cuda.is_available():
        return {"devices": [], "big": None, "small": None,
                "error": "CUDA not available in this interpreter"}
    devices = []
    for i in range(torch.cuda.device_count()):
        p = torch.cuda.get_device_properties(i)
        devices.append({
            "index": i,
            "name": p.name,
            "vram_mib": p.total_memory // (1024 * 1024),
            "capability": f"sm{p.major}{p.minor}",
            "pci_bus_id": getattr(p, "pci_bus_id", None),
        })
    by_mem = sorted(devices, key=lambda d: d["vram_mib"])
    return {"devices": devices, "big": by_mem[-1]["index"], "small": by_mem[0]["index"]}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--export", action="store_true", help="print shell export lines")
    args = ap.parse_args()
    info = detect()
    if args.export:
        if info["big"] is None:
            print(f"echo 'detect_gpus: {info.get('error')}' >&2")
            return 0
        print(f"export TOPO_GPU_BIG={info['big']}")
        print(f"export TOPO_GPU_SMALL={info['small']}")
        return 0
    for d in info["devices"]:
        print(f"cuda:{d['index']}  {d['name']:<28} {d['vram_mib']:>6} MiB  {d['capability']}")
    print(json.dumps(info, indent=2))
    return 0 if info["big"] is not None else 1


if __name__ == "__main__":
    sys.exit(main())
