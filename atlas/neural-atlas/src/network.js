import { N, matrixCrop, clean, two, expertSamples, E, K, D, WIDTH, HEADS, KV_HEADS } from './model.js'

// The diagram uses the same scene description in WebGL and in the low-power
// fallback. Sheets are in the y-z plane, with information flowing along +x.
export const palette = {
  mint: '#46f5de',
  cyan: '#35d9ff',
  blue: '#508eff',
  indigo: '#8174ff',
  violet: '#b17aff',
  pink: '#e292ff',
  gold: '#ffc36b',
  amber: '#ff9e54',
}
const { mint, cyan, blue, indigo, violet, pink, gold } = palette

export function rgb(hex) {
  const n = parseInt(hex.slice(1), 16)
  return [n >> 16, (n >> 8) & 255, n & 255].map(c => c / 255)
}
function blend(a, b, f) {
  const A = rgb(a),
    B = rgb(b)
  return (
    '#' +
    A.map((n, i) =>
      Math.round(255 * (n + f * (B[i] - n)))
        .toString(16)
        .padStart(2, '0'),
    ).join('')
  )
}
function randomSeed(seed) {
  return () => {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0
    return seed / 4294967296
  }
}

// The hue of a decoder sheet shows its type. The shade shows its depth.
export const kinds = {
  spectral: { name: 'Spectral layers', from: cyan, to: '#c984ff' },
}
export function layerTint(n) {
  return blend(kinds.spectral.from, kinds.spectral.to, N > 1 ? (n - 1) / (N - 1) : 0)
}

