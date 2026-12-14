import * as THREE from 'three'
import * as shaders from './shaders.js'
import { clamp } from './model.js'
import { rgb, surfaceData } from './network.js'

const uniform = value => ({ value })
const shared = { transparent: true, blending: THREE.AdditiveBlending, depthWrite: false }
const makeShader = (vertexShader, fragmentShader, uniforms, settings = {}) =>
  new THREE.ShaderMaterial({ vertexShader, fragmentShader, uniforms, ...settings })

function geometry(fields) {
  const g = new THREE.BufferGeometry()
  for (const [name, [data, n]] of Object.entries(fields)) {
    g.setAttribute(name, new THREE.Float32BufferAttribute(data, n))
  }
  return g
}

export function curve(c, t) {
  const u = 1 - t
  return c.a.map((x, i) => u ** 3 * x + 3 * u * u * t * c.b[i] + 3 * u * t * t * c.c[i] + t ** 3 * c.d[i])
}
function makeWires(graph, uniforms) {
  const vertices = [],
    colors = [],
    moments = []
  const add = (c, t, p, from, to) => {
    vertices.push(...p)
    for (let j = 0; j < 3; j++) colors.push(from[j] * (1 - t) + to[j] * t)
    colors.push(c.alpha)
    moments.push(c.t0 * (1 - t) + c.t1 * t)
  }
  for (const c of graph.cables) {
    const start = rgb(c.from),
      end = rgb(c.to)
    const n = Math.abs(c.d[0] - c.a[0]) > 0.7 ? 22 : 5
    let prev = c.a
    for (let i = 1; i <= n; i++) {
      const next = curve(c, i / n)
      add(c, (i - 1) / n, prev, start, end)
      add(c, i / n, next, start, end)
      prev = next
    }
  }
  const g = geometry({ position: [vertices, 3], color: [colors, 4], moment: [moments, 1] })
  const m = makeShader(shaders.wireVertex, shaders.wireFragment, uniforms, shared)
  const wires = new THREE.LineSegments(g, m)
  wires.renderOrder = 1
  wires.frustumCulled = false
  return wires
}

function makeLights(graph, uniforms) {
  const vertices = [],
    colors = [],
    ends = [],
    first = [],
    second = [],
    final = [],
    params = [],
    range = []
  for (const c of graph.cables) {
    if (!c.spark) continue
    const radius = 1.6 + ((c.phase * 97.56) % 1) * 2.8
    for (const halo of [0, 1]) {
      vertices.push(...c.a)
      first.push(...c.b)
      second.push(...c.c)
      ends.push(...c.d)
      final.push(...rgb(c.to))
      colors.push(...rgb(c.from), (0.68 + 1.8 * c.alpha) * (halo ? 0.26 : 1))
      params.push(radius * (halo ? 4.5 : 1), c.speed, c.phase, halo)
      range.push(c.t0, c.t1)
    }
  }
  graph.dots.forEach((d, i) => {
    vertices.push(...d.p)
    for (const data of [first, second, ends, final]) data.push(0, 0, 0)
    colors.push(...rgb(d.color), d.intensity)
    params.push(d.radius, 0, (i * 0.364) % 1, d.radius > 10 ? 1 : 0)
    range.push(0, 0)
  })
  const g = geometry({
    position: [vertices, 3],
    color: [colors, 4],
    end: [ends, 3],
    control1: [first, 3],
    control2: [second, 3],
    finish: [final, 3],
    motion: [params, 4],
    rangeT: [range, 2],
  })
  const m = makeShader(shaders.dotVertex, shaders.dotFragment, uniforms, shared)
  const dots = new THREE.Points(g, m)
  dots.renderOrder = 2
  dots.frustumCulled = false
  return dots
}

