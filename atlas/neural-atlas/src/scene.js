import { OrthographicCamera, Vector3 } from 'three'
import { Renderer } from './gl.js'
import { CanvasRenderer } from './canvas.js'
import { makeNetwork } from './network.js'
import { arrange, detailSize, ease, fitScale, mix, pickSheet, prepare } from './unfold.js'
import { Labels, HoverLabel } from './spatial-labels.js'
import { clamp, N } from './model.js'

const home = { yaw: 0.5, pitch: 0.265, magnification: 1, x: 0, y: 0 }
const layerHome = { ...home, pitch: 0.19, yaw: 0.52 }
const distance = (p, q) => Math.hypot(p.x - q.x, p.y - q.y)
const viewKeys = Object.keys(home)
const partNumber = id => (id?.startsWith('layer-') ? +id.slice(6) : 0)
const layerKind = () => 'spectral'
const vec = new Vector3()

export class SceneView {
  constructor(element, onSelect) {
    this.el = element
    this.canvas = element.querySelector('canvas')
    this.onSelect = onSelect
    this.camera = new OrthographicCamera(-1, 1, 1, -1, 0.1, 240)
    this.view = { ...home }
    this.aim = { ...home }
    this.points = new Map()
    this.variants = new Map()
    this.model = prepare(makeNetwork('model'))
    this.time = this.phase = this.current = this.lastDraw = 0
    this.open = this.solo = 0
    this.isolated = false
    this.focus = 1
    this.showLabels = true
    this.reduce = matchMedia('(prefers-reduced-motion: reduce)').matches
    this.labels = new Labels(element.querySelector('.labels'), this)
    this.tip = new HoverLabel(element.querySelector('.hover'), this)
    const ctx = this.canvas.getContext('webgl2', {
      alpha: false,
      antialias: false,
      powerPreference: 'low-power',
    })
    this.renderer = ctx ? new Renderer(this.canvas, ctx) : new CanvasRenderer(this.canvas)
    this.lowPower = !ctx
    this.canvas.dataset.backend = ctx ? 'webgl2' : 'canvas2d'
    this.renderer.load(this.model)
    this.labels.mount(this.model)
    this.invalidateLayout()
    this.listen()
    this.observer = new ResizeObserver(() => this.resize())
    this.observer.observe(element)
    this.resize()
  }
  invalidateLayout() {
    this.layoutDirty = this.cameraDirty = this.dirty = true
  }
  resize(force = false) {
    const w = this.el.clientWidth,
      h = this.el.clientHeight
    if (!w || !h) return
    const dpr = Math.min(2, Math.max(1, devicePixelRatio), Math.sqrt(2800000 / (w * h)))
    // Assigning unchanged canvas dimensions would clear the previous frame
    // just as the user starts opening a sheet.
    if (!force && this.w === w && this.h === h && this.dpr === dpr) return
    this.w = w
    this.h = h
    this.dpr = dpr
    this.renderer.size(w, h, dpr)
    this.cameraDirty = this.dirty = true
    if (this.mode) this.updateCamera()
  }
  reset(jump = false) {
    const end = this.mode === 'layer' ? layerHome : home
    if (this.motion) this.motion.to = { ...end }
    Object.assign(this.aim, end)
    if (jump || this.reduce) Object.assign(this.view, end)
    this.cameraDirty = this.dirty = true
    this.clearHover()
  }
  setLabels(flag) {
    this.showLabels = flag
    this.labels.el.hidden = !flag
    this.cameraDirty = this.dirty = true
  }
  isolate(flag) {
    this.isolated = flag
    this.clearHover()
    this.isolation = { from: this.solo, to: flag ? 1 : 0, time: 0 }
    this.invalidateLayout()
  }