export function makeNetwork(mode, layer = 1) {
  const rand = randomSeed(3495)
  const between = (a, b) => a + (b - a) * rand()
  const plates = [],
    cables = [],
    labels = [],
    dots = [],
    nodes = []
  function plate(id, x, y, z, h, d, color, opts = {}) {
    const p = { id, x, y, z, h, d, color, w: 0.07, cols: 20, rows: 36, opacity: 1, ...opts }
    plates.push(p)
    nodes.push(p)
    return p
  }
  function label(target, title, subtitle, side, opts = {}) {
    labels.push({ target, title, subtitle, side, color: target.color, ...opts })
  }
  function bead(owner, p, color, radius, intensity = 1, id = null, side = 0) {
    dots.push({ owner, p, color, radius, intensity, id, side })
  }
  function endPoint(sheet, sign, fy, fz) {
    return [sheet.x + sign * sheet.w * 0.45, sheet.y + fy * sheet.h, sheet.z + fz * sheet.d]
  }
  function wire(source, target, a, b, c, d, from, to, alpha, speed, t0, t1, spark = true) {
    cables.push({ source, target, a, b, c, d, from, to, alpha, speed, phase: rand(), t0, t1, spark })
  }
  // Lines are representative channels. Both endpoints are sampled on their
  // own matrix face. A few strands follow the same row for a sense of depth.
  function bundle(a, b, count, options = {}) {
    const {
      alpha = 0.23,
      spread = 0.22,
      cross = 0.4,
      from = a.color,
      to = b.color,
      t0 = a.t,
      t1 = b.t,
      hot = 0.17,
      spark = 0.37,
      direct = false,
    } = options
    const dx = b.x - a.x
    for (let i = 0; i < count; i++) {
      const fy = between(-0.49, 0.49),
        fz = between(-0.49, 0.49)
      const sway = between(-1, 1) * spread,
        roll = between(-1, 1) * spread
      const y2 = rand() < cross ? between(-0.49, 0.49) : fy
      const z2 = rand() < cross ? between(-0.49, 0.49) : fz
      const u = endPoint(a, 1, fy, fz),
        v = endPoint(b, -1, y2, z2)
      const dist = direct ? 0.33 : between(0.28, 0.62)
      const p = [u[0] + dist * dx, u[1] + sway, u[2] + roll]
      const q = [v[0] - dist * dx, v[1] + sway, v[2] + roll]
      const flares = rand() < hot
      const power = alpha * (flares ? between(1.3, 2.6) : between(0.18, 0.88))
      wire(a, b, u, p, q, v, from, to, power, between(0.16, 0.38), t0, t1, rand() < spark)
      if (flares) {
        bead(a, u, from, between(1.0, 2.55), 0.9, null, 1)
        bead(b, v, to, between(1.0, 2.55), 0.9, null, -1)
      }
    }
  }
  function bypass(a, b, top, n, color, height) {
    for (let i = 0; i < n; i++) {
      const z = (i - (n - 1) / 2) * 0.28
      const y = top * height
      const start = endPoint(a, 1, top * 0.43, 0)
      const end = endPoint(b, -1, top * 0.43, 0)
      start[2] += z
      end[2] += z
      const dx = (b.x - a.x) * 0.21
      wire(
        a,
        b,
        start,
        [a.x + dx, y, z],
        [b.x - dx, y, z],
        end,
        color,
        b.color,
        0.34,
        0.11 + i * 0.03,
        a.t,
        b.t,
      )
    }
  }
  function token(id, x, color, t) {
    const node = { id, x, y: 0, z: 0, d: 0.22, h: 0.25, w: 0.03, color, t }
    nodes.push(node)
    bead(node, [x, 0, 0], color, 44, 0.36)
    bead(node, [x, 0, 0], color, 18, 0.55)
    bead(node, [x, 0, 0], color, 9.2, 1.7, id)
    bead(node, [x, 0, 0], '#ffffff', 5.2, 1.5)
    for (let i = 0; i < 52; i++) {
      const r = between(0.1, 0.55),
        a = rand() * Math.PI * 2
      bead(
        node,
        [x + between(-0.16, 0.16), r * Math.cos(a), r * Math.sin(a)],
        color,
        between(0.6, 1.9),
        between(0.24, 0.86),
      )
    }
    return node
  }

  if (mode === 'model') {
    const start = token('token', -11.3, mint, -0.05)
    const embed = plate('embed', -8.35, 0, 0, 4.65, 2.62, mint, {
      w: 0.18,
      cols: 32,
      rows: 64,
      t: 0.02,
      src: 'embed',
      cover: true,
    })
    const output = plate('output', 8.35, 0, 0, 4.65, 2.62, gold, {
      w: 0.18,
      cols: 32,
      rows: 64,
      t: 0.98,
      src: 'output',
      cover: true,
    })
    const end = token('next', 11.3, gold, 1.05)
    const layers = []
    const gap = 6.1 / Math.max(1, N - 1)
    for (let i = 0; i < N; i++) {
      const x = (i - (N - 1) / 2) * gap
      const color = layerTint(i + 1)
      const face = plate('layer-' + (i + 1), x, 0, 0, 5.76, 2.39, color, {
        cols: 32,
        rows: 64,
        w: 0.035,
        opacity: 0.97,
        layer: i + 1,
        t: N > 1 ? 0.08 + (i / (N - 1)) * 0.84 : 0.5,
        dense: true,
        src: 'layer',
      })
      layers.push(face)
    }
    bundle(start, embed, 152, { alpha: 0.27, spread: 0.28, cross: 0.9 })
    bundle(embed, layers[0], 262, { alpha: 0.21, from: mint, to: cyan, spread: 0.46, cross: 0.62 })
    for (let i = 0; i < N - 1; i++) {
      bundle(layers[i], layers[i + 1], 40, {
        alpha: 0.2,
        cross: 0.22,
        direct: true,
        spread: 0.12,
        hot: 0.16,
        spark: 0.16,
      })
    }
    bundle(layers[N - 1], output, 262, { alpha: 0.23, from: pink, to: gold, spread: 0.44, cross: 0.62 })
    bundle(output, end, 152, { alpha: 0.27, spread: 0.28, cross: 0.9 })
    label(start, 'Input', '', -1, { token: 'input', length: 40 })
    label(embed, 'Embedding', '', 1, { length: 40 })
    const mid = layers[Math.floor(N / 2)]
    label(mid, 'Decoder', '× ' + N, 1, { length: 43, color: '#a999ff', id: 'stack', x: 0 })
    label(output, 'LM head', '', 1, { length: 42 })
    label(layers[Math.min(1, N - 1)], kinds.spectral.name, '× ' + N, -1, { length: 34 })
    label(end, 'Next token', '', -1, { token: 'output', length: 40 })
  } else {
    const inMix = plate('mix', -10.3, 0, 0, 4.55, 1.7, mint, {
      t: 0,
      src: 'norm1.weight',
    })
    const projections = []
    const kindsName = ['q_proj', 'k_proj', 'v_proj']
    const heights = [2.23, 0, -2.23]
    for (const [i, kind] of kindsName.entries()) {
      const p = plate('projection-' + i, -7.26, heights[i], 0, 1.64, 2.2, cyan, {
        rows: 14,
        t: 0.17,
        src: 'attn.' + kind,
      })
      projections.push(p)
      bundle(inMix, p, 62, { spread: 0.22, alpha: 0.25 })
    }
    const attn = plate('memory', -4.15, 0, 0, 5.5, 2.13, blue, { t: 0.32, src: 'attention' })
    const attnExit = plate('attnOut', -2.02, 0, 0, 4.9, 1.86, indigo, {
      t: 0.41,
      src: 'attn.o_proj',
    })
    projections.forEach(p => bundle(p, attn, 55, { alpha: 0.26 }))
    bundle(attn, attnExit, 130, { cross: 0.29, alpha: 0.22 })
    const mix = plate('moeMix', 0.33, 0, 0, 4.92, 1.7, indigo, { t: 0.51, src: 'norm2.weight' })
    const gate = plate('router', 2.75, 0, 0, 4.5, 2.98, violet, {
      t: 0.64,
      src: 'router',
      rows: 16,
      cols: 16,
    })
    bundle(attnExit, mix, 98, { alpha: 0.3, cross: 0.52 })
    bundle(mix, gate, 98, { alpha: 0.25, cross: 0.42 })
    const collect = plate('collect', 10.3, 0, 0, 4.7, 1.9, gold, { t: 1, src: 'outputMix' })
    const experts = []
    const bank = E + 1
    for (let i = 0; i < bank; i++) {
      const shared = i === E
      const col = i % 2,
        row = Math.floor(i / 2)
      const x = shared ? 6.67 : col ? 7.69 : 5.7
      const y = shared ? -3.31 : (1.35 - row) * 1.9
      const z = shared ? 0 : col ? -0.38 : 0.38
      const color = shared ? gold : blend(violet, pink, E > 1 ? i / (E - 1) : 0)
      const id = shared ? 'shared' : 'expert-' + i
      const pre = shared ? 'topo_brain.shared_expert.readout.' : 'topo_brain.experts.'
      const keys = shared ? ['0', '2'] : ['gate_proj', 'up_proj', 'down_proj']
      const sheets = keys.map((key, j) =>
        plate(id, x + (j - 1) * 0.27, y, z, 1.04, 1.37, color, {
          expert: i,
          rows: 9,
          cols: 9,
          opacity: j === keys.length - 1 ? 1 : 0.73,
          t: 0.74 + 0.06 * j,
          src: pre + key,
        }),
      )
      const source = shared ? mix : gate
      experts.push(sheets[1] ?? sheets[0])
      for (const input of sheets.slice(0, 2)) {
        bundle(source, input, 11, { alpha: 0.25, spread: 0.17 })
        if (sheets[2]) bundle(input, sheets[2], 6, { alpha: 0.27 })
      }
      bundle(sheets.at(-1), collect, 21, { alpha: 0.24 })
    }
    bypass(inMix, mix, -1, 4, cyan, 4.7)
    bypass(mix, collect, 1, 4, violet, 4.85)
    label(inMix, 'Pre-attention norm', '', -1, { length: 43 })
    label(projections[0], 'Q · K · V', '', 1)
    label(attn, 'Sliding window', '', -1, { length: 62 })
    label(attnExit, 'Projection', '', 1)
    label(mix, 'Pre-brain norm', '', -1)
    label(gate, 'Router', '', 1)
    label(experts[0], 'Experts', '× ' + E, 1, { x: 6.55, length: 67 })
    label(experts[E], 'Shared torus', '', -1)
    label(collect, 'Merge', '', -1)
  }
  return { nodes, plates, cables, labels, dots, mode, layer }
}

