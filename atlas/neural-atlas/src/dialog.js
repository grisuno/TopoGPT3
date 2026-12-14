import { recordingPanel } from './recordings.js'
import { icon } from './icons.js'
import { A, M, STAGES, FINAL, K } from './model.js'
import { flowPanel } from './flow.js'
import { matrixPanel } from './matrices.js'
import { mathPanel } from './math.js'
import { vectorPanel, probabilitiesPanel } from './probes.js'
import { attentionPanel, expertPanel, residualPanel } from './layers.js'
import { aboutPanel, guidePanel, settingsPanel } from './guide.js'

const pages = {
  flow: flowPanel,
  record: recordingPanel,
  guide: guidePanel,
  settings: settingsPanel,
  about: aboutPanel,
  vector: vectorPanel,
  probs: probabilitiesPanel,
  math: mathPanel,
  matrices: matrixPanel,
  attention: attentionPanel,
  experts: expertPanel,
  residual: residualPanel,
}
const aliases = {
  token: ['vector', {}],
  next: ['probs', {}],
  output: ['matrices', { key: 'lm_head' }],
  embed: ['matrices', { key: 'embed_tokens' }],
  layerHelp: ['guide', { page: 1 }],
  router: ['experts', {}],
  memory: ['attention', {}],
  mix: ['residual', {}],
  collect: ['residual', {}],
  moeMix: ['matrices', { key: 'topo_brain.router' }],
  shared: ['experts', { rank: K }],
}
export function makeDialog({ scene, playing, seek, read, navigate, choose }) {
  const el = document.querySelector('#modal')
  let route,
    page,
    opt,
    history = [],
    before
  const jump = stage => seek(read().frame.index * STAGES + stage)
  function render(keep = false) {
    const scroller = el.querySelector('.dialog-body')
    const lastScroll = keep && scroller ? scroller.scrollTop : 0
    const active = document.activeElement
    const selector = Object.entries(active?.dataset || {}).find(([attr]) =>
      ['select', 'tab', 'rank', 'stream', 'coordinate', 'head', 'temp', 'toggle'].includes(attr),
    )
    page?.dispose?.()
    page = pages[route](read(), opt)
    el.className = 'dialog-' + route
    el.innerHTML = `<div class="dialog-shell">
      <div class="dialog-top">
        ${history.length ? `<button class="square back-page" data-do="back" aria-label="Back">${icon('ArrowLeft', 18)}</button>` : ''}
        <div><span class="eyebrow">${page.kicker}</span><h2 id="dialog-title">${page.title}</h2></div>
        <button data-do="close" class="square close" aria-label="Close" title="Close (Esc)" autofocus>${icon('X', 20)}</button>
      </div>
      <div class="dialog-body">${page.body}</div></div>`
    page.mount?.(el, () => {
      el.close()
      choose('custom')
      playing(true)
    })
    if (!el.open) el.showModal()
    const focus = keep && selector ? el.querySelector(`[data-${selector[0]}="${selector[1]}"]`) : null
    ;(focus || el.querySelector('.close')).focus({ preventScroll: true })
    el.querySelector('.dialog-body').scrollTop = lastScroll
  }
  function open(name, options = {}, replace = false) {
    if (!el.open) {
      playing(false)
      before = document.activeElement
      history = []
    } else if (!replace) {
      history.push({ route, opt, scroll: el.querySelector('.dialog-body').scrollTop })
    }
    const [key, defaults] = aliases[name] ?? [name, {}]
    route = key
    opt = { ...defaults, ...options }
    if (route === 'matrices' && !opt.key && history.length) {
      const last = history.at(-1).route
      opt.key = {
        residual: 'attn.q_proj',
        experts: 'topo_brain.router',
        vector: read().frame.stage === 0 ? 'embed_tokens' : read().frame.stage === FINAL ? 'lm_head' : null,
      }[last]
    }
    render()
  }
  function back() {
    const previous = history.pop()
    if (!previous) return el.close()
    route = previous.route
    opt = previous.opt
    render()
    el.querySelector('.dialog-body').scrollTop = previous.scroll
  }
  el.addEventListener('close', () => {
    page?.dispose?.()
    if (before && before.isConnected) before.focus({ preventScroll: true })
  })
  el.addEventListener('click', event => {
    event.stopPropagation()
    if (event.target === el) {
      el.close()
      return
    }
    const button = event.target.closest('button')
    if (!button) return
    const data = button.dataset
    if (data.product) return open('math', { product: data.product })
    if (data.matrix) return open('matrices', { key: data.matrix })
    if (data.follow) {
      jump(A(+data.follow))
      return render()
    }
    if (data.open === 'embedVector') {
      jump(0)
      return open('vector')
    }
    if (data.open) return open(data.open)
    if (data.replace) return open(data.replace, {}, true)
    if (data.navigate) {
      el.close()
      navigate(data.navigate)
      return
    }
    if (data.toggle) {
      if (data.toggle === 'labels') scene.setLabels(!scene.showLabels)
      if (data.toggle === 'reduce') {
        scene.reduce = !scene.reduce
        scene.dirty = true
      }
      button.setAttribute('aria-checked', data.toggle === 'labels' ? scene.showLabels : scene.reduce)
      return
    }
    for (const [attr, field] of Object.entries({
      tab: 'page',
      temp: 'temp',
      head: 'head',
      stream: 'stream',
      rank: 'rank',
      coordinate: 'channel',
    })) {
      if (data[attr] != null) {
        opt[field] = +data[attr]
        render(true)
        return
      }
    }
    switch (data.do) {
      case 'close':
        el.close()
        break
      case 'back':
        back()
        break
      case 'earlier':
        jump(Math.max(0, read().frame.stage - 1))
        render(true)
        break
      case 'later':
        jump(Math.min(FINAL, read().frame.stage + 1))
        render(true)
        break
      case 'csv':
        page.csv?.()
        break
    }
  })
  el.addEventListener('change', event => {
    const { value, dataset } = event.target
    const { frame } = read()
    if (dataset.select === 'token') seek(+value * STAGES + frame.stage)
    else if (dataset.select === 'stage') jump(+value)
    else if (dataset.select === 'layer') jump(route === 'experts' ? M(+value) : A(+value))
    else if (dataset.select === 'product') {
      opt.product = value
      opt.dim = undefined
    } else if (dataset.select === 'matrix') {
      opt.key = value
      opt.cell = 0
    } else return
    render(true)
  })
  return { open, isOpen: () => el.open }
}
