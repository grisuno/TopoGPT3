import { inflateSync } from 'fflate'
import config from '../data/config.json' with { type: 'json' }
import shapes from '../data/shapes.json' with { type: 'json' }
import crops from '../data/crops.json' with { type: 'json' }
import fox from '../data/fox.json' with { type: 'json' }
import sky from '../data/sky.json' with { type: 'json' }
import france from '../data/france.json' with { type: 'json' }
import network from '../data/network.json' with { type: 'json' }

export const model = config.text_config
export const examples = { fox, sky, france, network }
export const D = model.hidden_size
export const N = model.num_hidden_layers
export const VOCAB = model.vocab_size
export const E = model.num_experts
export const K = model.num_experts_per_tok
export const WIDTH = model.moe_intermediate_size
export const HEADS = model.num_attention_heads
export const KV_HEADS = model.num_key_value_heads
export const HEAD_DIM = model.head_dim
export const SHARED = model.shared_expert_intermediate_size
export const NAMES = {
  fox: 'Familiar phrase',
  sky: 'Completion',
  france: 'World capitals',
  network: 'Neural networks',
  custom: 'Local recording',
}
export const sparse = () => true
export const layerName = () => 'Spectral layer'
export const num = n => n.toLocaleString('en-US')
export const short = (n, precision = 2) => {
  for (const [d, unit] of [
    [1e9, 'B'],
    [1e6, 'M'],
    [1e3, 'K'],
  ]) {
    if (Math.abs(n) >= d) return +(n / d).toFixed(precision) + unit
  }
  return String(n)
}
export function bytes(n) {
  const unit = Math.max(0, Math.min(3, Math.floor(Math.log10(n || 1) / 3)))
  return +(n / 1000 ** unit).toFixed(2) + ' ' + ['B', 'kB', 'MB', 'GB'][unit]
}
export const two = n => String(n).padStart(2, '0')
export const pct = n =>
  n > 0 && n < 0.001 ? '<0.1%' : n < 1 && n > 0.9995 ? '>99.9%' : (n * 100).toFixed(1) + '%'
export const clean = t => t.replaceAll('\n', '↵').trim() || '␣'
export const parts = t => t.replaceAll(' ', '␣').replaceAll('\n', '↵')
export const esc = txt =>
  String(txt)
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;')
export const clamp = (x, lo, hi) => Math.max(lo, Math.min(hi, x))

// Decode on demand. Unopened examples stay in the HTML as base64 data.
const cache = new Map()
function binary(key) {
  if (!cache.has(key)) {
    const text = document.getElementById('bin-' + key).textContent
    const bytes = Uint8Array.fromBase64 ? Uint8Array.fromBase64(text) : decodeBase64(text)
    cache.set(key, unpack(bytes))
  }
  return cache.get(key)
}
function decodeBase64(text) {
  const bytes = atob(text)
  const array = new Uint8Array(bytes.length)
  for (let i = 0; i < bytes.length; i++) array[i] = bytes.charCodeAt(i)
  return array
}
export function unpack(bytes) {
  const planar = inflateSync(bytes)
  const raw = new Uint8Array(planar.length)
  for (let i = 0; i < raw.length / 2; i++) {
    raw[2 * i] = planar[i]
    raw[2 * i + 1] = planar[i + raw.length / 2]
  }
  return decodeHalf(raw)
}
export function decodeHalf(bytes) {
  const halves = new Uint16Array(bytes.buffer, bytes.byteOffset, bytes.byteLength / 2)
  const values = new Float32Array(halves.length)
  const lut = new Float32Array(65536)
  for (let i = 0; i < lut.length; ++i) {
    const e = (i >> 10) & 31,
      f = i & 1023
    const m = !e ? f * 2 ** -24 : e === 31 ? (f ? NaN : Infinity) : (1 + f / 1024) * 2 ** (e - 15)
    lut[i] = i & 32768 ? -m : m
  }
  for (let i = 0; i < halves.length; ++i) values[i] = lut[halves[i]]
  return values
}