export function titleFor(id, pass, layer) {
  if (id.startsWith('layer-')) return 'Layer ' + two(+id.slice(6)) + ' · Spectral layer'
  if (id.startsWith('expert-')) return 'Expert ' + pass.layers[layer - 1].ids[+id.slice(7)]
  return {
    token: 'Input token · ' + clean(pass.text),
    next: 'Top prediction · ' + clean(pass.choices[0][1]),
    stack: 'Explore the decoder',
    embed: 'Token embedding',
    output: 'Language model head',
    mix: 'Pre-attention norm',
    'projection-0': 'Query projection',
    'projection-1': 'Key projection',
    'projection-2': 'Value projection',
    memory: 'Sliding-window attention',
    attnOut: 'Attention output',
    moeMix: 'Pre-brain norm',
    router: 'Gravity router',
    shared: 'Shared torus expert',
    collect: 'Weighted sum',
  }[id]
}

export function surfaceData(p, pass, layer) {
  const info = pass.layers[(p.layer ?? layer) - 1]
  if (p.expert != null) {
    const samples = expertSamples(info, p.expert)
    return p.src.endsWith('down_proj') || p.src.endsWith('readout.2')
      ? samples.down
      : p.src.endsWith('up_proj') || p.src.endsWith('readout.0')
        ? samples.up
        : samples.gate
  }
  switch (p.src) {
    case 'embed':
      return pass.embed
    case 'ple':
      return pass.ple
    case 'output':
      return pass.output
    case 'layer':
      return p.expertInput ? info.moe : info.attention
    case 'attention':
      return info.memory
    case 'outputMix':
      return layer === N ? pass.output : pass.layers[layer].attention
    case 'moe':
      return info.moe
    case 'router':
      return info.router
    default:
      return matrixCrop(p.src, layer)?.values ?? pass.embed
  }
}
