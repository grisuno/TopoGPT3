import { icon } from './icons.js'
import {
  num,
  clean,
  parts,
  esc,
  two,
  clamp,
  STAGES,
  FINAL,
  stageName,
  vectorFor,
  sum,
  VOCAB,
  D,
  N,
} from './model.js'

export const signed = (n, d = 5) => (n < 0 ? '−' : '+') + Math.abs(n).toFixed(d)
const option = (value, label, on) => `<option value="${value}" ${on ? 'selected' : ''}>${label}</option>`
const text = t => esc(clean(t))
export const tokenSelect = (ex, index) => `<label class="select-label">Token
  <select data-select="token">${ex.steps.map((step, i) => option(i, two(i + 1) + ' · ' + text(step.text), index === i)).join('')}</select></label>`
export const miniStat = (title, value, color = '') =>
  `<div class="stat"><span>${title}</span><strong style="color:${color}">${value}</strong></div>`
export const readout = (label, value) => `<div class="readout"><span>${label}</span><b>${value}</b></div>`
export const go = (page, label, ico = 'ArrowRight') =>
  `<button class="inline-button" data-open="${page}">${label} ${icon(ico, 15)}</button>`
export const csv = label =>
  `<button class="outline-button" data-do="csv">${icon('Download', 15)} ${label}</button>`
export function download(filename, rows) {
  const url = URL.createObjectURL(new Blob([rows.join('\n') + '\n'], { type: 'text/csv;charset=utf-8' }))
  const link = document.createElement('a')
  link.href = url
  link.download = filename + '.csv'
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 5000)
}

export function colorValue(x, max) {
  const color = x < 0 ? [168, 134, 255] : [75, 241, 218]
  const base = [27, 36, 52]
  const t = clamp(Math.abs(x) / (max || 1), 0, 1) ** 0.7
  return 'rgb(' + base.map((v, i) => Math.round(v + t * (color[i] - v))).join(',') + ')'
}
export function heatLegend(clip) {
  return `<div class="heat-legend"><span>−${clip.toPrecision(3)}</span><i></i><span>+${clip.toPrecision(3)}</span></div>`
}
export function heatmap(data, cols, label, id = 'heat') {
  const rows = Math.ceil(data.length / cols)
  const sorted = Array.from(data, Math.abs).sort((a, b) => a - b)
  const clip = sorted[Math.floor(0.98 * sorted.length)] || sorted.at(-1) || 1
  return `<div class="heat-wrap" style="--cols:${cols};--rows:${rows}">
    <canvas id="${id}" tabindex="0" role="slider" aria-valuemin="0" aria-valuemax="${data.length - 1}" aria-valuenow="0" aria-label="${label}. Arrow keys change the selected cell." data-clip="${clip}" data-cols="${cols}"></canvas>
    <span class="heat-focus"></span></div>`
}
export function attachHeat(panel, data, selected, onPick, id = 'heat') {
  const canvas = panel.querySelector('#' + id)
  const cols = Number(canvas.dataset.cols)
  const rows = Math.ceil(data.length / cols)
  const unit = 24
  const clip = Number(canvas.dataset.clip)
  const g = canvas.getContext('2d')
  canvas.width = cols * unit
  canvas.height = rows * unit
  for (let i = 0; i < data.length; i++) {
    g.fillStyle = colorValue(data[i], clip)
    g.fillRect((i % cols) * unit + 1, Math.floor(i / cols) * unit + 1, unit - 2, unit - 2)
  }
  const box = canvas.nextElementSibling
  let cursor = -1
  function pick(n) {
    const i = clamp(n, 0, data.length - 1)
    if (i === cursor) return
    cursor = i
    canvas.setAttribute('aria-valuenow', i)
    canvas.setAttribute('aria-valuetext', `${i}, ${data[i]}`)
    box.style.transform = `translate(${(i % cols) * 100}%,${Math.floor(i / cols) * 100}%)`
    onPick(i)
  }
  const update = e => {
    const r = canvas.getBoundingClientRect()
    const x = clamp(Math.floor((cols * (e.clientX - r.left)) / r.width), 0, cols - 1)
    const y = clamp(Math.floor((rows * (e.clientY - r.top)) / r.height), 0, rows - 1)
    pick(y * cols + x)
  }
  canvas.addEventListener('pointermove', update)
  canvas.addEventListener('pointerdown', update)
  canvas.addEventListener('keydown', e => {
    const delta = {
      ArrowUp: -cols,
      ArrowDown: cols,
      ArrowLeft: -1,
      ArrowRight: 1,
      Home: -data.length,
      End: data.length,
    }[e.key]
    if (delta) {
      e.preventDefault()
      pick(cursor + delta)
    }
  })
  pick(selected)
  return pick
}