// Keep the allocated geometry and its existing shader between views. The
// CPU updates the curve control points only while the topology moves.
function updateCurves({ wires, lights, graph }) {
  const lines = wires.geometry.attributes
  const particles = lights.geometry.attributes
  const pos = lines.position.array,
    colors = lines.color.array
  let i = 0,
    j = 0
  for (const w of graph.cables) {
    const { a, b, c, d, gain } = w.pose
    const n = Math.abs(w.d[0] - w.a[0]) > 0.7 ? 22 : 5
    for (let v = 0; v < n * 2; v++, i++) {
      const t = ((v + 1) >> 1) / n,
        u = 1 - t
      const aa = u * u * u,
        bb = 3 * u * u * t,
        cc = 3 * u * t * t,
        dd = t * t * t
      for (let k = 0; k < 3; k++) pos[i * 3 + k] = aa * a[k] + bb * b[k] + cc * c[k] + dd * d[k]
      colors[i * 4 + 3] = w.alpha * gain
    }
    if (!w.spark) continue
    for (let halo = 0; halo < 2; halo++, j++) {
      particles.position.setXYZ(j, ...a)
      particles.control1.setXYZ(j, ...b)
      particles.control2.setXYZ(j, ...c)
      particles.end.setXYZ(j, ...d)
      particles.color.setW(j, (0.68 + 1.8 * w.alpha) * (halo ? 0.26 : 1) * Math.min(1, gain))
    }
  }
  for (const d of graph.dots) {
    particles.position.setXYZ(j, ...d.pose.p)
    particles.color.setW(j, d.intensity * d.pose.gain)
    j++
  }
  lines.position.needsUpdate = lines.color.needsUpdate = true
  for (const field of ['position', 'control1', 'control2', 'end', 'color'])
    particles[field].needsUpdate = true
}

function makePlate(p, clock) {
  const texture = new THREE.DataTexture(new Uint8Array(p.rows * p.cols * 4), p.cols, p.rows)
  texture.magFilter = texture.minFilter = THREE.NearestFilter
  texture.needsUpdate = true
  const uniforms = {
    tint: uniform(new THREE.Vector3(...rgb(p.color))),
    intensity: uniform(p.opacity),
    cells: uniform(new THREE.Vector2(p.cols, p.rows)),
    highlight: uniform(0),
    energy: uniform(0),
    time: clock,
    grid: uniform(texture),
  }
  const material = side =>
    makeShader(
      shaders.plateVertex,
      shaders.plateFragment,
      { ...uniforms, side: uniform(side) },
      { transparent: true, depthWrite: false, side: THREE.FrontSide },
    )
  const face = material(0),
    side = material(1)
  const g = new THREE.BoxGeometry()
  // Coalesce the four sides into one draw, and both x-facing sheets into another.
  g.clearGroups()
  g.addGroup(0, 12, 0)
  g.addGroup(12, 24, 1)
  const mesh = new THREE.Mesh(g, [face, side])
  mesh.scale.set(p.w, p.h, p.d)
  mesh.position.set(p.x, p.y, p.z)
  mesh.userData.part = p
  return { p, mesh, texture, uniforms }
}

export function textureBytes(p, pass, layer, target) {
  const data = surfaceData(p, pass, layer)
  const n = p.rows * p.cols
  const active = p.src === 'router' ? new Set(pass.layers[layer - 1].ids) : null
  let sum = 0
  for (const x of data) sum += Math.abs(x)
  const mean = sum / data.length || 1
  for (let j = 0; j < n; j++) {
    const value = data[Math.floor((j * data.length) / n)]
    const mag = Math.abs(value) / mean
    target[j * 4] = Math.min(255, (1 - Math.exp(-mag * 0.92)) * 255)
    target[j * 4 + 1] = value > 0 ? 255 : 0
    target[j * 4 + 2] = (j * 177 + (p.layer ?? 1) * 29) % 255
    target[j * 4 + 3] = active?.has(j) ? 255 : 0
  }
}

