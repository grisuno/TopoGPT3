"""CUDA device discovery that never assumes which index is which card.

Indices are those of the *current process* (whatever CUDA_DEVICE_ORDER /
CUDA_VISIBLE_DEVICES are in effect), so a mapping computed here is always
consistent with ``torch.device(f"cuda:{idx}")`` in the same process.
"""

from __future__ import annotations

import torch


def detect_gpus() -> dict:
    """Return ``{"devices": [...], "big": idx, "small": idx}``.

    ``big`` / ``small`` are the indices with the most / least total VRAM.
    Without CUDA both are ``None`` and ``error`` explains why.
    """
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
        })
    by_mem = sorted(devices, key=lambda d: (d["vram_mib"], -d["index"]))
    return {"devices": devices, "big": by_mem[-1]["index"], "small": by_mem[0]["index"]}


def rank_device_index(local_rank: int, world_size: int) -> int:
    """GPU index for a DDP rank: rank 0 -> largest VRAM, rank 1 -> next, ...

    Ranks are ordered by descending VRAM so the asymmetric shard sizes
    (``--seq-lens L_BIG,L_SMALL``) land on the card that can hold them.
    """
    info = detect_gpus()
    if not info["devices"]:
        raise RuntimeError(info.get("error", "no CUDA devices"))
    order = sorted(info["devices"], key=lambda d: (-d["vram_mib"], d["index"]))
    if world_size > len(order):
        raise RuntimeError(f"world_size={world_size} > {len(order)} visible GPUs")
    return order[local_rank]["index"]
