import { Vector3 } from 'three'
import {
  clamp,
  clean,
  count,
  layerName,
  N,
  num,
  pct,
  short,
  two,
  D,
  E,
  K,
  HEADS,
  KV_HEADS,
  WIDTH,
  SHARED,
} from './model.js'
import { mix, windowed } from './unfold.js'
import { titleFor } from './network.js'
import { icon } from './icons.js'

function labelButton(item) {
  const btn = document.createElement('button')
  btn.className = 'annotation ' + (item.side > 0 ? 'above' : 'below') + (item.token ? ' word' : '')
  btn.style.setProperty('--tint', item.color)
  btn.dataset.part = item.id || item.target.id
  btn.innerHTML = `<span class="callout">${item.token ? '' : '<i></i>'}${item.title}${item.subtitle ? ' <b>' + item.subtitle + '</b>' : ''}</span>${item.token ? '<strong></strong>' : ''}<span class="leader"></span>`
  return btn
}

export class Labels {
  constructor(el, view) {
    this.el = el
    this.view = view
    this.banks = []
  }
  mount(graph) {
    if (graph?.mode === 'model') {
      this.model = graph
      for (const item of graph.labels) {
        this.el.append((item.element = labelButton(item)))
        if (item.id === 'stack') this.stack = item
      }
      for (const side of [-1, 1]) {
        const element = labelButton({
          id: 'bank',
          side: 1,
          title: '',
          color: side < 0 ? '#73c9fa' : '#bb9bff',
        })
        element.classList.add('bank-label')
        element.hidden = true
        this.banks.push({ element, side })
        this.el.append(element)
      }
      return
    }
    if (this.detail) for (const item of this.detail.labels) item.element.remove()
    this.detail = graph
    if (graph)
      for (const item of graph.labels) {
        if (!item.element) item.element = labelButton(item)
        this.el.append(item.element)
      }
  }
  token(pass) {
    for (const label of this.model.labels) {
      if (!label.token) continue
      const t = label.token === 'input' ? pass.text : pass.choices[0][1]
      label.element.querySelector('strong').textContent = clean(t)
      label.element.setAttribute('aria-label', label.title + ' ' + clean(t))
    }
  }
  mark(layer) {
    const btn = this.stack.element
    if (btn.dataset.active === String(layer)) return
    btn.dataset.active = layer
    this.active = layer ? this.model.byId.get('layer-' + layer) : null
    btn.style.setProperty('--tint', this.active?.color ?? '#a999ff')
    btn.querySelector('.callout').innerHTML = layer
      ? `<i></i> Layer ${two(layer)} <b>/ ${N}</b>`
      : `<i></i>Decoder <b>× ${N}</b>`
    this.view.cameraDirty = true
  }
  avoid(card) {
    for (const { el, left, right, top, bottom } of this.boxes || []) {
      const blocked =
        card &&
        left < card.right + 8 &&
        right > card.left - 8 &&
        bottom > card.top - 3 &&
        top < card.bottom + 3
      el.classList.toggle('obscured', !!blocked && !el.matches(':hover,:focus-visible'))
    }
  }
  position() {
    const view = this.view
    if (!view.showLabels || !view.plan) return
    const { w, h, focus, plan, open, solo } = view
    const narrow = w < 650,
      micro = w < 490
    const boxes = (this.boxes = [])
    const helpers = [
      [this.model, 1 - windowed(open, 0.018, 0.25)],
      [this.detail, windowed(open, 0.53, 0.94)],
    ]
    const place = (el, point, side, width, size, length, opacity, bank = false) => {
      const { x, y } = point
      const px = clamp(x, width / 2 + 2, w - width / 2 - 2)
      const left = px - width / 2,
        right = px + width / 2
      const hits = py =>
        boxes.some(
          b =>
            left < b.right + 4 &&
            right > b.left - 4 &&
            py - size / 2 < b.bottom + 5 &&
            py + size / 2 > b.top - 5,
        )
      let py = clamp(y - side * length, size / 2 + 5, h - size / 2 - 5)
      if (bank && hits(py)) {
        // Tiny banks can sit directly beneath QKV or N-grams on a phone.
        // Switch the leader to the lower face if its first choice is crowded.
        side = -1
        py = clamp(point.bottom + length, size / 2 + 5, h - size / 2 - 5)
      }
      const anchor = bank && side < 0 ? point.bottom : y
      if (bank) {
        el.classList.toggle('below', side < 0)
        el.classList.toggle('above', side > 0)
      }
      el.hidden = hits(py) || Math.abs(x - px) > 50 || (anchor - py) * side < size / 2
      if (el.hidden) return
      boxes.push({ el, left, top: py - size / 2, right, bottom: py + size / 2 })
      el.classList.remove('obscured')
      el.style.opacity = String(opacity)
      el.style.transform = `translate3d(${px.toFixed(1)}px,${py.toFixed(1)}px,0) translate(-50%,-50%)`
      el.style.setProperty('--stem', Math.max(0, Math.abs(anchor - py) - size / 2 - 2) + 'px')
    }
    for (const [graph, opacity] of helpers) {
      if (!graph) continue
      const inner = graph === this.detail
      const items = [...graph.labels].sort((a, b) => Number(!!b.token) - Number(!!a.token))
      for (const item of items) {
        const { target, element: el, side } = item
        const omit =
          inner && narrow && ['mix', 'moeMix', 'attnOut', 'router', 'merge', 'collect'].includes(target.id)
        if (opacity < 0.015 || omit) {
          el.hidden = true
          continue
        }
        const active = !narrow && item === this.stack && this.active
        const p = (active || target).pose
        let x = p.x
        if (item.x != null && !active) {
          x = inner ? mix(this.model.byId.get('layer-' + focus).x, plan.x(item.x), open) : item.x
        }
        const point = view.screen(x, p.y + (side * p.h) / 2, p.z)
        const length = item.token && narrow ? 47 : (item.length || 32) * (micro ? 0.76 : narrow ? 0.84 : 1)
        const width = item.token ? (micro ? 72 : 112) : item.title.length * 7 + (item.subtitle ? 52 : 23)
        const size = (item.token ? 58 : 24) * (micro ? 0.82 : 1)
        place(el, point, side, width, size, length, opacity)
      }
    }
    const show = windowed(open, 0.6, 1) * (1 - windowed(solo, 0, 0.57))
    for (const { element: el, side } of this.banks) {
      const start = side < 0 ? 1 : focus + 1,
        end = side < 0 ? focus - 1 : N
      const neighbor = focus + side
      if (start > end || show < 0.02) {
        el.hidden = true
        continue
      }
      const a = this.model.byId.get('layer-' + start).pose
      const b = this.model.byId.get('layer-' + end).pose
      const slug = start === end ? two(start) : two(start) + '–' + two(end)
      if (el.dataset.part !== 'layer-' + neighbor) {
        el.dataset.part = 'layer-' + neighbor
        el.querySelector('.callout').innerHTML = icon('Layers', 13) + slug
        el.setAttribute('aria-label', `${start === end ? 'Layer' : 'Layers'} ${slug}. Open layer ${neighbor}`)
      }
      const center = (a.x + b.x) / 2,
        radius = Math.max(a.h, b.h) * 0.5
      const point = view.screen(center, radius, 0)
      point.bottom = view.screen(center, -radius, 0).y
      place(el, point, 1, micro ? 47 : 66, 21, micro ? 23 : 32, show, true)
    }
  }
}

