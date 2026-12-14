import {
  clamp,
  clean,
  esc,
  parts,
  pct,
  num,
  N,
  two,
  K,
  E,
  D,
  WIDTH,
  HEADS,
  KV_HEADS,
  SHARED,
  expertSamples,
} from './model.js'
import { go, signed, miniStat } from './probes.js'

export const layerChooser = cursor =>
  `<label class="select-label">Layer<select data-select="layer">${Array.from({ length: N }, (_, i) => `<option value="${i + 1}" ${cursor === i + 1 ? 'selected' : ''}>${two(i + 1)} · Spectral layer</option>`).join('')}</select></label>`
const context = (pass, layer) => `Layer ${two(layer)}  /  ${esc(clean(pass.text))}  /  ID ${pass.id}`
const tabs = (layer, on) => `<div class="dialog-tools layer-tabs">${layerChooser(layer)}
  <div class="segmented">${[
    ['attention', 'Attention'],
    ['experts', 'Experts'],
    ['residual', 'Residual'],
  ]
    .map(([key, label]) => `<button data-replace="${key}" aria-pressed="${on === key}">${label}</button>`)
    .join('')}</div></div>`

export function attentionPanel({ pass, frame, ex, layer }, opt) {
  const info = pass.layers[layer - 1]
  const values = info.memory
  const n = frame.index + 1
  const chosen = clamp(opt.head ?? 0, 0, HEADS - 1)
  const head = values.subarray(chosen * n, (chosen + 1) * n)
  const focus = head.indexOf(Math.max(...head))
  const tokens = ex.steps.slice(0, n)
  const chart = `<p>Each query asks which earlier tokens matter here. Head ${chosen + 1} puts its largest weight on <b>${esc(clean(tokens[focus].text))}</b> (${pct(head[focus])}). The current token can attend to itself.</p>
    <div class="heat-header"><span class="ins-title">${HEADS} query heads × ${n} position${n !== 1 ? 's' : ''}</span><span class="heat-tip">Choose a row</span></div>
    <div class="attention-map" style="--tokens:${n}">
    ${Array.from({ length: HEADS }, (_, h) => `<button class="head-row" aria-pressed="${h === chosen}" data-head="${h}"><b>${two(h + 1)}</b>${tokens.map((s, j) => `<i style="--weight:${Math.sqrt(values[h * n + j])}" title="Head ${h + 1} · ${esc(parts(s.text))} · ${pct(values[h * n + j])}"></i>`).join('')}</button>`).join('')}</div>
    <div class="attn-tokens">${tokens.map((t, i) => `<span class="${i === focus ? 'top-pos' : ''}">${esc(clean(t.text))} <b>${pct(head[i])}</b></span>`).join('')}</div>
    <p>Each row sums to 100% before rounding. A weighted sum of the value vectors passes through the output projection. These weights describe one step of computation. They cannot explain a whole prediction by themselves.</p>
    <details><summary>How does the sliding window work?</summary><p>${HEADS} query heads share ${KV_HEADS} sets of keys and values. Rotary encoding adjusts ${D / HEADS} coordinates per head for position. A query at position p attends key k only if k ≤ p and p − k is below the window. This keeps memory linear in the sequence length.</p></details>`
  return {
    title: 'Sliding-window attention',
    kicker: context(pass, layer),
    body:
      tabs(layer, 'attention') +
      chart +
      `<div class="sub-actions">${go('matrices', 'Inspect weight matrices')}</div>`,
  }
}

