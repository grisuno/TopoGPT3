import { clamp, N } from './model.js'

export const mix = (a, b, t) => a + (b - a) * t
export const ease = t => t * t * (3 - 2 * t)
export const windowed = (t, a, b) => ease(clamp((t - a) / (b - a), 0, 1))

// The complete decoder and the expanded block live in a single coordinate
// system. Moving the camera closer offsets the smaller world size of the
// subgraph. The two contacts of the opening sheet travel with its boundaries.
export const detailSize = 0.68
const first = -10.3
const last = 10.3
const offset = i => 0.136 * i + Math.floor(i / 4) * 0.092

export function arrangement(layer, solo = 0) {
  const before = layer - 1,
    after = N - layer
  const firstGap = 1.96 + (layer === 2 ? 1.64 : 0)
  const endGap = 1.96
  const left = first - firstGap - (before ? offset(before - 1) + 0.89 : 0)
  const right = last + endGap + (after ? offset(after - 1) + 0.89 : 0)
  const shift = -(left + right) * 0.5 * (1 - solo)
  const horizontal = mix(0.94, 1, solo)
  const x = v => (v + shift) * horizontal * detailSize
  return { x, horizontal, shift, before, after, left, right, firstGap, endGap }
}

function original(p) {
  const { x, y, z, w, h, d } = p
  return { x, y, z, w, h, d, opacity: 1 }
}
export function prepare(graph) {
  for (const node of graph.nodes) node.pose = original(node)
  for (const c of graph.cables) {
    c.pose = { a: [...c.a], b: [...c.b], c: [...c.c], d: [...c.d], gain: 1 }
    const dx = c.d[0] - c.a[0]
    c.startT = (c.b[0] - c.a[0]) / dx
    c.endT = (c.c[0] - c.d[0]) / dx
  }
  for (const dot of graph.dots) dot.pose = { p: [...dot.p], gain: 1 }
  graph.byId = new Map(graph.nodes.map(node => [node.id, node]))
  graph.revision = 0
  return graph
}

// Use local offsets on each face, including the incoming and outgoing
// connections of the original sheet. No endpoint is fixed in screen space.
function attach(point, node, pose, out) {
  out[0] = pose.x + ((point[0] - node.x) * pose.w) / node.w
  out[1] = pose.y + ((point[1] - node.y) * pose.h) / node.h
  out[2] = pose.z + ((point[2] - node.z) * pose.d) / node.d
}
function connect(graph, focus, expanded, gain, exposure = 1) {
  const outer = graph.mode === 'model'
  for (const w of graph.cables) {
    const { source, target, pose } = w
    const { a, b, c, d } = pose
    const start = source.exit || source.pose
    attach(w.a, source, start, a)
    attach(w.b, source, start, b)
    attach(w.c, target, target.pose, c)
    attach(w.d, target, target.pose, d)
    const dx = d[0] - a[0]
    b[0] = a[0] + w.startT * dx
    c[0] = d[0] + w.endT * dx
    const touches = source === focus || target === focus
    const short = source.layer && target.layer && target.layer % 4 !== 1
    pose.gain = outer ? exposure * mix(1, touches ? (short ? 3.8 : 0.59) : 0.19, expanded) : gain
  }
  for (const d of graph.dots) {
    const start = (d.side === 1 && d.owner.exit) || d.owner.pose
    attach(d.p, d.owner, start, d.pose.p)
    d.pose.gain = outer ? exposure * mix(1, d.owner === focus ? 0.48 : d.id ? 0.52 : 0.27, expanded) : gain
  }
  graph.revision++
}

