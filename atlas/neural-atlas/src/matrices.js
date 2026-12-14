import { icon } from './icons.js'
import {
  num,
  bytes,
  projectionKeys,
  shapes,
  product,
  matrixCrop,
  two,
  esc,
  clean,
  clamp,
  E,
  K,
  D,
  WIDTH,
  SHARED,
  HEADS,
  KV_HEADS,
} from './model.js'
import { go, signed, miniStat, heatmap, heatLegend, attachHeat } from './probes.js'
import { layerChooser } from './layers.js'

const catalog = {
  embed_tokens: [
    'Token embedding',
    `One input ID selects one row. Every occurrence of this token starts from the same ${D} numbers. The following layers add context.`,
  ],
  lm_head: [
    'Language model head',
    `Multiply the final normalized vector by this matrix to get a logit for each of the ${num(50257)} vocabulary entries. It shares its weights with the input embedding.`,
  ],
  memory_tokens: [
    'Memory tokens',
    'Learned latent slots prepended to each segment by the long-context path. They carry a compressed summary of earlier segments.',
  ],
  'final_norm.weight': [
    'Final norm',
    'RMS scale applied after the last decoder layer, before the vocabulary projection.',
  ],
  'norm1.weight': [
    'Pre-attention norm',
    'RMS scale applied before the attention block. Each layer has its own.',
  ],
  'norm2.weight': ['Pre-brain norm', 'RMS scale applied before the torus brain and the routed experts.'],
  'attn.q_proj': [
    'Query projection',
    `${HEADS} query heads of width ${D / HEADS}. Grouped-query attention shares ${KV_HEADS} key/value heads across them.`,
  ],
  'attn.k_proj': ['Key projection', `${KV_HEADS} key heads describe the current position to future queries.`],
  'attn.v_proj': [
    'Value projection',
    `${KV_HEADS} content vectors enter the cache for this position. The attention weights decide how much each query receives.`,
  ],
  'attn.o_proj': [
    'Attention output projection',
    `After weighting cached values, the ${HEADS} heads join and this matrix returns them to the ${D}-wide stream.`,
  ],
  'attn.temperature': [
    'Attention temperature',
    'A learned scalar that rescales queries before the softmax. Lower values sharpen the attention distribution.',
  ],
  'topo_brain.router': [
    'Expert router',
    `Each row scores one of the ${E} routed experts. Softmax gives the probabilities; the top ${K} are kept and renormalized to determine their share of the routed output.`,
  ],
  'topo_brain.shared_expert.torus_proj.2': [
    'Torus angle projection',
    'Projects the hidden state to four coordinates. The first two become the torus angles after tanh; the others are unused.',
  ],
  'topo_brain.shared_expert.torus_proj.0': [
    'Torus input projection',
    'One quaternion-linear component of the projection from the hidden state to the torus spectral space. Four components act together.',
  ],
  'topo_brain.shared_expert.node_net': [
    'Torus node network',
    'Quaternion message-passing weights applied to the torus node states.',
  ],
  'topo_brain.shared_expert.readout.0': [
    'Torus readout up',
    `Expands the spectral latent to ${SHARED} features before the final projection.`,
  ],
  'topo_brain.shared_expert.readout.2': [
    'Torus readout down',
    `Maps the ${SHARED} readout features back to the ${D}-value residual update.`,
  ],
  'topo_brain.shared_expert.spectral_ae.enc_proj': [
    'Spectral encoder',
    'Four quaternion components encode the hidden state into the torus spectral latent.',
  ],
  'topo_brain.shared_expert.spectral_ae.dec_proj': [
    'Spectral decoder',
    'Four quaternion components decode the spectral latent back to the hidden width.',
  ],
  'topo_brain.shared_expert.spectral_ae.torus_spectral.0': [
    'Torus spectral kernel',
    'Complex radial and angular filter applied on the torus in the Fourier domain. Kr and Ki hold its real and imaginary parts.',
  ],
  'topo_brain.experts.gate_proj': [
    'Routed expert gate',
    `A learned projection makes ${WIDTH} gates. SiLU transforms them before multiplying the up projection element by element.`,
  ],
  'topo_brain.experts.up_proj': [
    'Routed expert up',
    `A parallel projection of the same input gives ${WIDTH} features. The gate projection controls which of them pass through.`,
  ],
  'topo_brain.experts.down_proj': [
    'Routed expert down',
    `Map the ${WIDTH} hidden products back to ${D}. The result is scaled by the expert’s routing weight.`,
  ],
}

export function describe(key) {
  return catalog[key] ?? [key, 'Model tensor.']
}