export function expertPanel({ pass, layer }, opt) {
  const info = pass.layers[layer - 1]
  const rank = opt.rank ?? 0,
    shared = rank === K
  const id = info.ids[rank]
  const scale = shared ? info.shared : info.scores[rank]
  const samples = expertSamples(info, rank)
  const bin = opt.channel ?? 0
  const x = samples.gate[bin],
    y = samples.up[bin]
  const act = (x / (1 + Math.exp(-x))) * y
  const weights = Array.from(info.scores)
  const contribution = samples.down[0] * scale
  const selected = Array.from(info.ids)
  const lo = Math.min(...info.router),
    hi = Math.max(...info.router)
  const tile = (logit, i) => {
    const r = selected.indexOf(i)
    const intensity = (logit - lo) / Math.max(0.0001, hi - lo)
    const title = `Expert ${i} · ${signed(logit, 3)}${r < 0 ? ' · inactive' : ' · ' + pct(weights[r])}`
    const attrs = `style="--int:${intensity.toFixed(2)}" title="${title}" data-expert="${i}"`
    return r >= 0
      ? `<button ${attrs} data-rank="${r}" aria-label="${title}" aria-pressed="${r === rank}"></button>`
      : `<i ${attrs}></i>`
  }
  return {
    title: 'Mixture of experts',
    kicker: context(pass, layer),
    body:
      tabs(layer, 'experts') +
      `<p>A ${E} × ${D} router scores the token. The top ${K} experts share 100% of the routed weight. A separate shared expert always runs.</p>
    <div class="expert-board">
      <div class="route-grid">${Array.from(info.router, tile).join('')}</div>
      <div class="ranks">
      ${selected.map((k, i) => `<button class="rank" data-rank="${i}" aria-pressed="${i === rank}"><span>#${k}</span><i><b style="width:${(100 * weights[i]) / weights[0]}%"></b></i><strong>${pct(weights[i])}</strong></button>`).join('')}
      <button class="rank" data-rank="${K}" aria-pressed="${shared}"><span>Shared</span><small>Torus</small><strong>${pct(info.shared)}</strong></button>
      </div>
    </div>
    <span class="fine" id="expert-readout">${shared ? 'The shared expert is always active.' : `Expert ${id} · router logit ${signed(info.router[id], 4)}`} · IDs start at zero</span>
    <section class="sub-section">
      <h3>${shared ? 'Shared expert' : 'Expert ' + id} <span class="muted">· ${shared ? 'torus' : num(3 * WIDTH * D) + ' weights'}</span></h3>
      ${
        shared
          ? `<p>The hidden state is filtered spectrally, mapped to two torus angles, assigned to eight nodes, processed by quaternion spectral layers and message passing, then read out through ${D} → ${SHARED} → ${D}.</p>`
          : `<p>Two ${D} → ${WIDTH} projections produce a gate and an “up” vector. The gate passes through SiLU and multiplies the up vector element by element. A third matrix maps those ${WIDTH} products back to ${D} values.</p>`
      }
      <div class="sample-tabs">
        <span>${shared ? 'First eight readout coordinates' : 'First eight hidden coordinates'}</span><div class="segmented">${Array.from({ length: 8 }, (_, i) => `<button data-coordinate="${i}" aria-pressed="${bin === i}">${i}</button>`).join('')}</div>
      </div>
      <div class="formula">${shared ? `torus angle ${signed(x, 4)} · readout ${signed(y, 4)} → ${signed(samples.down[0], 5)}` : `SiLU(${signed(x, 4)}) × ${signed(y, 4)} ≈ ${signed(act, 5)}`}</div>
      <p>${
        shared
          ? `The shared output is added in full to the routed mix. Its share of the combined update is ${pct(info.shared)}.`
          : `For output coordinate 0, this expert contributes ${signed(samples.down[0], 5)} × ${scale.toFixed(4)} ≈ <b>${signed(contribution, 5)}</b>. Adding all ${K + 1} contributions gives <b>${signed(info.moeUpdate, 5)}</b> before the residual update.`
      }</p>
    </section>
    <div class="sub-actions">${go('residual', 'Where the sum goes')}${go('matrices', 'Explore matrices')}</div>`,
    mount(root) {
      function describe(target) {
        if (target.dataset.expert) root.querySelector('#expert-readout').textContent = target.title
      }
      root.querySelector('.route-grid').onpointerover = e => describe(e.target)
      root.querySelector('.route-grid').onpointerdown = e => describe(e.target)
    },
  }
}

export function residualPanel({ pass, layer }, opt) {
  const info = pass.layers[layer - 1]
  const r = opt.stream ?? 0
  const one = i => info.initial[i] + info.attnUpdate * info.injectA[i]
  const twoUpdates = i => one(i) + info.moeUpdate * info.injectM[i]
  return {
    title: 'Residual updates',
    kicker: context(pass, layer),
    body:
      tabs(layer, 'residual') +
      `<p>TopoGPT3 keeps one residual stream. Each block adds its result back to it. The four columns below are coordinates 0 to 3 of the ${D}-value hidden state.</p>
    <div class="stream-table">
      <div><span>Coordinate</span><span>Input</span><span>After attention</span><span>After experts</span></div>
      ${Array.from({ length: 4 }, (_, i) => `<button data-stream="${i}" aria-pressed="${r === i}"><strong>${two(i)}</strong><span>${signed(info.initial[i], 4)}</span><span>${signed(one(i), 4)}</span><span>${signed(twoUpdates(i), 4)}</span></button>`).join('')}
    </div>
    <p class="fine">Coordinate ${r} of the hidden state. Values after each update are reconstructed from rounded measurements.</p>
    <section class="sub-section"><h3>Coordinate ${r}</h3>
      <p>The attention result adds one scaled update. The combined expert output adds another.</p>
      <div class="formula">${signed(info.initial[r], 5)} + ${info.injectA[r].toFixed(4)} × (${signed(info.attnUpdate, 5)}) ≈ ${signed(one(r), 5)}<br>${signed(one(r), 5)} + ${info.injectM[r].toFixed(4)} × (${signed(info.moeUpdate, 5)}) ≈ ${signed(twoUpdates(r), 5)}</div>
    </section>
    <details><summary>How is the residual updated?</summary><p>Each block uses pre-normalization. The attention reads a normalized copy of the stream and its output is added back. The torus brain and the routed experts read a second normalized copy and their combined output is added back. The injection factors show the share of each update at the selected coordinate.</p></details>
    <div class="sub-actions">${go('vector', 'Explore the vector')}${go('matrices', 'Inspect weights')}</div>`,
  }
}