function historyChart(pass, dim, stage, experts) {
  const series = [
    pass.embed[dim],
    ...pass.layers.map(l => (experts ? l.moe[dim] : l.attention[dim])),
    pass.output[dim],
  ]
  const mx = Math.max(...series.map(Math.abs)) || 1
  const step = 420 / series.length
  const marks = series
    .map((v, i) => {
      const y = (Math.abs(v) / mx) * 32
      const focus =
        (i === 0 && stage === 0) ||
        (i === series.length - 1 && stage === FINAL) ||
        (stage !== FINAL && stage > 0 && i === Math.ceil(stage / 2))
      return `<rect x="${i * step + 1}" y="${v >= 0 ? 34 - y : 36}" width="${step - 2}" height="${Math.max(0.6, y)}" rx="1.4" fill="${v >= 0 ? '#5be9d6' : '#ad96ff'}" opacity="${focus ? 1 : 0.62}" ${focus ? 'stroke="white"' : ''}><title>${i === 0 ? 'Embedding' : i === series.length - 1 ? 'Readout' : 'Layer ' + i} · ${signed(v)}</title></rect>`
    })
    .join('')
  return `<svg class="history" viewBox="0 0 420 70" preserveAspectRatio="none" role="img" aria-label="Dimension ${dim} at the embedding, ${N} ${experts ? 'expert' : 'attention'} inputs and final readout"><path d="M0 35H420" stroke="#39475c"/>${marks}</svg>`
}

export function vectorPanel(ctx, opt) {
  const { pass, frame, ex } = ctx
  const { index, stage } = frame
  const vec = opt.ple ? pass.ple : vectorFor(pass, stage)
  const experts = !opt.ple && frame.kind === 'moe'
  const mean = sum(vec) / vec.length
  const norm = Math.sqrt(vec.reduce((a, b) => a + b * b, 0))
  const selected = opt.dim ?? 0
  return {
    title: 'Inside the token vector',
    kicker: text(pass.text) + '  /  ID ' + pass.id,
    body: `<div class="dialog-tools">
      ${tokenSelect(ex, index)}
      ${
        opt.ple
          ? '<strong>Combined n-gram lookup</strong>'
          : `<label class="select-label">Stage
        <select data-select="stage">${Array.from({ length: STAGES }, (_, i) => option(i, stageName(i), stage === i)).join('')}</select></label>
      <div class="button-pair"><button class="square" data-do="earlier" aria-label="Previous operation" ${!stage ? 'disabled' : ''}>${icon('ChevronLeft')}</button><button class="square" data-do="later" aria-label="Next operation" ${stage === FINAL ? 'disabled' : ''}>${icon('ChevronRight')}</button></div>`
      }
      ${csv('CSV')}
    </div>
    <p>${opt.ple ? 'The memory-token rows join end to end. The model uses this vector as context for long sequences.' : stage === 0 ? 'The token ID selects a row of the embedding table. The same ID always starts with the same vector, before context changes it.' : stage === FINAL ? 'The final norm produces this vector. A dot product with each output row gives the next-token scores.' : stage % 2 ? `This is the ${D}-value input to attention after the pre-attention norm.` : 'After the attention update, the torus brain and router produce this input for the experts.'}</p>
    <div class="heat-header"><span class="ins-title">${D >= 1024 ? '64 × 32' : '32 × 8'} · All ${D} values</span><span class="heat-tip">Point or tap to inspect</span></div>
    ${heatmap(vec, D >= 1024 ? 64 : 32, 'Token vector')}
    <div class="heat-header"><label class="probe-index">Dimension <input id="dim" type="number" min="0" max="${D - 1}" value="${selected}"><b id="read-value"></b></label><span id="vector-legend"></span></div>
    <div class="stat-grid">${miniStat('Minimum', signed(Math.min(...vec), 4), 'var(--violet)')}${miniStat('Mean', signed(mean, 5))}${miniStat('Maximum', signed(Math.max(...vec), 4), 'var(--teal)')}${miniStat('L₂ norm', norm.toFixed(4))}</div>
    <section class="sub-section"><h3>Follow dimension <span id="coordinate"></span> through the model</h3>
      <div id="history"></div>
      <div class="axis"><span>Embedding</span><span>${N} ${experts ? 'expert' : 'attention'} inputs</span><span>Readout</span></div></section>
    <p class="fine">Dimensions are numbered 0–${D - 1}, from left to right in each row. Color saturates at the 98th percentile of absolute values. Numbers are rounded to half precision for replay.</p>
    <div class="sub-actions">${go('matrices', 'Explore the weights')}${go('math', 'Compute a logit')}</div>`,
    mount(root) {
      const input = root.querySelector('#dim')
      const pick = attachHeat(root, vec, selected, i => {
        opt.dim = i
        input.value = i
        root.querySelector('#read-value').textContent = signed(vec[i], 7)
        root.querySelector('#read-value').style.color = vec[i] < 0 ? 'var(--violet)' : 'var(--teal)'
        root.querySelector('#coordinate').textContent = i
        root.querySelector('#history').innerHTML = historyChart(pass, i, opt.ple ? -1 : stage, experts)
      })
      input.onchange = () => {
        pick(Math.round(+input.value))
        input.value = opt.dim
      }
      root.querySelector('#vector-legend').innerHTML = heatLegend(+root.querySelector('#heat').dataset.clip)
    },
    csv() {
      download(`TopoGPT3-token-${index + 1}-${pass.id}-${opt.ple ? 'ple' : stage}`, [
        'dimension,value',
        ...Array.from(vec, (v, i) => i + ',' + v),
      ])
    },
  }
}