export function readPass(key, index, values = binary(key), source = examples[key]) {
  const step = source.steps[index]
  let offset = step.offset
  const next = n => values.subarray(offset, (offset += n))
  const embed = next(D)
  const layers = Array.from({ length: N }, (_, l) => ({
    attention: next(D),
    moe: next(D),
    injectA: next(4),
    injectM: next(4),
    shared: next(1)[0],
    ids: next(K),
    scores: next(K),
    router: next(E),
    memory: next(HEADS * (index + 1)),
    samples: next((K + 1) * 3 * 8),
    initial: next(4),
    attnUpdate: next(1)[0],
    moeUpdate: next(1)[0],
  }))
  const output = next(D),
    ple = next(D),
    winningRow = next(D)
  const end = source.steps[index + 1]?.offset ?? values.length
  if (offset !== end) throw new Error('Invalid recording length for ' + key)
  return { ...step, index, embed, layers, output, ple, winningRow }
}

export function expertSamples(info, rank) {
  const offset = rank === K ? 0 : 24 * (rank + 1)
  const part = i => info.samples.subarray(offset + i, offset + i + 8)
  return { gate: part(0), up: part(8), down: part(16) }
}

export const projectionKeys = layer => ({
  query: 'attn.q_proj',
  router: 'topo_brain.router',
  shared: 'topo_brain.shared_expert.torus_proj.2',
})

export function matrixCrop(key, layer, data = binary('crops')) {
  const location = crops[key] ?? crops['layers.' + (layer - 1) + '.' + key]
  if (!location) return null
  const [i, rows, cols] = location
  return { rows, cols, values: data.subarray(i, i + rows * cols) }
}

// A recording holds both inputs in every layer. The boundary stages represent
// the embedding and final learned mix, so a pass has 82 inspectable positions.
export const STAGES = 2 * N + 2
export const FINAL = STAGES - 1
export const A = layer => 2 * layer - 1
export const M = layer => 2 * layer
export const maxTick = example => example.steps.length * STAGES - 1
export function position(tick, example) {
  const bounded = clamp(tick, 0, maxTick(example))
  const index = Math.floor(bounded / STAGES)
  const stage = Math.floor(bounded % STAGES)
  const layer = clamp(Math.ceil(stage / 2), 1, N)
  const kind = stage === 0 ? 'embed' : stage === FINAL ? 'output' : stage % 2 ? 'attention' : 'moe'
  return { index, stage, layer, kind, fraction: Math.min(1, (bounded % STAGES) / FINAL) }
}
export function advance(tick, example, unit, dir) {
  const { index, stage, layer } = position(tick, example)
  let target = Math.floor(tick) + dir
  if (unit === 'token') {
    target = (index + dir) * STAGES
    if (index === 0 && dir < 0) target = 0
  }
  if (unit === 'word') {
    // Match the visible, space-delimited words in the English recordings.
    // Punctuation stays on its word and the prompt is always a separate stop.
    const stops = example.steps.flatMap((s, i) => {
      const next = example.steps[i + 1]
      return !next || i + 1 === example.count || /^\s/u.test(next.text) || /\s$/u.test(s.text) ? [i] : []
    })
    const to = dir > 0 ? stops.find(i => i > index) : stops.reverse().find(i => i < index)
    if (to == null) return dir > 0 ? maxTick(example) : 0
    target = to * STAGES
  }
  if (unit === 'layer') {
    let jump
    if (dir > 0) jump = stage === 0 ? A(1) : stage === FINAL ? STAGES : A(layer + 1)
    else jump = stage === 0 ? -1 : stage === FINAL ? A(N) : layer === 1 ? 0 : A(layer - 1)
    target = index * STAGES + jump
  }
  return clamp(target, 0, maxTick(example))
}
export function vectorFor(pass, stage) {
  if (stage === 0) return pass.embed
  if (stage === FINAL) return pass.output
  const layer = pass.layers[Math.floor((stage - 1) / 2)]
  return stage % 2 ? layer.attention : layer.moe
}
export function stageName(stage) {
  if (!stage) return 'Token embedding'
  if (stage === FINAL) return 'Final readout'
  return (
    'L' + two(Math.ceil(stage / 2)) + ' · ' + (stage % 2 ? layerName(Math.ceil(stage / 2)) : 'Expert input')
  )
}
export const product = dims => dims.reduce((a, b) => a * b, 1)
export const sum = nums => nums.reduce((a, b) => a + b, 0)
export const count = (group, prefix = '') =>
  sum(Object.entries(shapes[group]).map(([key, dims]) => (key.startsWith(prefix) ? product(dims) : 0)))
