"""T5.2: idempotent YaRN application on RoPE frequencies."""

import torch

from topogpt3.model import RotaryEmbedding


def _rope() -> RotaryEmbedding:
    return RotaryEmbedding(d_head=16, max_seq_len=64, base=10000)


def test_set_yarn_is_idempotent():
    rope = _rope()
    rope.set_yarn(4.0, orig_max=256)
    once = rope.inv_freq.clone()
    rope.set_yarn(4.0, orig_max=256)
    torch.testing.assert_close(once, rope.inv_freq)


def test_set_yarn_restores_plain_rope():
    rope = _rope()
    plain = rope.inv_freq.clone()
    rope.set_yarn(8.0, orig_max=512)
    assert not torch.allclose(plain, rope.inv_freq)
    rope.set_yarn(1.0, orig_max=512)
    torch.testing.assert_close(plain, rope.inv_freq)


def test_cache_grows_on_demand_after_long_context():
    rope = _rope()
    rope.set_yarn(4.0, orig_max=256)
    q = torch.randn(1, 2, 300, 16)
    k = torch.randn(1, 2, 300, 16)
    q_rot, k_rot = rope(q, k, seq_len=300)
    assert q_rot.shape == q.shape and k_rot.shape == k.shape
    assert rope._cos_cache.shape[0] >= 300


def test_set_yarn_never_touches_non_rope_state():
    rope = _rope()
    plain = rope.inv_freq.clone()
    rope.set_yarn(2.0, orig_max=128)
    assert rope.yarn_factor == 2.0 and rope.yarn_orig_max == 128
    rope.set_yarn(1.0, orig_max=128)
    torch.testing.assert_close(plain, rope.inv_freq)
