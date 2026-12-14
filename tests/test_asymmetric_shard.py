"""T4.1: disjoint, equal-length asymmetric shards of one token stream."""

import pickle

import numpy as np
import torch

from topogpt3.train import AsymmetricShardDataset

N = 1000
LENS = (64, 32)
SUPER = sum(LENS)


def _tokens(tmp_path):
    path = tmp_path / "tokens.bin"
    data = np.arange(N, dtype=np.uint16)
    mm = np.memmap(path, dtype=np.uint16, mode="w+", shape=data.shape)
    mm[:] = data
    mm.flush()
    return path, mm


def test_equal_length_and_disjoint_offsets(tmp_path):
    _, mm = _tokens(tmp_path)
    ds0 = AsymmetricShardDataset(mm, LENS, 0)
    ds1 = AsymmetricShardDataset(mm, LENS, 1)
    expected = (N - 1) // SUPER
    assert len(ds0) == len(ds1) == expected
    assert ds0.seq_len == LENS[0] and ds1.seq_len == LENS[1]

    for idx in (0, 3, expected - 1):
        x0, y0 = ds0[idx]
        x1, y1 = ds1[idx]
        start = idx * SUPER
        assert torch.equal(x0, torch.arange(start, start + LENS[0]))
        assert torch.equal(y0, torch.arange(start + 1, start + LENS[0] + 1))
        assert torch.equal(x1, torch.arange(start + LENS[0], start + SUPER))
        assert torch.equal(y1, torch.arange(start + LENS[0] + 1, start + SUPER + 1))


def test_rank1_shard_is_the_tail_of_each_super_block(tmp_path):
    _, mm = _tokens(tmp_path)
    ds1 = AsymmetricShardDataset(mm, LENS, 1)
    x, _ = ds1[0]
    assert int(x[0]) == LENS[0]
    assert int(x[-1]) == SUPER - 1


def test_pickles_memmap_by_path(tmp_path):
    path, mm = _tokens(tmp_path)
    ds = AsymmetricShardDataset(mm, LENS, 0)
    clone = pickle.loads(pickle.dumps(ds))
    assert isinstance(clone.tokens, np.memmap)
    assert str(clone.tokens.filename) == str(path)
    x0, y0 = ds[2]
    x1, y1 = clone[2]
    assert torch.equal(x0, x1) and torch.equal(y0, y1)