export const stats = (() => {
  const counts = shapes.counts
  const expert = counts.expert
  const routed = N * E * expert
  const router = counts.router_per_layer
  const routers = N * router
  const shared = N * counts.shared_per_layer
  const norms = N * counts.norm_per_layer + counts.final_norm
  const attention = N * counts.attention_per_layer
  const tokens = counts.embed
  const memory = counts.memory
  const core = routed + shared + routers + norms + attention + tokens + memory
  const total = core
  const routedUsed = N * K * expert
  return {
    expert,
    routed,
    routedUsed,
    shared,
    routers,
    norms,
    attention,
    tokens,
    memory,
    core,
    total,
    delta: 0,
    sparse: attention,
    mixers: 0,
    ple: 0,
    vision: 0,
    tables: 0,
    linearLayers: 0,
  }
})()
export { shapes }

// Portable custom recordings are plain JSON plus a bounded, uncompressed FP16
// array. Reject malformed dimensions and unsafe metadata before replacing the
// previous recording. No imported field is ever interpreted as code.
export function installRecording(data) {
  const invalid = () => {
    throw new Error('Choose a compatible Neural Atlas recording.')
  }
  const integer = (x, max) => Number.isInteger(x) && x >= 0 && x < max
  const string = (s, max) => typeof s === 'string' && s.length <= max
  const sized = (a, n) => Array.isArray(a) && a.length === n
  if (
    data?.format !== 'qwen-atlas-v1' ||
    !string(data.prompt, 640) ||
    !integer(data.count, 33) ||
    data.count < 1 ||
    !Array.isArray(data.steps) ||
    data.steps.length < data.count ||
    data.steps.length > data.count + 16 ||
    !string(data.values, 30e6)
  )
    invalid()
  let expected = 0
  const steps = data.steps.map((s, i) => {
    if (
      !s ||
      !integer(s.id, VOCAB) ||
      !string(s.text, 512) ||
      !sized(s.choices, 10) ||
      !sized(s.rows, 16) ||
      !s.rows.every(x => integer(x, 10001000)) ||
      !sized(s.partition, 4) ||
      !s.partition.every(x => Number.isFinite(x) && x >= 1 && x <= VOCAB) ||
      s.offset !== expected
    )
      invalid()
    for (const choice of s.choices) {
      if (
        !sized(choice, 4) ||
        !integer(choice[0], VOCAB) ||
        !string(choice[1], 512) ||
        !Number.isFinite(choice[2]) ||
        choice[2] < 0 ||
        choice[2] > 1 ||
        !Number.isFinite(choice[3])
      )
        invalid()
    }
    if (i >= data.count && s.id !== data.steps[i - 1].choices[0][0]) invalid()
    expected += 4 * D + N * (2 * D + 8 + 1 + K * 2 + E + (K + 1) * 24 + 6) + 30 * 64 + 10 * 16 * (i + 1)
    return {
      id: s.id,
      text: s.text,
      choices: s.choices,
      rows: s.rows,
      partition: s.partition,
      offset: s.offset,
    }
  })
  if (data.values.length !== 4 * Math.ceil((expected * 2) / 3)) invalid()
  let bytes
  try {
    bytes = decodeBase64(data.values)
  } catch {
    invalid()
  }
  if (bytes.length !== 2 * expected) invalid()
  const values = decodeHalf(bytes)
  if (!values.every(Number.isFinite)) invalid()
  const recording = {
    format: data.format,
    prompt: data.prompt,
    count: data.count,
    steps,
    values: data.values,
  }
  for (let i = 0; i < steps.length; i++) {
    const pass = readPass('custom', i, values, recording)
    for (const l of pass.layers) {
      if (
        !l.ids.every(n => integer(n, E)) ||
        new Set(l.ids).size !== K ||
        !l.scores.every(n => n >= 0 && n <= 1) ||
        Math.abs(sum(l.scores) - 1) > 0.003 ||
        !l.memory.every(n => n >= 0 && n <= 1) ||
        l.shared < 0 ||
        l.shared > 1
      )
        invalid()
    }
  }
  examples.custom = recording
  cache.set('custom', values)
}
