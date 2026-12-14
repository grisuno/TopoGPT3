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
const { mint, cyan, blue, indigo, violet, pink, gold, amber } = palette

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

// RoPE is parameter-free: this texture is the cosine/sine rotation pattern,
// not a weight crop.
function ropePattern(p) {
  const rows = p.rows ?? 36,
    cols = p.cols ?? 20
  const out = new Float32Array(rows * cols)
  for (let r = 0; r < rows; r++)
    for (let c = 0; c < cols; c++) {
      const theta = ((c + 0.5) / cols) * Math.PI
      out[r * cols + c] = Math.cos(((r + 0.5) / rows) * Math.PI * 2 + theta)
    }
  return out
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
    // One TopoGPT2Layer, in execution order:
    //   x + attn(norm1(x)); x + brain(norm2(x))
    //   brain = shared torus expert + top-2 routed SwiGLU experts
    const inMix = plate('mix', -10.3, 0, 0, 4.55, 1.7, mint, { t: 0, src: 'residual' })
    const norm1 = plate('norm1', -8.55, 0, 0, 3.85, 1.45, mint, {
      t: 0.07,
      src: 'norm1.weight',
    })
    const projections = []
    const kindsName = ['q_proj', 'k_proj', 'v_proj']
    const heights = [1.8, 0, -1.8]
    for (const [i, kind] of kindsName.entries()) {
      const p = plate('projection-' + i, -6.55, heights[i], i === 1 ? -0.12 : 0.15, 1.3, 1.45, cyan, {
        rows: 14,
        t: 0.13 + 0.01 * i,
        src: 'attn.' + kind,
      })
      projections.push(p)
      bundle(norm1, p, 40, { spread: 0.2, alpha: 0.25 })
    }
    const rope = plate('rope', -4.9, 0.95, 0, 1.8, 1.15, indigo, { t: 0.2, src: 'rope' })
    bundle(projections[0], rope, 28, { alpha: 0.26 })
    bundle(projections[1], rope, 28, { alpha: 0.26 })
    const attn = plate('memory', -3.15, 0, 0, 5.0, 2.05, blue, { t: 0.28, src: 'attention' })
    bundle(rope, attn, 50, { alpha: 0.26 })
    bundle(projections[2], attn, 40, { alpha: 0.26 })
    const attnExit = plate('attnOut', -1.3, 0, 0, 4.0, 1.75, indigo, {
      t: 0.38,
      src: 'attn.o_proj',
    })
    bundle(attn, attnExit, 120, { cross: 0.29, alpha: 0.22 })
    const add1 = plate('add1', 0.45, 0, 0, 3.75, 1.35, violet, { t: 0.45, src: 'residual-add' })
    bundle(attnExit, add1, 90, { alpha: 0.28 })
    const mix = plate('moeMix', 2.05, 0, 0, 3.75, 1.45, violet, { t: 0.52, src: 'norm2.weight' })
    bundle(add1, mix, 90, { alpha: 0.3, cross: 0.52 })
    const gate = plate('router', 3.75, 2.3, -0.2, 2.0, 1.7, violet, {
      t: 0.6,
      src: 'router',
      rows: 16,
      cols: 16,
    })
    bundle(mix, gate, 40, { alpha: 0.25, cross: 0.42 })

    // Shared expert: SpectralAutoencoder -> torus angles -> node assignment
    // -> torus spectral layers -> quaternion message passing -> readout.
    const spectral = plate('spectralEnc', 3.45, -2.1, 0.22, 1.7, 1.3, gold, {
      t: 0.58,
      src: 'topo_brain.shared_expert.spectral_ae.enc_proj',
    })
    const angles = plate('torusProj', 4.75, -2.7, -0.16, 1.55, 1.25, gold, {
      t: 0.64,
      src: 'topo_brain.shared_expert.torus_proj.2',
    })
    const assign = plate('assign', 6.0, -3.2, 0.2, 1.45, 1.25, amber, {
      t: 0.7,
      src: 'topo_brain.shared_expert.node_embed',
    })
    const torus = plate('torusGrid', 7.15, -3.65, -0.12, 1.45, 1.25, amber, {
      t: 0.76,
      src: 'topo_brain.shared_expert.spectral_ae.torus_spectral.0',
    })
    const message = plate('message', 8.25, -3.1, 0.16, 1.45, 1.25, pink, {
      t: 0.82,
      src: 'topo_brain.shared_expert.node_net',
    })
    const pool = plate('pool', 9.1, -2.15, -0.1, 1.6, 1.35, pink, {
      t: 0.88,
      src: 'topo_brain.shared_expert.readout.0',
    })
    bundle(mix, spectral, 40, { alpha: 0.25 })
    bundle(spectral, angles, 24, { alpha: 0.27 })
    bundle(angles, assign, 20, { alpha: 0.27 })
    bundle(assign, torus, 20, { alpha: 0.27 })
    bundle(torus, message, 20, { alpha: 0.27 })
    bundle(message, pool, 20, { alpha: 0.27 })

    // Routed experts: four SwiGLU blocks, top-2 selected by the router.
    const merge = plate('merge', 9.5, 0, 0, 3.8, 1.45, gold, { t: 0.92, src: 'moe' })
    bundle(pool, merge, 35, { alpha: 0.24 })
    bundle(gate, merge, 22, { alpha: 0.16 })
    const experts = []
    for (let i = 0; i < E; i++) {
      const col = i % 2,
        row = Math.floor(i / 2)
      const x = 5.35 + i * 0.92
      const y = 3.5 + (col ? 0.1 : -0.1)
      const z = col ? -0.32 : 0.32
      const color = blend(violet, pink, E > 1 ? i / (E - 1) : 0)
      const keys = ['gate_proj', 'up_proj', 'down_proj']
      const sheets = keys.map((key, j) =>
        plate('expert-' + i, x + (j - 1) * 0.24, y, z + (j - 1) * 0.06, 0.92, 1.12, color, {
          expert: i,
          rows: 9,
          cols: 9,
          opacity: j === 2 ? 1 : 0.73,
          t: 0.68 + 0.05 * j,
          src: 'topo_brain.experts.' + key,
        }),
      )
      experts.push(sheets[1])
      for (const input of sheets.slice(0, 2)) {
        bundle(mix, input, 12, { alpha: 0.23, spread: 0.17 })
        bundle(gate, input, 6, { alpha: 0.12, spread: 0.2 })
      }
      bundle(sheets[0], sheets[2], 7, { alpha: 0.26 })
      bundle(sheets[1], sheets[2], 7, { alpha: 0.26 })
      bundle(sheets[2], merge, 20, { alpha: 0.24 })
    }
    const out = plate('collect', 10.3, 0, 0, 4.55, 1.7, gold, { t: 1, src: 'outputMix' })
    bundle(merge, out, 90, { alpha: 0.3 })
    // Exactly one residual stream: skip connections around each sub-block.
    bypass(inMix, add1, -1, 2, mint, 4.15)
    bypass(add1, out, -1, 2, violet, 4.75)

    label(norm1, 'RMSNorm 1', '', -1, { length: 34 })
    label(projections[0], 'Q · K · V', HEADS + ' · ' + KV_HEADS + ' · ' + KV_HEADS, 1, { length: 40 })
    label(rope, 'RoPE', '', 1, { length: 32 })
    label(attn, 'Sliding window', 'W = 128', -1, { length: 60 })
    label(attnExit, 'o_proj', '', 1, { length: 32 })
    label(add1, 'Residual add', '', -1, { length: 36 })
    label(mix, 'RMSNorm 2', '', 1, { length: 34 })
    label(gate, 'Router', 'top-2', 1, { length: 34 })
    label(experts[0], 'Experts', '× ' + E, 1, { x: 8, length: 52 })
    label(spectral, 'Spectral AE', '256→128', -1, { x: 2.9, length: 40 })
    label(pool, 'Torus readout', '256→512→256', -1, { x: 9.6, length: 44 })
    label(merge, 'Shared + routed', '', -1, { length: 40 })
    label(out, 'Residual out', '', 1, { length: 34 })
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
    mix: 'Residual stream',
    norm1: 'Pre-attention norm',
    'projection-0': 'Query projection',
    'projection-1': 'Key projection',
    'projection-2': 'Value projection',
    rope: 'Rotary position encoding',
    memory: 'Sliding-window attention',
    attnOut: 'Attention output',
    add1: 'Residual add',
    moeMix: 'Pre-brain norm',
    router: 'Expert router',
    spectralEnc: 'Spectral encoder',
    torusProj: 'Torus angles',
    assign: 'Node assignment',
    torusGrid: 'Torus spectral layers',
    message: 'Message passing',
    pool: 'Torus readout',
    merge: 'Expert merge',
    collect: 'Residual output',
  }[id]
}

export function surfaceData(p, pass, layer) {
  const info = pass.layers[(p.layer ?? layer) - 1]
  if (p.expert != null) {
    const samples = expertSamples(info, p.expert)
    return p.src.endsWith('down_proj') ? samples.down : p.src.endsWith('up_proj') ? samples.up : samples.gate
  }
  switch (p.src) {
    case 'embed':
      return pass.embed
    case 'output':
      return pass.output
    case 'layer':
      return p.expertInput ? info.moe : info.attention
    case 'residual':
      return pass.embed
    case 'residual-add':
      return info.attention
    case 'rope':
      return ropePattern(p)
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
