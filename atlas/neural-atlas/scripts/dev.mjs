import { watch, createReadStream } from 'node:fs'
import { createServer } from 'node:http'
import { bundle } from './build.mjs'

await bundle()
const port = Number(process.env.PORT || 4173)
const server = createServer((req, res) => {
  if (!['/', '/index.html'].includes(req.url) || req.method !== 'GET') {
    res.writeHead(404).end()
    return
  }
  res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' })
  createReadStream('index.html').pipe(res)
})
server.listen(port, '127.0.0.1', () => console.log('Preview at http://127.0.0.1:' + server.address().port))
let timer,
  running = Promise.resolve()
for (const dir of ['src', 'data'])
  watch(dir, () => {
    clearTimeout(timer)
    timer = setTimeout(() => {
      running = running.then(() => bundle()).catch(console.error)
    }, 120)
  })