function groups(layer) {
  return {
    'Input and output': ['embed_tokens', 'lm_head', 'memory_tokens', 'final_norm.weight'],
    Attention: Object.keys(shapes.attention),
    'Torus brain': Object.keys(shapes.brain),
    'Mixture of experts': Object.keys(shapes.experts),
  }
}
export function matrixPanel({ pass, layer }, opt) {
  const collections = groups(layer)
  const dims = Object.assign({}, shapes.bookends, shapes.attention, shapes.brain, shapes.experts)
  const key = opt.key in dims ? opt.key : 'attn.q_proj'
  if (key !== opt.key) {
    opt.key = key
    opt.cell = 0
  }
  const math = Object.entries(projectionKeys(layer)).find(([, tensor]) => key === tensor)?.[0]
  const shape = dims[key]
  const [name, explanation] = describe(key)
  const crop = matrixCrop(key, layer)
  const size = product(shape)
  const isRouted = key.includes('topo_brain.experts.')
  const vector = shape.length === 1
  const id = vector ? 'Learned vector' : isRouted ? 'Expert bank' : 'Weight matrix'
  const embed = key === 'embed_tokens',
    output = key === 'lm_head'
  const one = ['embed_tokens', 'lm_head', 'memory_tokens', 'final_norm.weight'].includes(key)
  const tensor =
    key === 'embed_tokens' || key === 'lm_head'
      ? 'token_embed.weight'
      : key.startsWith('topo_brain.experts.')
        ? `layers.${layer - 1}.${key.replace('topo_brain.experts.', 'topo_brain.experts.0.')}.weight`
        : key.startsWith('topo_brain.')
          ? `layers.${layer - 1}.${key}`
          : `layers.${layer - 1}.${key}`
  const path = one ? (key === 'lm_head' ? 'token_embed.weight · tied' : key) : tensor
  const options = Object.entries(collections)
    .map(
      ([label, keys]) =>
        `<optgroup label="${label}">${keys.map(k => `<option value="${k}" ${k === key ? 'selected' : ''}>${describe(k)[0]}</option>`).join('')}</optgroup>`,
    )
    .join('')
  const follow = embed
    ? 'embedVector'
    : output
      ? 'math'
      : isRouted
        ? 'experts'
        : key.startsWith('topo_brain.')
          ? 'shared'
          : 'attention'
  const jump = {
    embedVector: 'Read the token vector',
    math: 'Multiply a full row',
    experts: 'See the expert weights',
    shared: 'Inspect the shared torus',
    attention: 'See the attention data',
  }
  const row = embed ? pass.id : output ? pass.choices[0][0] : null
  const preview =
    row != null
      ? `<div class="callout-note">${embed ? 'Input ID' : 'Winning row'} <b>${num(row)}</b> · ${embed ? esc(clean(pass.text)) : esc(clean(pass.choices[0][1]))}</div>`
      : ''
  const caption = vector
    ? `<h3>${crop.values.length === size ? 'All ' + size : 'First ' + crop.values.length} values</h3>
       <p>One learned vector, arranged in rows of ${crop.cols} for inspection.</p>`
    : `<h3>${crop.rows} × ${crop.cols} sample</h3>
       <p>${isRouted ? `Expert 0 is a fixed sample from the bank of ${E}. ` : ''}Top-left corner of the learned matrix. ${isRouted ? 'Each expert uses ' + num(size / E) + ' weights in this projection.' : ''}</p>`
  return {
    title: name,
    kicker: one ? 'Model weights' : 'Layer ' + two(layer) + '  /  ' + id,
    body: `<div class="dialog-tools matrix-tools">${layerChooser(layer)}<label class="select-label">Tensor<select data-select="matrix">${options}</select></label></div>
      <code class="tensor-path">${path}</code>
      <p>${explanation}</p>
      <div class="stat-grid matrix-stats">
        ${miniStat('Shape', shape.map(num).join(' × '), 'var(--teal)')}
        ${miniStat('Parameters', num(size))}
        ${miniStat('FP32 size', bytes(size * 4))}
      </div>
      ${preview}
      <div class="matrix-sample"><div>${heatmap(crop.values, crop.cols, 'Weight sample')}</div><div class="sample-copy">
        ${caption}
        <div class="sample-value" id="matrix-value"></div>
        <div id="matrix-legend"></div>
        <span class="note">Point or tap to read a weight</span></div></div>
      <p class="fine">The samples come from the local TopoGPT3 weights stored as 32-bit floats. Storage above assumes four bytes per parameter.</p>
      <div class="sub-actions">${math ? `<button class="inline-button" data-product="${math}">Multiply row 0 ${icon('ArrowRight', 15)}</button>` : ''}${go('flow', 'Trace matrix flow')}${go(follow, jump[follow])}${output ? go('probs', 'Top predictions') : ''}</div>`,
    mount(root) {
      attachHeat(root, crop.values, clamp(opt.cell ?? 0, 0, crop.values.length - 1), i => {
        opt.cell = i
        root.querySelector('#matrix-value').innerHTML =
          `<span>[${vector ? i : Math.floor(i / crop.cols) + ', ' + (i % crop.cols)}]</span> <b>${signed(crop.values[i], 6)}</b>`
      })
      root.querySelector('#matrix-legend').innerHTML = heatLegend(+root.querySelector('#heat').dataset.clip)
    },
  }
}
