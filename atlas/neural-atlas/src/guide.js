import { icon } from './icons.js'
import { esc, clean, parts, pct, D, N, E, K, HEADS, KV_HEADS, WIDTH } from './model.js'
import { go } from './probes.js'
const sources = [
  ['TopoGPT3 repository', 'https://github.com/grisuno/TopoGPT3'],
  ['Neural Atlas by sashasaw', 'https://github.com/sashasaw/qwen-atlas'],
]
export const links = sources
  .map(
    ([label, href]) =>
      `<a href="${href}" rel="noopener noreferrer" target="_blank">${label} ${icon('ExternalLink', 13)}</a>`,
  )
  .join('')

export function aboutPanel() {
  return {
    kicker: 'About the recording',
    title: 'TopoGPT3',
    body: `<p>Neural Atlas replays completions calculated locally from the TopoGPT3 weights. Each example is a plain text prefix without a chat template. The page runs offline and contains the measurements, plus small samples of weights.</p>
    <section class="sub-section"><h3>What the model is</h3>
      <p>TopoGPT3 is a decoder with ${N} layers, ${D}-wide hidden states and ${E} routed experts per layer. Each layer combines grouped-query attention with a quaternion-spectral torus brain and a top-${K} mixture of experts. The vocabulary has 50,257 entries and the context window holds 512 tokens.</p>
      <p>The spectral product is ${model.spectral_algebra === 'tying' ? 'componentwise (structured tying)' : 'the full Hamilton product'} over ${model.algebra_activations} activations with a block of ${model.algebra_block_n}.</p>
      <button class="inline-button" data-navigate="scale">See the full breakdown ${icon('ArrowRight', 15)}</button>
    </section>
    <section class="sub-section"><h3>What was measured</h3>
      <p>A 32-bit forward pass through the real weights kept the input embeddings, the attention and expert inputs in every layer, router scores, active experts, attention weights, final readouts and the ten highest logits. Prefixes shorter than the sliding window can see every preceding position.</p>
      <p>For a compact download, vector and matrix samples use 16-bit floats. Predictions use the original scores. Other runtimes and precision choices can change them.</p>
    </section>
    <section class="sub-section"><h3>How to read the drawing</h3>
      <p>The model view shows ${N} decoder sheets between the embedding and the LM head. Each sheet has ${D} cells. Brightness reflects activation magnitude on that sheet. Decoder sheets show the attention input, switching to the expert input when that stage is active.</p>
      <p>Layer view follows one block’s computation graph: RMSNorm, grouped-query attention with RoPE and the sliding window, the shared torus expert, the router and the routed experts, with the two residual skips. Textures are samples of weights and activations; the pulse marks playback progress. For tensor shapes, open Matrix flow. For relative size, choose Parameters.</p>
      <p>“Next token” previews the highest-scoring continuation. Before the last prompt token, the supplied text determines the next input. After that, the highest-scoring token is appended at each step.</p>
    </section>
    <div class="sub-section"><h3>Sources</h3><p class="fine">Recorded from the TG3W weights with the GPT-2 byte-pair tokenizer.</p><div class="source-links">${links}</div></div>
    <details><summary>Licenses and credits</summary><pre class="licenses">${esc(document.getElementById('licenses').textContent)}</pre></details>`,
  }
}

