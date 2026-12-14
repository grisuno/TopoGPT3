import { icon } from './icons.js'
import { shapes, two, num, N, clean, esc, pct, D, E, K, WIDTH, HEADS, KV_HEADS, SHARED } from './model.js'
import { layerChooser } from './layers.js'

export function flowSections(layer, pass) {
  const info = pass.layers[layer - 1]
  const sections = []
  const add = (title, color, parts, link) => sections.push({ title, color, parts, link })
  if (layer === 1)
    add(
      'Look up the input',
      'teal',
      [
        [['embed_tokens', 'Embedding table']],
        `Copy row ${num(pass.id)} into the ${D}-value residual stream.`,
      ],
      ['embedVector', 'Embedding'],
    )
  add(
    'Read from earlier tokens',
    'sky',
    [
      [['norm1.weight', 'Pre-attention norm']],
      [
        ['attn.q_proj', 'Queries'],
        ['attn.k_proj', 'Keys'],
        ['attn.v_proj', 'Values'],
      ],
      'Rotate each head by position. Cache keys and values per token.',
      `For each of the ${HEADS} query heads, softmax(QKᵀ ÷ √${'d'}) over the causal sliding window. ${KV_HEADS} key/value heads serve the group.`,
      [['attn.o_proj', 'Attention output']],
      'Add the result back to the residual stream.',
    ],
    ['attention', 'Head weights'],
  )
  add(
    'Choose the experts',
    'violet',
    [
      [['norm2.weight', 'Pre-brain norm']],
      [
        ['topo_brain.router', 'Expert router'],
        ['topo_brain.shared_expert.torus_proj.2', 'Torus angles'],
      ],
      `Softmax the ${E} router scores, keep the top ${K} and renormalize. Expert #${info.ids[0]} takes ${pct(info.scores[0])} of that mix. The shared torus expert runs for every token; its share of the combined update is ${pct(info.shared)}.`,
    ],
    ['experts', 'Router scores'],
  )
  add(
    `Run ${K} routed experts`,
    'violet',
    [
      `The leading axis counts ${E} experts. Only ${K} slices of each bank are used.`,
      [
        ['topo_brain.experts.gate_proj', 'Routed gate'],
        ['topo_brain.experts.up_proj', 'Routed up'],
      ],
      'Multiply SiLU(gate) by up, one coordinate at a time.',
      [['topo_brain.experts.down_proj', 'Routed down']],
      `Each expert maps ${D} → ${WIDTH} → ${D}. Multiply each result by its routing weight and sum.`,
    ],
    ['experts', 'Selected experts'],
  )
  add(
    'Run the shared torus expert',
    'gold',
    [
      [['topo_brain.shared_expert.spectral_ae.enc_proj', 'Quaternion encoder']],
      [['topo_brain.shared_expert.spectral_ae.torus_spectral.0', 'Torus spectral kernel']],
      [['topo_brain.shared_expert.spectral_ae.dec_proj', 'Quaternion decoder']],
      'Message passing over the torus nodes, then a spectral readout.',
      [['topo_brain.shared_expert.node_net', 'Node network']],
      [
        ['topo_brain.shared_expert.readout.0', 'Readout up'],
        ['topo_brain.shared_expert.readout.2', 'Readout down'],
      ],
      `The shared expert maps ${D} → ${SHARED} → ${D}. Combine it with the routed sum and add the result to the residual stream.`,
    ],
    ['shared', 'Shared values'],
  )
  if (layer === N)
    add(
      'Predict the next token',
      'gold',
      [
        [['final_norm.weight', 'Final norm']],
        [['lm_head', 'Vocabulary projection']],
        `One dot product per row gives ${num(pass.choices.length ? 50257 : 50257)} logits. The highest score belongs to “${esc(clean(pass.choices[0][1]))}”.`,
      ],
      ['math', 'Full dot product'],
    )
  return sections
}

export function flowPanel({ layer, pass }) {
  const dims = {
    ...shapes.bookends,
    ...shapes.attention,
    ...shapes.brain,
    ...shapes.experts,
  }
  const nodes = row =>
    row
      .map(
        ([key, title]) => `<button data-matrix="${key}" title="${key}">
    <span>${title} ${icon('ArrowUpRight', 13)}</span><code>${dims[key].map(num).join(' × ')}</code></button>`,
      )
      .join('')
  const sections = flowSections(layer, pass)
  const content = sections
    .map(
      ({ title, color, parts, link }, i) => `
    <section style="--tone:var(--${color})"><b>${two(i + 1)}</b>
      <div><h3>${title}</h3><button class="inline-button" data-open="${link[0]}">${link[1]} ${icon('ArrowUpRight', 14)}</button></div>
      ${parts
        .map(row =>
          typeof row === 'string' ? `<p>${row}</p>` : `<div class="flow-nodes">${nodes(row)}</div>`,
        )
        .join('')}
    </section>`,
    )
    .join('')
  return {
    title: 'Matrix flow',
    kicker: `Layer ${two(layer)}  /  ${esc(clean(pass.text))}  /  ID ${pass.id}`,
    body: `<div class="dialog-tools flow-tools">${layerChooser(layer)}
      <p class="fine">Follow the arrows down. Open any tensor to inspect its weights. Projection shapes list outputs × inputs.</p></div>
      <div class="flow-path">
        ${layer === 1 ? '' : `<div class="flow-edge">Residual stream from layer ${two(layer - 1)}</div>`}
        ${content}
        ${layer === N ? '' : `<button class="flow-edge" data-follow="${layer + 1}">Continue to layer ${two(layer + 1)} ${icon('ArrowRight', 15)}</button>`}
      </div>`,
  }
}