const nameOf = text => {
  const label = clean(text)
  return label.length > 21 ? label.slice(0, 20) + '…' : label
}
export function explain(id, pass, layer, example) {
  const token = '“' + nameOf(pass.text) + '”'
  if (id.startsWith('layer-')) {
    const n = +id.slice(6)
    const info = pass.layers[n - 1]
    const weights = count('brain') + count('attention')
    const seen = pass.index + 1
    const head = info.memory.subarray(0, seen)
    const best = head.indexOf(Math.max(...head))
    const lead = example?.steps[best]?.text
    let body =
      seen === 1
        ? 'Looks back at individual tokens. At the start of the text it can only read the first token.'
        : `Reads ${seen} tokens, including ${token}. The first attention head focuses most on ${lead == null ? 'position ' + (best + 1) : '“' + nameOf(lead) + '”'} (${pct(head[best])}).`
    if (n === N)
      body =
        'Makes the final check of earlier tokens. After its experts update the result, the output head scores possible next tokens.'
    return {
      eyebrow: 'Layer ' + two(n) + ' / ' + N,
      meta: short(weights) + ' weights',
      title: layerName(n),
      body,
      stat: `${K} experts chosen · #${info.ids[0]} leads at ${pct(info.scores[0])}`,
      weights,
    }
  }
  const info = pass.layers[layer - 1]
  if (id.startsWith('expert-')) {
    const rank = Number(id.slice(7))
    return {
      eyebrow: 'Layer ' + two(layer),
      meta: short(3 * WIDTH * D) + ' weights',
      title: titleFor(id, pass, layer),
      body: `One of ${K} small networks chosen for ${token}. It expands features through two projections, then sends a weighted update back.`,
      stat: `Rank ${rank + 1} of ${K} · ${pct(info.scores[rank])} of the routed mix`,
    }
  }
  const descriptions = {
    token: [
      `The text is split into small pieces. This piece, ${token}, has its own number in the vocabulary.`,
      'Token ID ' + num(pass.id),
    ],
    next: [
      `The model gives ${token} a possible continuation. The highest score belongs to “${nameOf(pass.choices[0][1])}”.`,
      'Probability · ' + pct(pass.choices[0][2]),
    ],
    embed: [
      `Finds the row for this token and turns it into a list of numbers. This is the starting value of the residual stream.`,
      `1 token ID → ${D} numbers`,
    ],
    output: [
      'Compares the final vector with every vocabulary row to score possible next tokens.',
      `${D} numbers → 50,257 scores`,
    ],
    stack: [
      'Each layer reads the context, asks a few small networks for updates and passes the result onward. Zoom in on a sheet to open it.',
      `${N} spectral layers · ${E} experts each`,
    ],
    mix: [
      'The residual stream enters the block. Each sub-block reads a normalized copy and adds its result back here.',
      `${D} numbers`,
    ],
    norm1: [
      'Normalizes the residual stream before attention. The attention result is added back to the unnormalized stream.',
      `${D} numbers → ${D} numbers`,
    ],
    'projection-0': [
      'Builds the queries that ask which earlier tokens matter.',
      `${HEADS} queries of width ${D / HEADS}`,
    ],
    'projection-1': [
      'Gives this position a searchable key so future tokens can find it.',
      `${KV_HEADS} keys of width ${D / HEADS}`,
    ],
    'projection-2': [
      'Stores information from this token for later positions to read.',
      `${KV_HEADS} values of width ${D / HEADS}`,
    ],
    rope: [
      'Rotates query/key pairs by absolute position before the scores are computed. It has no learned weights.',
      `${D / HEADS} coordinates per head`,
    ],
    memory: [
      'Causal sliding-window attention: a query at p sees k only if k ≤ p and p − k < 128. A learnable temperature scales the queries; 8 query heads share 2 key/value heads.',
      `${HEADS} heads · ${pass.index + 1} visible positions`,
    ],
    attnOut: [
      'Combines the heads and brings their answer back to the residual width.',
      `${D} → ${D} numbers`,
    ],
    add1: [
      'Adds the attention output back to the residual stream. This is the first of two residual updates in the block.',
      `${D} numbers`,
    ],
    moeMix: ['Normalizes the updated residual stream before the mixture of experts.', `${D} numbers`],
    router: [
      `A ${E}-way linear router scores ${token}. Softmax gives the probabilities; the top ${K} are kept and renormalized to 100%.`,
      `Expert #${info.ids[0]} leads at ${pct(info.scores[0])}`,
    ],
    spectralEnc: [
      'The shared expert filters the hidden state in the Fourier domain and compresses it to a 128-value latent. Decoder reconstruction is an auxiliary loss.',
      `${D} → 128 numbers`,
    ],
    torusProj: [
      'Projects the token onto two torus angles, squashed with tanh to the [−π, π] range.',
      'φ₁ · φ₂',
    ],
    assign: [
      'Soft-assigns the token to the 8 torus nodes using circular distances at temperature 0.3. Node features mix learned embeddings with the token itself.',
      '8 node weights',
    ],
    torusGrid: [
      'The 8 nodes form a 2 × 4 torus grid, filtered by quaternion spectral layers in the Fourier domain.',
      '2 radial × 4 angular',
    ],
    message: [
      'Every torus edge rotates its source quaternion by a learned edge quaternion, then scatters the messages into the destination node.',
      '4 edge types',
    ],
    pool: [
      'Pools the 8 nodes with the assignment weights and reads out through 256 → 512 → 256.',
      `${D} numbers`,
    ],
    merge: [
      `Adds the shared torus answer to the weighted sum of the ${K} routed experts.`,
      `Shared ${pct(info.shared)} of the update`,
    ],
    collect: [
      'Adds the combined expert output back to the residual stream. This is the second residual update; the block output goes to the next layer.',
      layer === N ? 'Next · Final readout' : 'Next · Layer ' + two(layer + 1),
    ],
  }
  const [body, stat] = descriptions[id] || ['Choose this operation to inspect it.', '']
  return {
    title: titleFor(id, pass, layer),
    body,
    stat,
    eyebrow: ['next', 'token', 'output', 'embed', 'stack'].includes(id)
      ? 'Model view'
      : 'Layer ' + two(layer),
    meta: '',
  }
}

