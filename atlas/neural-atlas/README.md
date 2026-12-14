# Neural Atlas · TopoGPT3

A port of [Neural Atlas](https://github.com/sashasaw/qwen-atlas/) by
[sashasaw](https://github.com/sashasaw) to TopoGPT3. Many thanks to the original
author: the Three.js/WebGL scene, the viewer interface, the unfolding
interaction and the recording format come from that project. The
TopoGPT3-specific recorder, panels, data and computation graph were adapted
here.

**Open [index.html](index.html) in a current browser.** It is a single offline
file that includes the viewer, fonts, shaders, recordings and weight samples.

## Data

`data/` is generated from the real TopoGPT3 weights by
[`scripts/record_topogpt3.py`](scripts/record_topogpt3.py):

```sh
python atlas/neural-atlas/scripts/record_topogpt3.py
cd atlas/neural-atlas
npm ci
npm run build
```

The recorder writes `config.json`, `shapes.json`, `crops.json`/`crops.bin` and
one JSON + FP16 binary recording per prompt (`fox`, `sky`, `france`,
`network`). The viewer reads them at build time and inlines everything into
`index.html`.

## Differences from the reference project

The architecture-specific panels and the expanded-layer graph were retargeted
to TopoGPT3: grouped-query attention with RoPE, a learnable temperature and a
sliding window; RMSNorm before each sub-block; a QuaternionTorusBrain shared
expert (spectral autoencoder, torus assignment, spectral layers, quaternion
message passing and readout); a linear router with top-2 renormalization; and
four routed SwiGLU experts whose output is added to the shared output. The
recorder also exports the algebra specification: split activations, block
n=4, and Hamilton product or componentwise tying (`SPECTRAL_ALGEBRA`). The
reference project's tests assert its original model's tensors and recordings,
so they were removed from this copy; the TopoGPT3 repository's own test suite
covers the model.
