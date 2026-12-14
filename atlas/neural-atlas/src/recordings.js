import { icon } from './icons.js'
import { esc, installRecording, examples } from './model.js'

export function recordingPanel() {
  return {
    title: 'Recordings',
    kicker: 'TopoGPT3',
    body: `<p>Open a <b>Neural Atlas recording</b> (JSON) exported from this viewer. The file stays on this device. It replaces the custom example for this session only.</p>
      <div id="record-status" role="status"></div>
      <div class="record-tools">
        <button class="outline-button" id="import-record">${icon('FileText', 16)}Open recording</button>
        <input type="file" accept=".json,application/json" hidden id="record-file">
        ${examples.custom ? `<button class="outline-button" id="export-record">${icon('Download', 16)}Save recording</button>` : ''}
      </div>
      ${examples.custom ? `<p class="fine">Custom example · ${esc(examples.custom.prompt)}</p>` : ''}
      <details><summary>How can I record a new prompt?</summary><p>The standalone viewer replays traces without loading the weights. Generate new traces with <code>scripts/record_topogpt3.py</code> from the TopoGPT3 repository, then rebuild the atlas with <code>npm run build</code>. See the repository README for setup.</p></details>`,
    mount(root, onReady) {
      const status = root.querySelector('#record-status')
      const file = root.querySelector('#record-file')
      const save = root.querySelector('#export-record')
      const load = root.querySelector('#import-record')
      const report = (message, error = false) => {
        status.textContent = message
        status.classList.toggle('failure', error)
      }
      const busy = flag => {
        for (const control of root.querySelectorAll('#import-record,#export-record')) control.disabled = flag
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
          installRecording(value)
          onReady()
        } catch (err) {
          report(err instanceof SyntaxError ? 'Choose a valid Neural Atlas recording.' : err.message, true)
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
          link.download = 'recording.atlas.json'
          link.href = url
          link.click()
          setTimeout(() => URL.revokeObjectURL(url), 5000)
        }
    },
    dispose() {},
  }
}