export class Renderer {
  constructor(canvas, context) {
    this.webgl = new THREE.WebGLRenderer({ canvas, context, alpha: false, antialias: false })
    this.webgl.setClearColor(0x000000)
    this.scene = new THREE.Scene()
    this.shared = {
      time: uniform(0),
      phase: uniform(0),
      playing: uniform(0),
      density: uniform(1),
      pScale: uniform(1),
    }
    this.pick = new THREE.Raycaster()
    this.meshes = []
    this.resources = new Map()
    this.targets = Array.from(
      { length: 4 },
      (_, i) => new THREE.WebGLRenderTarget(1, 1, { depthBuffer: false, samples: i === 0 ? 2 : 0 }),
    )
    this.postScene = new THREE.Scene()
    this.postCamera = new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 1)
    this.soft = makeShader(shaders.screenVertex, shaders.reduceFragment, {
      source: uniform(null),
      pixel: uniform(new THREE.Vector2()),
      first: uniform(0),
    })
    const maps = Object.fromEntries(
      ['sharp', 'blur1', 'blur2', 'blur3'].map((key, i) => [key, uniform(this.targets[i].texture)]),
    )
    this.finish = makeShader(shaders.screenVertex, shaders.compositeFragment, maps)
    this.screen = new THREE.Mesh(new THREE.PlaneGeometry(2, 2), this.finish)
    this.screen.frustumCulled = false
    this.postScene.add(this.screen)
  }
  clear() {
    for (const group of this.resources.values()) {
      for (const obj of [...group.meshes, group.wires, group.lights]) {
        obj.geometry.dispose()
        for (const m of [].concat(obj.material)) m.dispose()
      }
      group.plates.forEach(p => p.texture.dispose())
    }
    this.resources.clear()
    this.scene.clear()
  }
  load(graph, detail) {
    this.scene.clear()
    this.groups = []
    this.meshes = []
    for (const item of [graph, detail]) {
      if (!item) continue
      if (!this.resources.has(item)) {
        const plates = item.plates.map(p => makePlate(p, this.shared.time))
        const meshes = plates.map(p => p.mesh)
        this.resources.set(item, {
          graph: item,
          plates,
          meshes,
          wires: makeWires(item, this.shared),
          lights: makeLights(item, this.shared),
        })
      }
      const group = this.resources.get(item)
      this.groups.push(group)
      this.meshes.push(...group.meshes)
      this.scene.add(...group.meshes, group.wires, group.lights)
    }
  }
  size(w, h, dpr) {
    this.dpr = dpr
    this.width = w
    this.height = h
    this.webgl.setPixelRatio(dpr)
    this.webgl.setSize(w, h, false)
    const width = Math.ceil(w * dpr),
      height = Math.ceil(h * dpr)
    this.targets.forEach((target, i) => {
      const factor = [1, 2, 5, 12][i]
      target.setSize(Math.ceil(width / factor), Math.ceil(height / factor))
    })
  }
  select(x, y, camera) {
    this.pick.setFromCamera({ x, y }, camera)
    return this.pick
      .intersectObjects(this.meshes, false)
      .find(hit => hit.object.visible && hit.object.userData.part.pose.opacity > 0.15)?.object.userData.part
  }
  update(graph, pass, layer, subset) {
    for (const { p, texture } of this.resources.get(graph).plates) {
      if (subset && !subset.includes(p.layer)) continue
      textureBytes(p, pass, layer, texture.image.data)
      texture.needsUpdate = true
    }
  }
  draw(camera, state) {
    this.shared.time.value = state.time
    this.shared.phase.value = state.phase
    this.shared.playing.value = state.playing ? 1 : 0
    this.shared.pScale.value = this.dpr * clamp(state.scale / 47, 0.4, 2.3)
    this.shared.density.value = clamp((state.scale * this.dpr) / 46, 0.32, 1.35)
    for (const group of this.groups) {
      const { graph, plates, wires, lights } = group
      const outer = graph.mode === 'model'
      wires.visible = lights.visible = graph.visible
      if (graph.visible && graph.revision !== group.revision) {
        updateCurves(group)
        group.revision = graph.revision
      }
      for (const { p, uniforms, mesh } of plates) {
        const { x, y, z, w, h, d, opacity } = p.pose
        mesh.visible = graph.visible && opacity > 0.001
        if (!mesh.visible) continue
        const hover = state.hover === p.id
        mesh.position.set(x, y, z)
        mesh.scale.set(w, h, d)
        const glow = outer ? p.layer === state.current : state.current && Math.abs(p.t - state.phase) < 0.1
        mesh.renderOrder = hover ? 3 : outer && glow ? 1 : 0
        uniforms.intensity.value = (hover ? 1 : p.opacity) * opacity
        uniforms.highlight.value = (hover ? 1 : glow ? 0.82 : 0) * opacity
        uniforms.energy.value =
          (outer && state.open > 0.5) || !state.playing
            ? 0
            : Math.exp(-(((p.t - state.phase) * 16) ** 2)) * opacity
      }
    }
    const renderer = this.webgl
    renderer.setRenderTarget(this.targets[0])
    renderer.render(this.scene, camera)
    this.screen.material = this.soft
    for (let i = 1; i < 4; i++) {
      const source = this.targets[i - 1]
      this.soft.uniforms.source.value = source.texture
      this.soft.uniforms.first.value = i === 1 ? 1 : 0
      this.soft.uniforms.pixel.value.set(1.15 / source.width, 1.15 / source.height)
      renderer.setRenderTarget(this.targets[i])
      renderer.render(this.postScene, this.postCamera)
    }
    this.screen.material = this.finish
    renderer.setRenderTarget(null)
    renderer.render(this.postScene, this.postCamera)
  }
}