export class HoverLabel {
  constructor(el, view) {
    this.el = el
    this.view = view
    this.screenPoint = new Vector3()
  }
  hide() {
    this.id = null
    this.el.hidden = true
    this.el.removeAttribute('data-part')
    this.view.labels.avoid(null)
  }
  show(id) {
    const now = performance.now()
    // Let a settled card fly out, while a quick sweep through neighboring
    // sheets keeps the text readable without restarting at zero opacity.
    const fresh = !this.id || now - this.shownAt > 180
    this.id = id
    this.shownAt = now
    this.refresh(fresh)
  }
  refresh(fresh = false) {
    if (!this.id) return
    const v = this.view
    const id = this.id === 'stack' && v.current ? 'layer-' + v.current : this.id
    const expanded = v.detail && id === 'layer-' + v.focus
    const primary = expanded ? v.detail.byId.get('mix') : v.model.byId.get(id)
    const part =
      primary || (id === 'stack' ? v.model.byId.get('layer-' + Math.ceil(N / 2)) : v.detail?.byId.get(id))
    if (!part) return this.hide()
    this.target = part
    const detail = explain(id, v.pass, v.focus, v.example)
    const card = this.el
    card.dataset.part = id
    card.style.setProperty('--tone', part.color)
    card.classList.toggle('instant', v.reduce)
    if (fresh || !this.panel) {
      card.innerHTML = `<svg class="tether" aria-hidden="true">
          <path pathLength="1"></path><circle r="7" class="pin-halo"></circle><circle r="3" class="pin"></circle>
        </svg>
        <div class="tip-card">
          <div class="tip-meta"><span></span><span></span></div>
          <strong></strong><p></p>
          <div class="tip-fact"></div>
        </div>`
      this.panel = card.querySelector('.tip-card')
      this.path = card.querySelector('path')
      this.pins = card.querySelectorAll('circle')
    }
    // Keep the same animated box when sweeping across a stack of thin faces.
    // Updating its content in place preserves the progress of the transition.
    const field = s => this.panel.querySelector(s)
    field('.tip-meta span:first-child').textContent = detail.eyebrow
    field('.tip-meta span:last-child').textContent = detail.meta
    field('strong').textContent = detail.title
    field('p').textContent = detail.body
    const stat = field('.tip-fact')
    stat.innerHTML = icon(detail.weights ? 'Grid2x2' : 'Activity', 14)
    stat.append(detail.stat)
    card.hidden = false
    this.position()
  }
  position() {
    if (!this.id || !this.panel) return
    const { w, h, scale, camera, labels } = this.view
    const pose = this.target.pose
    // The pin is a point on the actual animated sheet. Extend a camera-facing
    // label from it in world space, then project both to the overlay. Clamp
    // the readable text independently at the edge of a small screen.
    const center = this.view.screen(pose.x, pose.y, pose.z)
    const card = this.panel
    const width = card.offsetWidth,
      height = card.offsetHeight
    const side = center.x >= w / 2 ? -1 : 1
    const sideRoom = (side > 0 ? w - center.x : center.x) - width
    const horizontal = sideRoom >= 40
    const below = !horizontal && center.y < h / 2
    const up = horizontal || below ? 1 : -1
    const anchor = new Vector3(pose.x, pose.y + up * pose.h * 0.43, pose.z)
    // At high magnification the nominal pin may be off screen. Move it along
    // the face's own depth and height axes to a visible point on that sheet.
    const pxPerDepth = this.view.screen(pose.x, pose.y, pose.z + 1).x - center.x
    if (Math.abs(pxPerDepth) > 0.001) {
      const dz = (clamp(center.x, 14, w - 14) - center.x) / pxPerDepth
      anchor.z += clamp(dz, -pose.d * 0.49, pose.d * 0.49)
    }
    const topY = this.view.screen(anchor.x, anchor.y, anchor.z).y
    const pxPerHeight = this.view.screen(pose.x, pose.y + 1, pose.z).y - center.y
    const dy = (clamp(topY, 16, h - 16) - topY) / pxPerHeight
    anchor.y = clamp(anchor.y + dy, pose.y - pose.h * 0.49, pose.y + pose.h * 0.49)
    const pin = this.view.screen(anchor.x, anchor.y, anchor.z)
    const reach = horizontal ? Math.min(74, Math.max(26, sideRoom * 0.53)) : 0
    const endpoint = anchor
      .clone()
      .addScaledVector(
        this.screenPoint.setFromMatrixColumn(camera.matrixWorld, 0),
        horizontal ? (side * (reach + width / 2)) / scale : 0,
      )
    const lift = horizontal ? 44 : (below ? -1 : 1) * (height / 2 + 40)
    endpoint.addScaledVector(this.screenPoint.setFromMatrixColumn(camera.matrixWorld, 1), lift / scale)
    const pos = this.view.screen(endpoint.x, endpoint.y, endpoint.z)
    const x = clamp(pos.x - width / 2, 7, w - width - 7)
    const y = clamp(pos.y - height / 2, 7, h - height - 7)
    const endX = horizontal ? (side > 0 ? x : x + width) : clamp(pin.x, x + 16, x + width - 16)
    const endY = horizontal ? y + height * 0.54 : below ? y : y + height
    const midX = horizontal ? mix(pin.x, endX, 0.48) : endX
    const midY = horizontal ? endY : mix(pin.y, endY, 0.5)
    this.path.setAttribute('d', `M ${pin.x} ${pin.y} L ${midX} ${midY} L ${endX} ${endY}`)
    for (const c of this.pins) {
      c.setAttribute('cx', pin.x)
      c.setAttribute('cy', pin.y)
    }
    card.style.left = x + 'px'
    card.style.top = y + 'px'
    card.style.transformOrigin = `${endX - x}px ${endY - y}px`
    card.style.setProperty('--fly', pin.x - endX + 'px')
    card.style.setProperty('--rise', pin.y - endY + 'px')
    card.style.setProperty('--tilt', side * 19 + 'deg')
    labels.avoid({ left: x, right: x + width, top: y, bottom: y + height })
  }
}
