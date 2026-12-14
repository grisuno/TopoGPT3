import { icon } from './icons.js'
import { clean, esc, two, pct, vectorFor, stageName, A, M, N, K, E, D, HEADS } from './model.js'
import { wave } from './charts.js'

export function miniRouter(info) {
  const selected = new Map(Array.from(info.ids, (id, i) => [id, i]))
  const cols = Math.min(E, 16)
  const dots = Array.from(info.router, (logit, i) => {
    const rank = selected.get(i)
    const active = rank !== undefined
    const color = active ? (rank === 0 ? '#ffd991' : '#bd9bff') : '#364056'
    const x = (i % cols) * 6,
      y = Math.floor(i / cols) * 6
    return `<rect x="${x}" y="${y}" width="4.3" height="4.3" rx="1.1" fill="${color}"/>`
  })
  return `<svg viewBox="0 0 95 95" class="mini-router" role="img" aria-label="${K} highlighted entries in a ${E}-expert map">${dots.join('')}</svg>`
}

export function layerInspector(pass, frame, cursor) {
  const info = pass.layers[cursor - 1]
  const title = 'Grouped-query attention'
  const blurb = HEADS + ' heads read ' + (frame.index + 1) + ' token' + (frame.index ? 's' : '')
  const focusStage = frame.stage === A(cursor) ? 'Attention' : frame.stage === M(cursor) ? 'Experts' : null
  return `<div class="ins-head"><h2>${icon('Layers', 18)}Layer inspector</h2>
    <button data-action="panel" class="square" aria-label="Hide inspector" title="Hide inspector">${icon('PanelRightClose', 17)}</button></div>
    <div class="ins-block layer-block">
      <div class="layer-step">
        <button data-action="prevLayer" aria-label="Previous layer" class="square" ${cursor === 1 ? 'disabled' : ''}>${icon('ChevronLeft', 16)}</button>
        <button data-popup="layers" class="layer-index" aria-label="Choose layer" aria-expanded="false">Layer ${two(cursor)} <span>/ ${N}</span> ${icon('ChevronDown', 15)}</button>
        <button data-action="nextLayer" aria-label="Next layer" class="square" ${cursor === N ? 'disabled' : ''}>${icon('ChevronRight', 16)}</button>
      </div>
      <button class="vector-preview layer-vector" data-action="vector" aria-label="Open layer vector">
        <span class="ins-line"><span class="ins-title">${esc(clean(pass.text))}</span><span class="mini-link">${focusStage || stageName(frame.stage)} · ${D} ${icon('Maximize2', 12)}</span></span>
        <span class="wave">${wave(vectorFor(pass, frame.stage), 96)}</span>
      </button>
    </div>
    <div class="ins-block layer-info">
      <button class="detail-link" data-action="attention"><span>${icon('Waypoints', 17)}${title}</span><b>${icon('ArrowUpRight', 16)}</b></button>
      <span class="note">${blurb}</span>
    </div>
    <div class="ins-block layer-info">
      <button class="detail-link" data-action="experts"><span>${icon('Grid2x2', 16)}Expert routing</span><b>${icon('ArrowUpRight', 16)}</b></button>
      <button data-action="experts" class="expert-thumb">
        ${miniRouter(info)}
        <span><strong>${K} <span class="muted">/ ${E}</span></strong><small>routed + 1 shared</small><small class="winner">#${info.ids[0]} · ${pct(info.scores[0])}</small></span>
      </button>
    </div>
    <div class="layer-actions">
      <button class="wide-action" data-action="flow">${icon('Workflow', 16)}Matrix flow</button>
      <button class="outline-button" data-action="matrices" aria-label="Explore matrices">${icon('Grid3x3', 15)}Matrices</button>
    </div>`
}