// Open a single physical sheet into its operation meshes. The overview object
// remains mounted while it unfolds, including all 39 other decoder sheets.
export function arrange(model, detail, layer, open, solo) {
  const origin = model.byId.get('layer-' + layer)
  const plan = arrangement(layer, solo)
  const { x, firstGap, endGap, left, right, horizontal } = plan
  const inner = windowed(open, 0.035, 0.59)
  const expose = 1 - solo * windowed(open, 0.27, 0.94)
  const outerScale = 1 + solo * 0.23
  const vertical = detailSize * mix(1.14, 1, solo)
  const depth = detailSize * mix(1.06, 1, solo)

  for (const p of model.nodes) {
    const pose = p.pose
    p.exit = null
    let toX,
      toY = 0,
      toZ = 0,
      high,
      deep,
      wide,
      strength
    const here = p === origin
    if (here) {
      toX = first
      high = 4.55 * vertical
      deep = 1.7 * depth
      wide = 0.07 * horizontal * detailSize
      strength = 1 - windowed(open, 0.04, 0.48)
    } else if (p.layer) {
      const index = Math.abs(p.layer - layer) - 1
      const far = Math.min(1, index / 28)
      toX = p.layer < layer ? first - firstGap - offset(index) : last + endGap + offset(index)
      high = (p.dense ? 3.48 : 3.25) * (1 - 0.38 * far) * detailSize
      deep = (p.dense ? 1.02 : 0.88) * (1 - 0.3 * far) * detailSize
      wide = 0.039 * detailSize
      strength = (p.dense ? 0.79 : 0.71) * (1 - 0.38 * far) * expose
    } else {
      const leftSide = p.x < 0
      toX = leftSide ? left : right
      if (!p.cover) toX += leftSide ? -0.92 : 0.92
      high = p.h * 0.43 * detailSize
      deep = p.d * 0.35 * detailSize
      wide = p.w * 0.49 * detailSize
      strength = 0.65 * expose
    }
    if (!here) toX *= outerScale
    pose.x = mix(p.x, x(toX), open)
    pose.y = mix(p.y, toY, open)
    pose.z = mix(p.z, toZ, open)
    pose.h = mix(p.h, high, open)
    pose.d = mix(p.d, deep, open)
    pose.w = mix(p.w, wide, open)
    pose.opacity = here ? strength : mix(1, strength, open)
  }
  if (detail) {
    for (const p of detail.nodes) {
      const pose = p.pose
      // At rest all detail positions fit inside the selected face. A small
      // stagger gives the fan of experts time to separate as the gap opens.
      const fan = p.expert != null ? windowed(open, 0, 0.93) : open
      pose.x = mix(origin.x, x(p.x), open)
      pose.y = p.y * mix(0.68, vertical, fan)
      pose.z = p.z * mix(0.66, depth, fan)
      const boundary = p.id === 'mix' || p.id === 'collect'
      pose.h = mix(boundary ? origin.h : p.h * 0.68, p.h * vertical, open)
      pose.d = mix(boundary ? origin.d : p.d * 0.69, p.d * depth, open)
      pose.w = mix(boundary ? origin.w : 0.015, p.w * horizontal * detailSize, open)
      pose.opacity = inner
    }
    // Preserve both old contacts until the two sides have separated.
    origin.exit = detail.byId.get('collect').pose
    connect(detail, null, open, windowed(open, 0.09, 0.74))
    detail.visible = open > 0.004
  }
  connect(model, origin, open, 1, expose)
  model.visible = expose > 0.002 || open < 0.999
  model.focus = origin
  return plan
}

// Pick the closest projected spine among overlapping sheets. Ordinary
// front-surface ray casting hides three sheets in most groups of four.
export function pickSheet(nodes, screen, px, py, slop = 3) {
  let closest = null,
    score = Infinity
  for (const { layer, pose, id } of nodes) {
    if (!layer || pose.opacity < 0.04) continue
    const { x, y, z, h, d } = pose
    const mid = screen(x, y, z)
    const side = screen(x, y, z + d * 0.5)
    const top = screen(x, y + h * 0.5, z)
    const halfWidth = side.x - mid.x
    const vertical = mid.y - top.y
    const offset = px - mid.x
    if (Math.abs(offset) > Math.abs(halfWidth) + slop) continue
    const f = Math.abs(halfWidth) > 0.01 ? clamp(offset / halfWidth, -1, 1) : 0
    const centerY = mid.y + f * (side.y - mid.y)
    if (Math.abs(py - centerY) > Math.abs(vertical) + slop) continue
    const rank = Math.abs(offset)
    if (rank < score) {
      score = rank
      closest = id
    }
  }
  return closest
}

// Fit both outer stacks and the block. A modest arc in the camera motion
// moves toward the selected sheet before it fills the center of the stage.
export function fitScale(w, h, open, solo) {
  const narrow = w < 630
  const space = w - (narrow ? 40 : 80),
    available = h - (narrow ? 50 : 78)
  const full = Math.max(8, Math.min(space / 22.05, available / 9.06))
  const alone = Math.max(8, Math.min(space / 22.05, available / 9.95))
  const wide = Math.max(6, Math.min((w - (narrow ? 22 : 45)) / 30.2, available / 11.15))
  return mix(full, mix(wide, alone, solo) / detailSize, open)
}
