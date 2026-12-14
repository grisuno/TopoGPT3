import { icon } from './icons.js'
import {
  stats as s,
  num,
  short,
  esc,
  clean,
  E,
  K,
  N,
  STAGES,
  two,
  D,
  WIDTH,
  HEADS,
  KV_HEADS,
} from './model.js'

const specs = {
  routed: [
    'Routed experts',
    s.routed,
    '#a187ff',
    `Every layer has ${E} independent feed-forward networks. A single expert contains gate, up and down matrices. Only ${K} are chosen per token in each layer.`,
    `${N} × ${E} × 3 × ${D} × ${WIDTH}`,
    'topo_brain.experts.gate_proj',
  ],
  memory: [
    'Attention',
    s.attention,
    '#41dac8',
    `Grouped-query attention with a causal sliding window. ${N} attention blocks share ${'two'} key/value heads across the query groups. The total includes the query, key, value and output projections and the learned temperature.`,
    `${N} × (q + k + v + o + temperature)`,
    'attn.q_proj',
  ],
  tokens: [
    'Embedding & head',
    s.tokens,
    '#ffbd70',
    `The input table fetches one ${D}-value vector per token ID. The output head reuses the same table (weight tying), so the ${num(50257)} rows are counted once.`,
    `${num(50257)} × ${D}`,
    'embed_tokens',
  ],
  mixers: [
    'Torus brain',
    s.shared,
    '#d07fff',
    'The shared expert is a quaternion-spectral network over a torus. It encodes the hidden state, filters it in the Fourier domain, passes messages between torus nodes and decodes a residual update.',
    `${N} × ${num(Math.round(s.shared / N))}`,
    'topo_brain.shared_expert.readout.0',
  ],
  routers: [
    'Routers',
    s.routers,
    '#d9c99d',
    `Each layer scores ${E} experts with a dot product per expert. Taking the ${K} best scores makes the expert bank sparse in use.`,
    `${N} × ${E} × ${D}`,
    'topo_brain.router',
  ],
  norms: [
    'Norms',
    s.norms,
    '#8fd6ff',
    `Two RMSNorm per decoder layer, before attention and before the mixture of experts, plus the final norm before the output head.`,
    `${N} × 2 × ${D} + ${D}`,
    'norm1.weight',
  ],
  memory_tokens: [
    'Memory tokens',
    s.memory,
    '#55aefc',
    'Learned latent slots that compress earlier context for the long-context path. They are prepended to each segment.',
    `1 × 32 × ${D}`,
    'memory_tokens',
  ],
}
const breakdown = () => Object.entries(specs)
const button = (key, label, active, attr) =>
  `<button data-${attr}="${key}" aria-pressed="${active}">${label}</button>`
