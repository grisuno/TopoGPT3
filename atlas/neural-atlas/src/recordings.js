import { icon } from './icons.js'
import { esc, installRecording, examples } from './model.js'

export function liveKey() {
  if (location.protocol !== 'http:' || location.hostname !== '127.0.0.1') return null
  return document.querySelector('meta[name=local-recorder]')?.content
}

async function run(prompt, tokens, status, signal) {
  const response = await fetch('/record', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Atlas-Session': liveKey() },
    body: JSON.stringify({ prompt, tokens }),
    signal,
  })
  if (!response.ok) throw new Error('The local recorder is unavailable. Reload the page and try again.')
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ''
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    buffer += value
    const records = buffer.split('\n')
    buffer = records.pop()
    for (const line of records) {
      const event = JSON.parse(line)
      if (event.error) throw new Error(event.error)
      if (event.recording) return event.recording
      status.textContent = `Recording the forward pass · ${event.done} of ${event.total} tokens`
    }
  }
  throw new Error('The connection closed before recording finished.')
}

export function recordingPanel() {
  const local = !!liveKey()
  const ctrl = new AbortController()
  return {
    title: local ? 'Record your own prompt' : 'Local recordings',
    kicker: 'Qwen4 · 4-bit',
    body: `${
      local
        ? `<p>Run a short completion on this computer’s Qwen4 model. Use a plain text prefix of up to 32 tokens. The recorder uses greedy decoding and saves the same measurements as the built-in examples.</p>
      <form id="capture">
        <label for="prefix">Prompt</label>
        <textarea id="prefix" rows="3" maxlength="320" required placeholder="A rainbow appears when"></textarea>
        <div class="dialog-tools">
          <label class="select-label">New tokens<select id="length">${[1, 2, 4, 6, 8, 12, 16].map(n => `<option ${n === 6 ? 'selected' : ''}>${n}</option>`).join('')}</select></label>
          <button class="wide-action" type="submit">${icon('Activity', 16)}Record & play</button>
        </div>
      </form>`
        : `<p>Open a <b>.qwen.json</b> recording from the Neural Atlas repository. The file stays on this device. It replaces the custom example for this session only.</p>`
    }
      <div id="record-status" role="status"></div>
      <div class="record-tools">
        <button class="outline-button" id="import-record">${icon('FileText', 16)}Open recording</button>
        <input type="file" accept=".json,application/json" hidden id="record-file">
        ${examples.custom ? `<button class="outline-button" id="export-record">${icon('Download', 16)}Save recording</button>` : ''}
      </div>
      ${examples.custom ? `<p class="fine">Custom example · ${esc(examples.custom.prompt)}</p>` : ''}
      ${
        local
          ? '<p class="fine">Closing this dialog cancels a running recording. The prompt goes only to the local Python process. Save your recording here before closing the page.</p>'
          : `<details><summary>How can I record a new prompt?</summary><p>The standalone viewer replays traces without loading the weights. With the repository and a local copy of the MLX 4-bit checkpoint, start the optional recorder using <code>npm run live</code>. Open its local address and choose Example → Record a prompt. See the repository README for setup.</p></details>`
      }`,
    mount(root, onReady) {
      const status = root.querySelector('#record-status')
      const file = root.querySelector('#record-file')
      const save = root.querySelector('#export-record')
      const form = root.querySelector('#capture')
      const load = root.querySelector('#import-record')
      const report = (message, error = false) => {
        status.textContent = message
        status.classList.toggle('failure', error)
      }
      const busy = flag => {
        for (const control of root.querySelectorAll(
          '#capture button,#capture textarea,#capture select,#import-record,#export-record',
        ))
          control.disabled = flag
      }
      function accept(data) {
        if (ctrl.signal.aborted) return
        installRecording(data)
        onReady()
      }
      load.onclick = () => file.click()
      file.onchange = async () => {
        const chosen = file.files[0]
        if (!chosen) return
        busy(true)
        report('Checking the recording…')
        try {
          if (chosen.size > 30e6) throw new Error('This file exceeds the recording size limit of 30 MB.')
          const value = JSON.parse(await chosen.text())
          accept(value)
        } catch (err) {
          report(
            err instanceof SyntaxError ? 'Choose a valid Neural Atlas .qwen.json recording.' : err.message,
            true,
          )
          file.value = ''
        } finally {
          busy(false)
        }
      }
      if (save)
        save.onclick = () => {
          const url = URL.createObjectURL(
            new Blob([JSON.stringify(examples.custom)], { type: 'application/json' }),
          )
          const link = document.createElement('a')
          link.download = 'recording.qwen.json'
          link.href = url
          link.click()
          setTimeout(() => URL.revokeObjectURL(url), 5000)
        }
      if (form)
        form.onsubmit = async e => {
          e.preventDefault()
          const prompt = root.querySelector('#prefix').value
          if (!prompt.trim()) return report('Enter a prompt first.', true)
          report('Preparing local inference…')
          busy(true)
          try {
            const recorded = await run(prompt, +root.querySelector('#length').value, status, ctrl.signal)
            accept(recorded)
          } catch (err) {
            if (!ctrl.signal.aborted) report(err.message, true)
          } finally {
            busy(false)
          }
        }
    },
    dispose() {
      ctrl.abort()
    },
  }
}
