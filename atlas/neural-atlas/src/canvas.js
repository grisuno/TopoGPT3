import { Vector3 } from 'three'
import { curve, textureBytes } from './gl.js'

// For machines without WebGL2 keep the same graph, 3D camera, paths and trace.
export class CanvasRenderer {
  constructor(canvas) {
    this.ctx = canvas.getContext('2d', { alpha: false })
    this.canvas = canvas
    this.resources = new Map()
  }
  load(model, detail) {
    this.graphs = [model, detail].filter(Boolean)
    this.plates = this.graphs.flatMap(graph => {
      if (this.resources.has(graph)) return this.resources.get(graph)
      const plates = graph.plates.map(p => {
        const texture = document.createElement('canvas')
        texture.width = p.cols * 7
        texture.height = p.rows * 7
        return { p, texture }
      })
      this.resources.set(graph, plates)
      return plates
    })
  }
  size(w, h, dpr) {
    this.w = w
    this.h = h
    this.dpr = dpr
    this.canvas.width = w * dpr
    this.canvas.height = h * dpr
  }
  update(graph, pass, layer, subset) {
    for (const { p, texture } of this.resources.get(graph)) {
      if (subset && !subset.includes(p.layer)) continue
      const data = new Uint8Array(p.rows * p.cols * 4)
      textureBytes(p, pass, layer, data)
      const g = texture.getContext('2d')
      g.globalAlpha = 1
      g.fillStyle = '#030716'
      g.fillRect(0, 0, texture.width, texture.height)
      g.fillStyle = p.color
      g.globalAlpha = 0.13
      g.fillRect(0, 0, texture.width, texture.height)
      for (let j = 0; j < data.length / 4; j++) {
        g.fillStyle = data[j * 4 + 3] ? '#ffdfaa' : p.color
        g.globalAlpha = 0.27 + (0.73 * data[j * 4]) / 255
        g.beginPath()
        g.arc(((j % p.cols) + 0.5) * 7, (Math.floor(j / p.cols) + 0.5) * 7, 2.25, 0, 2 * Math.PI)
        g.fill()
      }
    }
  }
  select(x, y) {
    const point = [(x + 1) * this.w * 0.5, (1 - y) * this.h * 0.5]
    const hit = this.plates.findLast(
      ({ path, p }) => p.pose.opacity > 0.15 && path && this.ctx.isPointInPath(path, ...point),
    )
    return hit?.p
  }
  draw(camera, state) {
    const g = this.ctx
    g.setTransform(this.dpr, 0, 0, this.dpr, 0, 0)
    const vec = new Vector3()
    const point = p => {
      vec.fromArray(p).project(camera)
      return [(vec.x + 1) * 0.5 * this.w, (1 - vec.y) * 0.5 * this.h, vec.z]
    }
    g.globalAlpha = 1
    g.globalCompositeOperation = 'source-over'
    g.fillStyle = '#000'
    g.fillRect(0, 0, this.w, this.h)
    const dot = (p, color, radius, power) => {
      const [x, y] = point(p)
      g.globalAlpha = Math.min(1, power)
      if (radius > 5) {
        const halo = g.createRadialGradient(x, y, 0, x, y, radius)
        halo.addColorStop(0, color)
        halo.addColorStop(1, color + '00')
        g.fillStyle = halo
      } else g.fillStyle = color
      g.beginPath()
      g.arc(x, y, radius, 0, 2 * Math.PI)
      g.fill()
    }
    g.globalCompositeOperation = 'lighter'
    g.lineWidth = 0.78
    for (const graph of this.graphs) {
      if (!graph.visible) continue
      for (const wire of graph.cables) {
        const { a, b, c, d, gain } = wire.pose
        const [x, y] = point(a),
          [x2, y2] = point(d)
        const [x1c, y1c] = point(b),
          [x2c, y2c] = point(c)
        g.strokeStyle = wire.phase < 0.5 ? wire.from : wire.to
        g.globalAlpha = Math.min(1, wire.alpha * gain * 1.3)
        g.beginPath()
        g.moveTo(x, y)
        g.bezierCurveTo(x1c, y1c, x2c, y2c, x2, y2)
        g.stroke()
      }
    }
    g.globalCompositeOperation = 'source-over'
    for (const obj of this.plates) {
      const { x, y, z, h, d } = obj.p.pose
      obj.corners = [
        [-1, 1],
        [1, 1],
        [1, -1],
        [-1, -1],
      ].map(([a, b]) => point([x, y + (b * h) / 2, z + (a * d) / 2]))
    }
    const order = p => (p.id === state.hover ? 2 : p.layer === state.current ? 1 : 0)
    this.plates.sort((a, b) => order(a.p) - order(b.p) || b.corners[0][2] - a.corners[0][2])
    for (const obj of this.plates) {
      const { p, corners, texture } = obj
      if (p.pose.opacity < 0.002) continue
      const path = (obj.path = new Path2D())
      for (const [x, y] of corners) path.lineTo(x, y)
      path.closePath()
      const lit =
        p.id === state.hover ||
        p.layer === state.current ||
        (!p.layer && state.current && Math.abs(p.t - state.phase) < 0.1)
      const [[a, b], [c, d], , [e, f]] = corners
      g.save()
      g.globalAlpha = (lit ? 1 : p.opacity * 0.9) * p.pose.opacity
      g.transform(
        (c - a) / texture.width,
        (d - b) / texture.width,
        (e - a) / texture.height,
        (f - b) / texture.height,
        a,
        b,
      )
      g.drawImage(texture, 0, 0)
      g.restore()
      g.globalAlpha = (lit ? 1 : p.opacity) * p.pose.opacity
      g.lineWidth = lit ? 2 : 1.1
      g.shadowColor = g.strokeStyle = p.color
      g.shadowBlur = lit ? 18 : 7
      g.stroke(path)
    }
    g.shadowBlur = 0
    g.globalCompositeOperation = 'lighter'
    for (const graph of this.graphs) {
      if (!graph.visible) continue
      for (const d of graph.dots) dot(d.pose.p, d.color, d.radius / 2, d.intensity * 0.7 * d.pose.gain)
      for (const wire of graph.cables) {
        if (!wire.spark) continue
        const t = (wire.phase + state.time * wire.speed) % 1
        dot(curve(wire.pose, t), t < 0.5 ? wire.from : wire.to, 1.25, 0.82 * Math.min(1, wire.pose.gain))
      }
    }
    g.setTransform(1, 0, 0, 1, 0, 0)
  }
}