  // Geometry, cameras and annotations share this single, reversible progress
  // value. Interrupted motion starts at its actual on-screen position.
  travel(end, target, duration = 0.91) {
    const to = { ...target }
    const tau = Math.PI * 2
    to.yaw += tau * Math.round((this.view.yaw - to.yaw) / tau)
    this.motion = {
      from: { ...this.view },
      to,
      start: this.open,
      end,
      time: 0,
      duration: duration * Math.max(0.2, Math.abs(end - this.open)),
    }
    this.clearHover()
    this.invalidateLayout()
    this.el.dataset.state = end ? 'opening' : 'closing'
  }
  activate(layer) {
    const key = layerKind(layer)
    if (!this.variants.has(key)) this.variants.set(key, prepare(makeNetwork('layer', layer)))
    const graph = this.variants.get(key)
    if (this.detail !== graph) {
      this.detail = graph
      this.renderer.load(this.model, graph)
      this.labels.mount(graph)
    }
    if (this.focus !== layer) this.clearHover()
    this.focus = layer
    this.renderer.update(graph, this.pass, layer)
    this.invalidateLayout()
  }
  set(mode, pass, layer, expertInput = false, playing = false, example) {
    this.example = example
    const previous = this.mode
    const nextToken = pass !== this.pass
    const changedLayer = layer !== this.layer
    this.mode = mode
    this.pass = pass
    this.layer = layer
    const changed = []
    for (const p of this.model.plates) {
      if (!p.layer) continue
      const selected = expertInput && p.layer === layer
      if (p.expertInput !== selected) changed.push(p.layer)
      p.expertInput = selected
    }
    if (nextToken || changed.length) this.renderer.update(this.model, pass, layer, nextToken ? null : changed)
    if (nextToken) {
      this.labels.token(pass)
      this.tip.refresh()
      this.cameraDirty = this.dirty = true
    }
    if (!previous) this.el.dataset.state = 'model'
    if (previous !== mode) {
      this.transfer = null
      if (mode === 'layer') {
        if (!this.motion) this.overview = { ...this.view }
        this.activate(layer)
        this.travel(1, layerHome)
      } else if (previous) {
        this.travel(0, this.overview || home, 0.79)
      }
    } else if (mode === 'layer' && (nextToken || changedLayer)) {
      if (this.follow && this.open > 0.33 && !playing && !this.reduce) {
        // Selecting a neighboring sheet closes the previous block first.
        // The two pieces of motion meet in the exact same overview pose.
        this.transfer = { layer }
        this.travel(0, home, 0.41)
      } else {
        if (this.transfer) {
          this.transfer = null
          this.travel(1, layerHome, 0.56)
        }
        this.activate(layer)
      }
    }
    this.follow = false
  }
  mark(layer) {
    this.labels.mark(layer)
    if (this.hover === 'stack') this.tip.refresh()
  }
  move(dt) {
    if (this.isolation) {
      const u = this.isolation
      u.time += dt
      const f = this.reduce ? 1 : Math.min(1, u.time / 0.47)
      this.solo = mix(u.from, u.to, ease(f))
      if (f === 1) this.isolation = null
      this.invalidateLayout()
    }
    if (this.motion) {
      const m = this.motion
      m.time += dt
      const f = this.reduce ? 1 : Math.min(1, m.time / m.duration)
      this.open = mix(m.start, m.end, ease(f))
      for (const key of viewKeys) this.view[key] = mix(m.from[key], m.to[key], ease(f))
      this.invalidateLayout()
      if (f === 1) {
        this.open = m.end
        Object.assign(this.aim, m.to)
        this.motion = null
        this.el.dataset.state = this.open ? 'layer' : 'model'
        if (this.transfer) {
          const { layer } = this.transfer
          this.transfer = null
          this.activate(layer)
          this.travel(1, layerHome, 0.58)
        } else if (!this.open) {
          // Release the inner group from the scene. Keep its buffers cached.
          this.detail = null
          this.renderer.load(this.model)
          this.labels.mount(null)
        }
      }
      return
    }
    for (const key of viewKeys) {
      const delta = Math.abs(this.view[key] - this.aim[key])
      if (delta > 0) {
        this.view[key] =
          this.reduce || delta < 0.0002
            ? this.aim[key]
            : mix(this.view[key], this.aim[key], 1 - Math.exp(-dt * 14))
        this.cameraDirty = this.dirty = true
      }
    }
  }
  updateCamera() {
    const { w, h, view: v, camera, open } = this
    this.scale = fitScale(w, h, open, this.solo) * v.magnification
    const width = w / this.scale,
      height = h / this.scale
    const focus = this.model.byId.get('layer-' + this.focus)
    const track = focus.x * Math.sin(open * Math.PI) * 0.18
    camera.left = -width / 2 - v.x / this.scale
    camera.right = width / 2 - v.x / this.scale
    camera.top = height / 2 + v.y / this.scale
    camera.bottom = -height / 2 + v.y / this.scale
    camera.position.set(
      track + 70 * Math.sin(v.yaw) * Math.cos(v.pitch),
      70 * Math.sin(v.pitch),
      70 * Math.cos(v.yaw) * Math.cos(v.pitch),
    )
    camera.lookAt(track, 0, 0)
    camera.updateProjectionMatrix()
    camera.updateMatrixWorld()
    this.labels.position()
    this.tip.position()
  }
  screen(x, y, z) {
    vec.set(x, y, z).project(this.camera)
    return { x: ((vec.x + 1) * this.w) / 2, y: ((1 - vec.y) * this.h) / 2, depth: vec.z }
  }
  tick(dt, now, playing, speed) {
    if (!this.mode || !this.w || !this.h) return
    this.move(dt)
    if (this.layoutDirty) {
      this.plan = arrange(this.model, this.detail, this.focus, this.open, this.solo)
      this.el.dataset.unfold = this.open.toFixed(4)
      this.el.dataset.layer = this.focus
      this.el.dataset.context = this.model.visible ? 'all' : 'single'
      this.layoutDirty = false
      this.cameraDirty = this.dirty = true
    }
    if (!this.reduce) this.time += dt * (playing ? speed : 0.34)
    if (!this.dirty && (this.reduce || now - this.lastDraw < (this.lowPower ? 66 : playing ? 15 : 32))) return
    if (this.cameraDirty) this.updateCamera()
    this.renderer.draw(this.camera, {
      time: this.time,
      phase: this.phase,
      current: this.current,
      open: this.open,
      scale: this.scale * mix(1, detailSize, this.open),
      playing,
      hover: this.hover,
    })
    this.lastDraw = now
    this.cameraDirty = this.dirty = false
  }
  local(point) {
    const rect = this.canvas.getBoundingClientRect()
    return { x: point.x - rect.left, y: point.y - rect.top }
  }
  pick(x, y, touch = false) {
    if (!this.mode || !this.w || !this.h) return null
    const outer = this.model
    if (outer.visible) {
      for (const node of outer.nodes) {
        if (node.layer || node.cover || node.pose.opacity < 0.1) continue
        const { x: a, y: b, z } = node.pose
        if (distance(this.screen(a, b, z), { x, y }) < (this.open > 0.5 ? 9 : 17)) return node.id
      }
    }
    const hit = this.renderer.select((2 * x) / this.w - 1, 1 - (2 * y) / this.h, this.camera)
    if (hit && !hit.layer) return hit.id
    const sheet = outer.visible
      ? pickSheet(outer.plates, (...p) => this.screen(...p), x, y, touch ? 8 : 3)
      : null
    return sheet || hit?.id || null
  }
  inspect(id) {
    if (!id) return
    this.follow = !!partNumber(id) && this.mode === 'layer'
    this.clearHover()
    this.onSelect(id)
    this.follow = false
  }
  showHover(id, sticky = false) {
    if (!id || this.motion) return this.clearHover()
    if (this.hover === id && !sticky) return
    this.hover = id
    this.sticky = sticky
    this.dirty = true
    this.canvas.style.cursor = 'pointer'
    this.tip.show(id)
  }
  clearHover() {
    if (!this.hover && !this.sticky && this.canvas.style.cursor === '') return
    this.hover = null
    this.sticky = false
    this.canvas.style.cursor = ''
    this.tip.hide()
    this.dirty = true
  }

