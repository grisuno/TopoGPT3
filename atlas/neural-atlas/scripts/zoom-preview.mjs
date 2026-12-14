// Optional preview. Drive the standalone viewer with normal mouse events and
// sample its animation clock at fixed intervals, including the CSS transitions.
// Requires Playwright Chromium and an ffmpeg build with libx264 on PATH.
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { mkdir, writeFile } from 'node:fs/promises'
import { pathToFileURL } from 'node:url'
import { chromium } from 'playwright'
import { prepare, arrange, fitScale } from '../src/unfold.js'
import { makeNetwork } from '../src/network.js'

const fps = 30
const stills = new Map([
  [7, 'overview'],
  [80, 'callout'],
  [121, 'expanding'],
  [149, 'expanded'],
  [196, 'operation'],
  [261, 'isolated'],
  [338, 'neighbor'],
  [418, 'changed'],
  [485, 'returned'],
])
await mkdir('artifacts', { recursive: true })
const browser = await chromium.launch({ args: ['--enable-unsafe-swiftshader'] })
const encoder = spawn(
  'ffmpeg',
  [
    '-loglevel',
    'error',
    '-y',
    '-f',
    'image2pipe',
    '-framerate',
    String(fps),
    '-vcodec',
    'png',
    '-i',
    'pipe:0',
    '-an',
    '-c:v',
    'libx264',
    '-pix_fmt',
    'yuv420p',
    '-crf',
    '16',
    '-preset',
    'medium',
    '-movflags',
    '+faststart',
    'artifacts/zoom.mp4',
  ],
  { stdio: ['pipe', 'ignore', 'inherit'] },
)
const finished = once(encoder, 'close')
try {
  const page = await browser.newPage({
    viewport: { width: 1440, height: 900 },
    deviceScaleFactor: 1,
    offline: true,
    reducedMotion: 'no-preference',
  })
  const errors = []
  page.on('pageerror', e => errors.push(e.message))
  const start = new Date('2026-01-01T00:00:00Z')
  await page.clock.install({ time: start })
  await page.clock.pauseAt(new Date(start.valueOf() + 2000))
  await page.goto(pathToFileURL('index.html').href)
  await page.evaluate(() => document.fonts.ready)
  await page.clock.runFor(100)
  const viewport = page.locator('#viewport')
  const state = () => viewport.evaluate(el => [el.dataset.state, +el.dataset.layer, el.dataset.context])
  const tip = () => page.locator('#network-hint').getAttribute('data-part')
  const overLayer = async (n, focus = 0) => {
    const { x, y, width, height } = await viewport.boundingBox()
    const model = prepare(makeNetwork('model'))
    const detail = focus ? prepare(makeNetwork('layer', focus)) : null
    arrange(model, detail, focus || 1, focus ? 1 : 0, 0)
    const p = model.byId.get('layer-' + n).pose
    const scale = fitScale(width, height, focus ? 1 : 0, 0)
    const yaw = focus ? 0.52 : 0.5,
      pitch = focus ? 0.19 : 0.265
    await page.mouse.move(
      x + width / 2 + scale * p.x * Math.cos(yaw),
      y + height / 2 + scale * p.x * Math.sin(yaw) * Math.sin(pitch),
    )
    assert.equal(await tip(), 'layer-' + n)
  }
  const switchScope = async () => {
    const box = await page.locator('#layer-alone').boundingBox()
    await page.mouse.click(box.x + box.width * 0.25, box.y + box.height / 2)
  }
  async function wheel(delta, expected) {
    await page.mouse.wheel(0, delta)
    await page.locator('#viewport[data-state="' + expected + '"]').waitFor({ timeout: 3000 })
  }
  for (let frame = 0; frame < 505; frame++) {
    if (frame === 15) await overLayer(20)
    if (frame === 108) await wheel(-110, 'opening')
    if (frame === 149) assert.deepEqual(await state(), ['layer', 20, 'all'])
    if (frame === 166) {
      await page.mouse.move(618, 412)
      assert.equal(await tip(), 'router')
    }
    if (frame === 222) await page.mouse.move(120, 591)
    if (frame === 231) await switchScope()
    if (frame === 261) assert.deepEqual(await state(), ['layer', 20, 'single'])
    if (frame === 276) await switchScope()
    if (frame === 299) await overLayer(15, 20)
    if (frame === 379) await wheel(-110, 'closing')
    if (frame === 418) assert.deepEqual(await state(), ['layer', 15, 'all'])
    if (frame === 449) {
      await page.mouse.move(544, 394)
      await wheel(110, 'closing')
    }
    if (frame === 485) assert.deepEqual(await state(), ['model', 15, 'all'])
    await page.clock.runFor(Math.floor(((frame + 1) * 1000) / fps) - Math.floor((frame * 1000) / fps))
    await page.evaluate(
      time => {
        // CSS animations normally use the compositor clock, independently of
        // requestAnimationFrame. Keep both clocks synchronized in the recording.
        window.births ??= new WeakMap()
        for (const a of document.getAnimations()) {
          if (!window.births.has(a)) {
            window.births.set(a, time)
            a.pause()
          }
          a.currentTime = time - window.births.get(a)
        }
      },
      (frame * 1000) / fps,
    )
    const shot = await page.screenshot({ type: 'png' })
    if (!encoder.stdin.write(shot)) await once(encoder.stdin, 'drain')
    if (stills.has(frame)) {
      const name = stills.get(frame)
      console.log(frame, name, await state())
      await writeFile('artifacts/' + name + '.png', shot)
    }
  }
  assert.deepEqual(errors, [])
} finally {
  encoder.stdin.end()
  await browser.close()
  const [status] = await finished
  assert.equal(status, 0, 'ffmpeg failed')
}