export function temperatureChoices(pass, index) {
  const t = [0.5, 1, 1.5, 2][index]
  return pass.choices.map(([id, txt, prob, logit]) => [
    id,
    txt,
    Math.exp((logit - pass.choices[0][3]) / t) / pass.partition[index],
    logit,
  ])
}
export function probabilitiesPanel({ pass, frame, ex }, opt) {
  const temp = opt.temp ?? 1
  const choices = temperatureChoices(pass, temp)
  const rest = clamp(1 - sum(choices.map(x => x[2])), 0, 1)
  const [id, picked] = choices[0]
  const prompt = frame.index < ex.count - 1
  const last = frame.index === ex.steps.length - 1
  return {
    title: 'Which token comes next?',
    kicker: 'Prediction after “' + text(pass.text) + '”',
    body: `<p>The output matrix scores ${num(VOCAB)} vocabulary slots. Softmax turns these raw scores, called logits, into probabilities that sum to one.</p>
      <div class="dialog-tools temperature">${tokenSelect(ex, frame.index)}
      <div class="choice-group"><span>Temperature</span><div class="segmented">${[0.5, 1, 1.5, 2].map((n, i) => `<button data-temp="${i}" aria-pressed="${temp === i}">${n.toFixed(1)}</button>`).join('')}</div></div></div>
      <div class="score-table"><div class="score-row score-header"><span>Token</span><span>ID</span><span>Logit</span><span>Probability</span></div>
      ${choices.map(([k, txt, p, l], i) => `<div class="score-row ${i === 0 ? 'best' : ''}"><strong title="${esc(parts(txt))}">${esc(parts(txt))}</strong><span>${k}</span><span>${l.toFixed(3)}</span><div><i style="--v:${p * 100}%"></i><b>${(p * 100).toFixed(2)}%</b></div></div>`).join('')}
      <div class="score-row other"><span>All other slots</span><div><i style="--v:${rest * 100}%"></i><b>${(rest * 100).toFixed(2)}%</b></div></div></div>
      <p class="callout-note">${prompt ? `The prompt supplies <b>${text(ex.steps[frame.index + 1].text)}</b> next. During prompt processing the model’s best guess can differ from the text it reads.` : last ? `The example ends here. <b>${text(picked)}</b> is the model’s top guess for a further token.` : `Greedy decoding selects <b>${text(picked)}</b> (ID ${id}). This token is appended to the text and becomes the next input.`}</p>
      <p class="fine">A lower temperature concentrates probability on high scores. Here you can change the distribution while the recorded greedy sequence stays fixed. The chart in Model view uses 1.0. The symbol ␣ represents a space.</p>
      <div class="sub-actions">${go('output', 'Inspect the LM head')}${go('math', 'Calculate the top logit')}</div>`,
  }
}