  // Pin the intended sheet for a wheel or pinch gesture, so an adjacent
  // sheet moving below the pointer cannot take over halfway through.
  zoom(factor, x = 0, y = 0, gesture = null) {
    const forward = factor > 1
    if (!Number.isFinite(factor) || factor <= 0 || factor === 1) return
    const id = gesture ? gesture.id : this.hover
    const onLayer = partNumber(id) || (id === 'stack' ? this.current || this.layer : 0)
    const target = onLayer || (!gesture && !id && this.mode === 'model' ? this.current : 0)
    if (gesture?.latched) return
    if (gesture) gesture.amount += Math.log(factor)
    const amount = gesture ? gesture.amount : Math.log(factor)
    if (this.motion) {
      // Ignore scroll inertia, but immediately honor a deliberate reversal.
      if (
        (this.motion.end === 1 && !forward && amount < -0.1) ||
        (this.motion.end === 0 && forward && amount > 0.08 && this.mode === 'model')
      ) {
        if (gesture) gesture.latched = true
        this.inspect(forward ? 'layer-' + this.focus : 'overview')
      }
      return
    }
    if (forward && target && (this.mode === 'model' || target !== this.focus)) {
      if (amount >= 0.08) {
        if (gesture) gesture.latched = true
        this.inspect('layer-' + target)
      }
      return
    }
    if (this.mode === 'layer' && !forward && this.aim.magnification * factor < 0.89) {
      if (gesture) gesture.latched = true
      this.inspect('overview')
      return
    }
    const last = this.aim.magnification
    const next = clamp(last * factor, 0.47, 4.8)
    const ratio = next / last
    this.aim.x = (this.aim.x - x) * ratio + x
    this.aim.y = (this.aim.y - y) * ratio + y
    this.aim.magnification = next
    this.dirty = true
  }
  listen() {
    const { canvas, el } = this
    el.addEventListener(
      'wheel',
      e => {
        e.preventDefault()
        const { x, y } = this.local({ x: e.clientX, y: e.clientY })
        const delta = e.deltaY * (e.deltaMode === 1 ? 18 : e.deltaMode === 2 ? this.h : 1)
        if (delta === 0) return
        const direction = Math.sign(delta)
        const now = performance.now()
        if (
          !this.wheel ||
          direction !== this.wheel.direction ||
          now - this.wheel.at > 195 ||
          Math.hypot(x - this.wheel.x, y - this.wheel.y) > 27
        ) {
          const id = e.target.closest('[data-part]')?.dataset.part || this.pick(x, y)
          this.wheel = { direction, x, y, id, amount: 0 }
        }
        this.wheel.at = now
        this.zoom(
          Math.exp(-clamp(delta * (e.ctrlKey ? 0.011 : 0.00225), -0.44, 0.44)),
          x - this.w / 2,
          y - this.h / 2,
          this.wheel,
        )
        if (!this.wheel.id || !partNumber(this.wheel.id) || delta > 0) this.clearHover()
      },
      { passive: false },
    )
    canvas.addEventListener('contextmenu', e => e.preventDefault())
    canvas.addEventListener('pointerdown', e => {
      clearTimeout(this.pressTimer)
      this.clearHover()
      this.keyboardExploring = false
      this.wheel = null
      canvas.setPointerCapture(e.pointerId)
      this.points.set(e.pointerId, { x: e.clientX, y: e.clientY })
      this.start = {
        x: e.clientX,
        y: e.clientY,
        pan: e.button > 0 || e.shiftKey,
        moved: this.points.size > 1,
      }
      canvas.style.cursor = 'grabbing'
      if (this.points.size === 2) {
        const [one, two] = [...this.points.values()]
        const center = this.local({ x: (one.x + two.x) / 2, y: (one.y + two.y) / 2 })
        this.pinch = { id: this.pick(center.x, center.y, true), amount: 0 }
      } else if (e.pointerType === 'touch') {
        const origin = this.local(this.start)
        this.pressTimer = setTimeout(() => {
          if (this.start.moved || this.points.size !== 1) return
          this.start.moved = true
          this.showHover(this.pick(origin.x, origin.y, true), true)
        }, 420)
      }
    })
    canvas.addEventListener('pointermove', e => {
      if (this.points.has(e.pointerId)) {
        const old = this.points.get(e.pointerId),
          point = { x: e.clientX, y: e.clientY }
        const dx = point.x - old.x,
          dy = point.y - old.y
        if (distance(point, this.start) > 4) this.start.moved = true
        if (this.sticky && distance(point, this.start) > 8) this.clearHover()
        if (this.points.size > 1) {
          const other = [...this.points.values()].find(p => p !== old)
          const center = this.local({ x: (point.x + other.x) / 2, y: (point.y + other.y) / 2 })
          this.zoom(
            distance(point, other) / Math.max(1, distance(old, other)),
            center.x - this.w / 2,
            center.y - this.h / 2,
            this.pinch,
          )
          if (!this.motion && !this.pinch?.latched) {
            this.aim.x += dx / 2
            this.aim.y += dy / 2
          }
        } else if (!this.motion && !this.pinch && !this.sticky && this.start.moved) {
          if (this.start.pan) {
            this.aim.x += dx
            this.aim.y += dy
          } else {
            this.aim.yaw -= dx * 0.007
            this.aim.pitch = clamp(this.aim.pitch + dy * 0.006, -1.44, 1.44)
          }
        }
        this.points.set(e.pointerId, point)
        this.dirty = true
      } else if (e.pointerType !== 'touch' && !this.motion) {
        const p = this.local({ x: e.clientX, y: e.clientY })
        this.showHover(this.pick(p.x, p.y))
      }
    })
    canvas.addEventListener('pointerleave', () => {
      if (!this.sticky) this.clearHover()
    })
    const release = e => {
      clearTimeout(this.pressTimer)
      const p = this.local({ x: e.clientX, y: e.clientY })
      const id =
        e.type === 'pointerup' &&
        this.points.has(e.pointerId) &&
        !this.start.moved &&
        !this.start.pan &&
        !this.motion
          ? this.pick(p.x, p.y, e.pointerType === 'touch')
          : null
      this.points.delete(e.pointerId)
      if (!this.points.size) this.pinch = null
      if (!this.sticky) this.clearHover()
      if (id) this.inspect(id)
    }
    canvas.addEventListener('pointerup', release)
    canvas.addEventListener('pointercancel', release)
    document.addEventListener(
      'pointerdown',
      e => {
        if (e.target !== canvas && this.sticky) this.clearHover()
      },
      true,
    )
    const labels = this.labels.el
    labels.addEventListener('click', e => this.inspect(e.target.closest('[data-part]')?.dataset.part))
    const pointLabel = e => {
      const id = e.target.closest('[data-part]')?.dataset.part
      if (id && !this.motion) this.showHover(id)
    }
    labels.addEventListener('pointerover', pointLabel)
    labels.addEventListener('pointerout', e => {
      if (!labels.contains(e.relatedTarget)) this.clearHover()
    })
    labels.addEventListener('focusin', pointLabel)
    labels.addEventListener('focusout', () => this.clearHover())
    // Tab gives the canvas a keyboard exploration mode. A mouse click should
    // leave the player's ordinary left and right shortcuts available.
    canvas.addEventListener('focus', () => {
      this.keyboardExploring = !this.points.size && canvas.matches(':focus-visible')
      if (this.keyboardExploring && this.mode === 'model') this.showHover('layer-' + this.layer, true)
    })
    canvas.addEventListener('keydown', e => {
      if (this.motion || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return
      const current = partNumber(this.hover) || this.layer
      if (e.key === 'Escape' && this.sticky) this.clearHover()
      else if (e.key === 'Enter') {
        this.keyboardExploring = true
        this.inspect(this.hover || 'layer-' + current)
      } else if (this.keyboardExploring && (e.key === 'ArrowLeft' || e.key === 'ArrowRight')) {
        const next = clamp(current + (e.key === 'ArrowLeft' ? -1 : 1), 1, N)
        if (next !== this.layer && this.mode === 'layer' && this.isolated) this.inspect('layer-' + next)
        else this.showHover('layer-' + next, true)
      } else return
      e.preventDefault()
      e.stopPropagation()
    })
    canvas.addEventListener('blur', () => {
      this.keyboardExploring = false
      if (this.sticky) this.clearHover()
    })
    canvas.addEventListener('webglcontextrestored', () => {
      this.renderer.clear()
      this.renderer.load(this.model, this.detail)
      this.renderer.update(this.model, this.pass, this.layer)
      if (this.detail) this.renderer.update(this.detail, this.pass, this.focus)
      this.invalidateLayout()
      this.resize(true)
    })
  }
}
