import { liveKey } from './recordings.js'
import { icon } from './icons.js'
import { examples, esc, NAMES, two, N, A, sparse, FINAL, STAGES } from './model.js'

const speeds = [0.05, 0.1, 0.25, 0.5, 1, 2, 4, 8]
const units = { token: 'Token', word: 'Word', layer: 'Layer', operation: 'Operation' }

export function attachMenus({ state, playing, read, choose, seek, record, join }) {
  const el = document.querySelector('#popover')
  let trigger = null
  let wasPlaying = false
  function close(focus = false, resume = false) {
    if (!trigger) return
    trigger.setAttribute('aria-expanded', 'false')
    if (focus) trigger.focus({ preventScroll: true })
    trigger = null
    el.hidden = true
    if (resume && wasPlaying) playing(true)
  }
  function place() {
    if (!trigger) return
    const r = trigger.getBoundingClientRect(),
      gap = 9
    const max = window.innerWidth - el.offsetWidth - gap
    el.style.left = Math.max(gap, Math.min(max, r.left)) + 'px'
    const above = r.top > el.offsetHeight + gap
    const top = above
      ? r.top - el.offsetHeight - gap
      : Math.min(r.bottom + gap, innerHeight - el.offsetHeight - gap)
    el.style.top = Math.max(gap, top) + 'px'
  }
  function open(btn) {
    if (trigger === btn) return close(true, true)
    close(false, true)
    wasPlaying = state.playing
    playing(false)
    trigger = btn
    btn.setAttribute('aria-expanded', 'true')
    const { frame } = read()
    const option = (val, label, active, note = '') =>
      `<button data-val="${val}" class="${active ? 'active' : ''}" aria-pressed="${active}"><span>${label}${note ? '<small>' + note + '</small>' : ''}</span>${active ? icon('Check', 15) : ''}</button>`
    let title = '',
      body = ''
    switch (btn.dataset.popup) {
      case 'examples':
        title = 'Recorded prompts'
        body = Object.entries(examples)
          .map(([key, ex]) =>
            option(
              key,
              esc(ex.prompt),
              state.example === key,
              NAMES[key] + ' · ' + ex.steps.length + ' tokens',
            ),
          )
          .join('')
        body += `<button class="record-link" data-val="local-record">${liveKey() ? 'Record a prompt' : 'Local recordings'} ${icon(liveKey() ? 'Activity' : 'FileText', 15)}</button>`
        break
      case 'speeds':
        title = 'Playback speed'
        body = speeds.map(n => option(n, n + '×', n === state.speed)).join('')
        break
      case 'steps':
        title = 'Step by'
        body = Object.keys(units)
          .map(key =>
            option(
              key,
              units[key],
              key === state.step,
              {
                token: 'Move to the next token',
                word: 'Group pieces between spaces',
                layer: 'Visit each decoder layer',
                operation: 'Separate attention and experts',
              }[key],
            ),
          )
          .join('')
        break
      case 'layers':
        title = 'Jump to a stage'
        body = option(0, 'Token embedding', frame.stage === 0)
        body +=
          '<div class="layer-grid">' +
          Array.from(
            { length: N },
            (_, i) =>
              `<button data-val="${A(i + 1)}" aria-label="Layer ${i + 1}" class="${sparse(i + 1) ? 'sparse ' : ''}${frame.stage > 0 && frame.stage < FINAL && frame.layer === i + 1 ? 'active' : ''}">${two(i + 1)}</button>`,
          ).join('') +
          '</div>'
        body += '<div class="layer-key"><span>TopoGPT3 spectral decoder</span></div>'
        body += option(FINAL, 'Final readout', frame.stage === FINAL)
        break
    }
    el.innerHTML = `<span class="eyebrow">${title}</span>${body}`
    el.hidden = false
    place()
    const selected = el.querySelector('button.active') || el.querySelector('button')
    selected.focus({ preventScroll: true })
    el.scrollTop = Math.max(0, selected.offsetTop - el.clientHeight / 2)
  }
  el.addEventListener('click', e => {
    const btn = e.target.closest('[data-val]')
    if (!btn || !trigger) return
    const val = btn.dataset.val
    const type = trigger.dataset.popup
    if (type === 'speeds') {
      state.speed = +val
      trigger.querySelector('span').textContent = val + '×'
    } else if (type === 'steps') {
      state.step = val
      if (val === 'word') join()
      document.querySelector('#unit-name').textContent = units[val]
      for (const [key, label] of [
        ['back', 'Previous'],
        ['next', 'Next'],
      ]) {
        const step = document.querySelector('[data-action="' + key + '"]')
        step.setAttribute('aria-label', label + ' ' + val)
        step.title = label + ' ' + val + (key === 'back' ? ' (←)' : ' (→)')
      }
    } else if (type === 'examples') {
      if (val === 'local-record') {
        close(true)
        record()
        return
      }
      choose(val)
    } else if (type === 'layers') {
      seek(read().frame.index * STAGES + Number(val))
    }
    close(true, type === 'speeds' || type === 'steps')
  })
  document.addEventListener('pointerdown', e => {
    if (trigger && !el.contains(e.target) && !trigger.contains(e.target)) close(false, true)
  })
  el.addEventListener('keydown', e => {
    const items = Array.from(el.querySelectorAll('button'))
    const idx = items.indexOf(document.activeElement)
    const dx = e.key === 'ArrowLeft' ? -1 : e.key === 'ArrowRight' ? 1 : 0
    const dy = e.key === 'ArrowUp' ? -1 : e.key === 'ArrowDown' ? 1 : 0
    if (dx || dy) {
      const stride = document.activeElement.closest('.layer-grid') ? 8 : 1
      items[(idx + dx + dy * stride + items.length) % items.length].focus()
    } else if (e.key === 'Escape') close(true, true)
    else if (e.key === 'Tab') {
      close(true, true)
      return
    } else return
    e.stopPropagation()
    e.preventDefault()
  })
  window.addEventListener('resize', place)
  window.addEventListener('scroll', place, { passive: true })
  return { open, close }
}