const q = n => n.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
export function scaleView(root, { read, seek, navigate, open }) {
  let selected = 'routed',
    highlight = true,
    bits = 32
  const total = () => s.core
  function render() {
    const { pass, ex, frame } = read()
    const rows = breakdown(),
      t = total()
    const [title, n, tint, description, formula, matrix] = specs[selected]
    const layers = pass.layers
      .map(
        (l, i) =>
          `<button class="layer-tile" data-level="${i + 1}" title="Layer ${i + 1} · open in 3D" aria-label="Explore layer ${i + 1} in 3D"><canvas width="96" height="96"></canvas></button>`,
      )
      .join('')
    root.innerHTML = `<div class="scale-inner">
      <div class="scale-heading">
        <div><h1>Parameter map</h1>
        <p>TopoGPT3 <span>·</span> Area represents the number of learned values.</p></div>
        <div class="segmented">${button('core', 'Core', true, 'size')}</div>
      </div>
      <div class="scale-layout">
        <section class="panel map-panel">
          <div class="map-top"><div><span class="eyebrow">TopoGPT3 parameters</span><h2>${num(t)}</h2></div>
          <button class="map-toggle" role="switch" aria-checked="${highlight}" data-highlight><i></i>Highlight active experts</button></div>
          <div class="mass-map" aria-label="Area chart of parameter groups">
            <div class="map-major" style="height:${(s.routed / t) * 100}%">
              <div class="routed-mass ${highlight ? 'highlight' : ''}" style="width:100%">
                ${layers}
              </div>
            </div>
            <div class="map-minor" style="height:${(1 - s.routed / t) * 100}%">${rows
              .filter(([k]) => k !== 'routed')
              .map(
                ([k, [name, v, c]]) =>
                  `<button style="flex:${v};--mass:${c}" data-category="${k}" title="${name} · ${num(v)}" aria-label="${name}"></button>`,
              )
              .join('')}</div>
          </div>
          <div class="map-caption">
            <span><i></i>1 tile = 1 layer <b>·</b> ${num(s.routed / N)} routed weights</span>
            <span class="kind-key"><i style="background:hsl(292 64% 55%)"></i>Spectral layer</span>
            <span>${icon('MousePointer2', 14)}Select a layer for 3D</span>
          </div>
          <div class="token-compare">
            <div class="token-select">
              <label for="scale-token">Token</label>
              <select id="scale-token" aria-label="Token for the expert map">${ex.steps.map((x, i) => `<option value="${i}" ${i === frame.index ? 'selected' : ''}>${two(i + 1)} · ${esc(clean(x.text))}</option>`).join('')}</select>
            </div>
            <div><strong>${N * K} <span>of ${N * E}</span></strong><small>Routed experts used</small></div>
            <div><strong>${short(s.routedUsed, 3)}</strong><small>Routed weights used</small></div>
            <div><strong>${((100 * K) / E).toFixed(1)}%</strong><small>Of the expert bank</small></div>
          </div>
        </section>
        <aside class="panel breakdown">
          <div class="break-title"><h2>Weight groups</h2><button class="info" data-explain title="How parameters are counted" aria-label="How parameters are counted">${icon('Info', 16)}</button></div>
          <div class="groups">${rows.map(([k, [name, size, color]]) => `<button data-category="${k}" aria-pressed="${k === selected}" style="--mass:${color}"><i></i><span>${name}</span><b>${short(size)}</b><small>${((size / t) * 100).toFixed(size / t < 0.001 ? 2 : 1)}%</small></button>`).join('')}</div>
          <section class="group-info" style="--mass:${tint}">
            <h3>${title}</h3><span class="exact-count">${num(n)} weights</span>
            <p>${description}</p><div class="group-formula">${formula}</div>
            <button class="inline-button" data-more>${matrix ? 'Inspect a matrix' : 'About the weights'} ${icon('ArrowUpRight', 15)}</button>
          </section>
        </aside>
      </div>
      <section class="storage panel">
        <div class="storage-total"><i>${icon('MemoryStick', 23)}</i><div><span class="eyebrow">Raw weight storage</span><h2>${q((t * bits) / 8e9)} GB</h2></div></div>
        <div class="segmented">${[
          [32, 'FP32'],
          [16, 'BF16'],
          [8, '8-bit'],
        ]
          .map(([n, label]) => button(n, label, n === bits, 'bits'))
          .join('')}</div>
        <p>${num(t)} values × ${bits} bits ÷ 8. This ideal estimate excludes caches and runtime memory. The local TopoGPT3 weights are stored as 32-bit floats.</p>
      </section>
      <div class="scale-questions">
        <details><summary>How is TopoGPT3 organized?</summary><p>${N} decoder layers. Each layer has grouped-query attention with ${HEADS} query heads and ${KV_HEADS} key/value heads of width ${D / HEADS}, followed by a QuaternionTorusBrain shared expert and ${E} routed SwiGLU experts. A router selects ${K} of them per token.</p></details>
        <details><summary>Why is the output head not counted separately?</summary><p>The input embedding and the output head are tied: they are one matrix. It is counted once, as the vocabulary table that serves both roles in a forward pass.</p></details>
      </div>
    </div>`
    const canvases = root.querySelectorAll('.layer-tile canvas')
    canvases.forEach((canvas, i) => {
      const g = canvas.getContext('2d')
      const group = pass.layers[i]
      g.fillStyle = '#0b1020'
      g.fillRect(0, 0, 96, 96)
      for (let j = 0; j < E; j++) {
        const active = group.ids.includes(j)
        const lightness = 45 + ((i * 67 + j * 13) % 21)
        const strength = highlight ? 0.58 : 1
        g.fillStyle = active && highlight ? '#56f8df' : `hsl(292 64% ${strength * lightness}%)`
        g.fillRect((j % 16) * 6, Math.floor(j / 16) * 6, 5, 5)
      }
    })
    root.querySelector('#scale-token').onchange = e => {
      seek(+e.target.value * STAGES)
      render()
      root.querySelector('#scale-token').focus({ preventScroll: true })
    }
    root.querySelector('[data-more]').onclick = () => {
      if (!matrix) return open('about')
      open('matrices', { key: matrix })
    }
  }
  root.addEventListener('click', e => {
    const node = e.target.closest('button')
    if (!node) return
    const { category, level, bits: newBits, explain } = node.dataset
    if (level) {
      seek(read().frame.index * STAGES + 2 * +level - 1)
      navigate('layer')
      return
    }
    if (explain != null) return open('about')
    let selector
    if (category) {
      selected = category
      selector = '.groups [data-category="' + category + '"]'
    } else if (newBits) {
      bits = +newBits
      selector = '[data-bits="' + bits + '"]'
    } else if ('highlight' in node.dataset) {
      highlight = !highlight
      selector = '[data-highlight]'
    } else return
    render()
    root.querySelector(selector).focus({ preventScroll: true })
  })
  return render
}
