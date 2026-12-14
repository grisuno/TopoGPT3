import { chromium, webkit } from 'playwright'
import { pathToFileURL } from 'node:url'
import { mkdir } from 'node:fs/promises'
const [width = '1440', height = '900', name = 'preview', ...steps] = process.argv.slice(2)
const browser = await (steps.includes('webkit') ? webkit : chromium).launch(
  steps.includes('webkit')
    ? { executablePath: process.env.WEBKIT_PATH }
    : { args: steps.includes('fallback') ? ['--disable-webgl'] : ['--enable-unsafe-swiftshader'] },
)
try {
  const page = await browser.newPage({
    viewport: { width: +width, height: +height },
    deviceScaleFactor: steps.includes('retina') ? 2 : 1,
  })
  page.on('console', m => {
    if (m.type() !== 'debug' && !m.text().includes('ReadPixels'))
      console.log(m.type(), m.text().slice(0, 1400))
  })
  page.on('pageerror', m => console.log(m.name, m.message, m.stack))
  await page.goto(pathToFileURL('index.html').href)
  await page.evaluate(() => document.fonts.ready)
  await page.waitForTimeout(500)
  for (const command of steps) {
    if (['retina', 'webkit', 'fallback', 'full'].includes(command)) continue
    if (/^\d+$/.test(command)) await page.waitForTimeout(+command)
    else if (command.startsWith('key:')) await page.keyboard.press(command.slice(4))
    else if (command.startsWith('hover:')) await page.mouse.move(...command.slice(6).split(',').map(Number))
    else if (command.startsWith('wheel:')) await page.mouse.wheel(0, +command.slice(6))
    else if (command.startsWith('mouse:')) await page.mouse.click(...command.slice(6).split(',').map(Number))
    else await page.locator(command).first().click({ timeout: 3000 })
  }
  await page.waitForTimeout(350)
  await mkdir('artifacts', { recursive: true })
  await page.screenshot({ path: 'artifacts/' + name + '.png', fullPage: steps.includes('full') })
  console.log(
    await page.evaluate(() => {
      const out = {}
      for (const s of ['#app', '#viewport', '#inspector', '#player', '#modal', '#parameters', '#network']) {
        const node = document.querySelector(s)
        if (!node?.clientWidth) continue
        out[s] = [
          node.clientWidth,
          node.clientHeight,
          node.scrollWidth,
          node.scrollHeight,
          node.dataset.backend ?? '',
        ]
      }
      out.scene = { ...document.querySelector('#viewport').dataset }
      out.hover = document.querySelector('#network-hint').dataset.part
      return out
    }),
  )
} finally {
  await browser.close()
}