const terms = [
  [
    'Token',
    'A piece of text assigned an integer ID. It can be a full word, part of a word, a space or punctuation.',
  ],
  ['Parameter', 'One number learned during training. The weights stay fixed during this recording.'],
  [
    'Vector',
    `An ordered list of numbers. Here, ${D} values describe the current token at each main stage. The values change with context.`,
  ],
  [
    'Matrix',
    'A grid of weights. A linear projection multiplies the input by each row and adds the products to make one output value per row.',
  ],
  [
    'Activation',
    'A value computed when a particular input moves through the model. A different sentence can give the same word different activations.',
  ],
  [
    'Head',
    'One of several parallel ways to mix information. Different heads have their own query, key and value patterns.',
  ],
  [
    'Expert',
    `A small neural network inside a layer. A router selects ${K} for each token, while one shared torus expert always runs. Expert IDs are local to their layer.`,
  ],
  [
    'Residual stream',
    'A running representation that carries the input forward and accumulates scaled updates. TopoGPT3 uses one stream and adds each block result back to it.',
  ],
  [
    'Logit',
    'A raw score for a possible next token. Subtracting two logits gives the log ratio of their probabilities at temperature 1.',
  ],
  ['Softmax', 'Exponential scoring followed by division by the sum. The resulting probabilities add to one.'],
  [
    'Greedy decoding',
    'Choosing the single highest-scoring token at each step. This makes the recorded path easy to follow.',
  ],
  [
    'Sliding window',
    'Each query attends only the most recent positions within the window, plus itself. Memory grows linearly with the sequence.',
  ],
]
export function guidePanel({ pass, frame, ex }, opt) {
  const page = opt.page ?? 0
  const continuation = frame.index >= ex.count - 1
  const tour = [
    [
      'Start with one piece of text',
      `The tokenizer assigns <b>${esc(parts(pass.text))}</b> the ID <b>${pass.id}</b>. The symbol ␣ marks a space. A row of the embedding table turns this ID into ${D} numbers.`,
      'embedVector',
      'Inspect the vector',
    ],
    [
      'Read the context',
      `Each layer runs ${HEADS} query heads over the causal sliding window. ${KV_HEADS} key/value heads are shared across the queries.`,
      'attention',
      'See attention',
    ],
    [
      'Select the experts',
      `Every layer ranks ${E} experts. ${K} selected networks work in parallel and their outputs are weighted and added. A shared quaternion-spectral expert always runs.`,
      'experts',
      'Inspect routing',
    ],
    [
      'Keep a running representation',
      'One residual stream carries information through the stack. Each block adds its scaled update back to it.',
      'residual',
      'Follow the residual',
    ],
    [
      'Choose the next token',
      `The output head scores each vocabulary slot. The leading prediction after <b>${esc(clean(pass.text))}</b> is <b>${esc(clean(pass.choices[0][1]))}</b> at ${pct(pass.choices[0][2])}. ${continuation ? 'In these examples, the model appends its top choice until the recording ends.' : 'The supplied prompt takes precedence until all its tokens have been read.'}`,
      'math',
      'Calculate a score',
    ],
  ]
  const cards = [
    `<p>Press <b>Play</b> to continue the prompt. Each pass updates the current vector, scores the next token and feeds it back into the network. Use <b>Step by</b> to move with the arrows by token, word, layer or operation. Try another <b>Example</b> in the footer.</p>
      <div class="tour">${tour.map(([heading, body, key, link], i) => `<section><b>${i + 1}</b><div><h3>${heading}</h3><p>${body}</p>${go(key, link, 'ArrowUpRight')}</div></section>`).join('')}</div>`,
    `<p><b>Hover over a sheet</b> or hold a finger on it for a short explanation and measurements from the current token. <b>Zoom in</b> with the wheel or pinch outward over that sheet to unfold it. You can also click or tap.</p>
      <p>Earlier layers stay to the left and later ones to the right in the starting view. Pick one of them to follow it. Turn on <b>Only this layer</b> for more room. Zoom out past the starting scale or press <b>Esc</b> to fold the layer back. Drag to orbit and Shift-drag to pan.</p>
      <div class="reading-list">
        ${[
          [
            '#48eada',
            'Input and embedding',
            'The first point is a token ID. The teal matrix looks up one learned row.',
          ],
          [
            '#59ede0',
            'Token vector',
            `The peak chart shows the strongest positive and negative values in consecutive groups of coordinates. Switch to Grid for all ${D} cells, then open the chart to read exact recorded values.`,
          ],
          [
            '#669dff',
            'Decoder stack',
            `${N} sheets show the spectral layers. In Layer view, blue marks the attention path and violet marks the expert path.`,
          ],
          [
            '#b092ff',
            'Expert routes',
            `The ${K} purple groups are the chosen experts. Each group shows the gate, up and down projections. The gold group is the shared torus expert.`,
          ],
          [
            '#ffc578',
            'Output',
            'The final projection maps a vector to vocabulary scores. The gold token previews the top result.',
          ],
          [
            '#a6b4ce',
            'Dots and paths',
            'Brightness samples the magnitude of weights or activations. Paths show representative connections. Use the matrix viewer for dimensions and the parameter map for relative size.',
          ],
        ]
          .map(
            ([color, title, body]) =>
              `<section style="--t:${color}"><i></i><div><h3>${title}</h3><p>${body}</p></div></section>`,
          )
          .join('')}
      </div>
      <div class="sub-actions">${go('flow', 'Trace matrix flow')}${go('settings', 'Controls and shortcuts')}${go('about', 'About the data')}</div>`,
    `<dl class="glossary">${terms.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join('')}</dl>`,
  ]
  return {
    title: 'Field guide',
    kicker: 'Neural Atlas',
    body: `<div class="segmented guide-tabs">${['Token journey', 'Read the 3D view', 'Glossary'].map((name, i) => `<button data-tab="${i}" aria-pressed="${i === page}">${name}</button>`).join('')}</div>${cards[page]}`,
  }
}

export function settingsPanel({ scene }) {
  const keys = [
    ['Play or pause', 'Space'],
    ['Step backward or forward', '← →'],
    ['Move one layer', 'Shift + ← →'],
    ['Replay from first prompt token', 'Home'],
    ['Zoom in or out', '+ −'],
    ['Explore layers after tabbing to the canvas', '← →'],
    ['Open the highlighted layer', 'Enter'],
    ['Show only this layer or restore neighbors', 'O'],
    ['Reset camera', 'R'],
    ['Hide or show the inspector', 'I'],
    ['Toggle labels', 'L'],
    ['Full screen', 'F'],
    ['Field guide', '?'],
    ['Close details or fold the layer back', 'Esc'],
  ]
  return {
    title: 'Display & shortcuts',
    kicker: 'Neural Atlas',
    body: `<div class="switches">
      <button role="switch" data-toggle="labels" aria-checked="${scene.showLabels}"><span>3D labels<small>Show names and callouts</small></span><i></i></button>
      <button role="switch" data-toggle="reduce" aria-checked="${scene.reduce}"><span>Reduce motion<small>Freeze ambient flow and skip view animations</small></span><i></i></button>
      </div>
      <section class="sub-section"><h3>Keyboard shortcuts</h3><div class="shortcuts">${keys.map(([feature, key]) => `<div><span>${feature}</span><kbd>${key}</kbd></div>`).join('')}</div></section>
      <p class="fine">Hover or touch and hold for a quick explanation. Pinch or scroll on a sheet to open it. Drag to rotate. Shift-drag or right-drag to pan. ${scene.lowPower ? 'The browser is using the Canvas fallback because WebGL2 is unavailable.' : 'The 3D view uses Three.js and WebGL2.'}</p>
      ${go('about', 'About this recording')}`,
  }
}
