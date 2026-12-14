# Neural Atlas · TopoGPT3

A port of [Neural Atlas (qwen-atlas)](https://github.com/sashasaw/qwen-atlas/)
to TopoGPT3. The viewer is unchanged in spirit: a Three.js/WebGL scene of the
decoder stack, expandable layers, token playback, an inspector with numerical
probes, a parameter map and a field guide.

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

The architecture-specific panels were retargeted to TopoGPT3: grouped-query
attention with a sliding window, a QuaternionTorusBrain shared expert, a
gravity router and SwiGLU routed experts. The reference project's tests assert
Qwen4-specific tensors and recordings, so they were removed from this copy;
the TopoGPT3 repository's own test suite covers the model.
