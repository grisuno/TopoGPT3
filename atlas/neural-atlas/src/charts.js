import { num, esc, pct, clean, clamp } from './model.js'
import { colorValue } from './probes.js'

export function wave(values, bars = 116) {
  // Keep both signs in each bin. An outlier should not hide every other bar.
  const positive = [],
    negative = []
  for (let i = 0; i < bars; i++) {
    const part = values.subarray(
      Math.floor((i * values.length) / bars),
      Math.floor(((i + 1) * values.length) / bars),
    )
    positive.push(Math.max(0, ...part))
    negative.push(-Math.min(0, ...part))
  }
  const peak = [...positive, ...negative].sort((a, b) => a - b)[Math.floor(bars * 1.97)] || 1
  let lines = ''
  for (let i = 0; i < bars; i++) {
    const x = i * 3 + 0.5
    const up = clamp(positive[i] / peak, 0, 1) * 47,
      down = clamp(negative[i] / peak, 0, 1) * 47
    lines += `<rect x="${x}" y="${49 - up}" width="2" height="${up}" rx=".9" fill="#59e9d9" opacity="${0.54 + up / 100}"/><rect x="${x}" y="51" width="2" height="${down}" rx=".9" fill="#a28bff" opacity="${0.54 + down / 100}"/>`
  }
  return `<svg viewBox="0 0 ${bars * 3} 100" preserveAspectRatio="none" aria-label="Signed vector peaks across ${num(values.length)} dimensions" role="img"><path d="M0,50 H${bars * 3}" stroke="#354054"/>${lines}</svg>`
}

const ramp = Array.from({ length: 511 }, (_, i) => colorValue(i - 255, 255))
export function drawGrid(canvas, values) {
  const ctx = canvas.getContext('2d')
  const cols = values.length >= 1024 ? 64 : 32
  const magnitudes = Float32Array.from(values, Math.abs).sort()
  const bound = magnitudes[Math.floor(values.length * 0.98)] || magnitudes.at(-1) || 1
  ctx.clearRect(0, 0, canvas.width, canvas.height)
  for (let i = 0; i < values.length; i++) {
    ctx.fillStyle = ramp[255 + clamp(Math.round((values[i] * 255) / bound), -255, 255)]
    ctx.fillRect(i % cols, Math.floor(i / cols), 1, 1)
  }
}

export function chanceRows(choices) {
  return choices
    .map(
      ([id, t, p]) => `
    <div class="chance" title="${esc(t)} · ID ${id} · ${(p * 100).toFixed(4)}%">
      <b>${esc(clean(t))}</b><div class="prob-bar"><div style="width:${p * 100}%"></div></div><span>${pct(p)}</span>
    </div>`,
    )
    .join('')
}
