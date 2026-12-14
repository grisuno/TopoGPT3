# TopoGPT3: Exploring Complex-Valued Representations in Small Code Models

> *Editorial note (revised December 2026).* This is the original May 2026
> edition. Every measured value is preserved unchanged. The interpretive claims
> corrected below follow the revised audit in `new_topogpt3.md`: one metric
> registry, an open-path phase statistic that is **not** a winding number, a
> Fisher gap that requires normalization and a null, and the missing controls.
> The log wins over the prose.

## Abstract

In this work I trained a 24.5 million parameter autoregressive language model using complex-valued spectral operators and monitored its training dynamics with several additional diagnostics. The goal was to test whether complex representations could help a small model learn structured code more efficiently.

The model was trained on a curriculum of code datasets. During training I tracked dominant singular values, phase alignment between kernels, accumulated angular drift, and separation in the empirical Fisher spectrum. The model reached reasonable validation performance; the dominant rank was stable and the phase drift stayed bounded. Neither observation is yet separated from its null, so I report them as measurements rather than as evidence of learned structure.

I do not claim any deep theoretical breakthrough. These measurements simply provide a clearer picture of how optimization proceeds in this architecture beyond scalar loss. The findings suggest that complex-valued spectral layers deserve further study for compact code models.

## 1. Introduction

Most work on code generation focuses on scaling model size. I took a different approach: I wanted to see if better representations could allow a much smaller model to learn meaningful programming patterns.

Programming languages have strong internal structure — recursion, composition, scope rules, and repeated motifs. I suspected this structure might be captured more efficiently with complex-valued parameters that naturally encode phase relationships.

To explore this I built TopoGPT3, a 24.5M parameter model that uses complex spectral operators. During training I added instrumentation to observe how the dominant learned kernels evolve. This paper reports what I actually measured.

## 2. Model and Training Setup

TopoGPT3 is an autoregressive transformer with complex-valued spectral layers and quaternion-inspired elements for parameter efficiency. I implemented a practical Gauss-style optimization for complex multiplication that reduces the operation to three real multiplications per contraction.

The model was trained on a four-tier curriculum: CodeAlpaca, Code Feedback, Magicoder Evol, and a small Python subset from The Stack. Training used mixed precision on a single GPU. I saved checkpoints regularly and logged both standard metrics and the additional diagnostics described below.

## 3. Optimization Measurements

Instead of looking only at loss and accuracy, I tracked the behavior of the dominant spectral kernels.

At regular intervals I extracted the kernel tensor, performed truncated SVD to obtain the leading 16 modes, and normalized them. For these normalized dominant kernels $\tilde{K}_t$ at consecutive steps I computed:

- Accumulated phase:
  $$
  \gamma = \sum_t \arg \langle \tilde{K}_t | \tilde{K}_{t+1} \rangle
  $$

- Net angular drift:
  $$
  W = \frac{1}{2\pi} \sum_t \Delta\arg \langle \tilde{K}_t | \tilde{K}_{t+1} \rangle
  $$

I also estimated the separation in the empirical Fisher spectrum:
$$
\Delta_F = \lambda_r - \lambda_{r+1}
$$
where $r=16$ corresponds to the dominant subspace.

During the first tier (CodeAlpaca), the dominant singular values remained quite stable, evolving only slightly between approximately 2.34 and 2.40. The Fisher gap $\Delta_F$ became consistently positive, ranging from $7.87 \times 10^{-4}$ to $1.54 \times 10^{-3}$. The phase $\gamma$ showed coherent swings of several radians, and the net drift $W$ reached values up to +0.55 and -0.49.

These measurements show that the dominant kernels did not simply grow in magnitude while the model was learning. They do **not** by themselves establish persistent directional structure: the phase statistic is computed over an open checkpoint path, is gauge-dependent, and $|W| < 1$ means that not even one complete turn was accumulated.

Across long optimization intervals, the angular drift statistics remained bounded. Without a surrogate test this boundedness cannot be distinguished from an unconstrained random walk, so the reading of "coherent accumulation" rather than "random fluctuation" is suspended.

I do not interpret this behavior as evidence of formal topological invariants, and the statistic is not a winding number. I treat it only as a reproducible trajectory diagnostic whose structural interpretation is pending the controls specified in `new_topogpt3.md`.

## 4. Experimental Results

After two epochs on CodeAlpaca the model achieved:

- Training loss: 2.168
- Training accuracy: 60.08%
- Validation loss: 2.199
- Validation accuracy: 60.12%
- Validation perplexity: 9.02
- Holdout perplexity: 9.07

At the end of this tier the optimization measurements showed:

- Dominant subspace rank remained stable at $r=16$
- Leading singular values: approximately [2.383, 2.246]
- Fisher gap $\Delta_F$: $1.347 \times 10^{-3}$
- Maximum observed $|W|$: around 0.55

The combination of a stable dominant rank, a positive raw spectral separation, and non-trivial phase drift is suggestive but not yet informative: each item is generic or uncontrolled. In particular, a random spectral operator is also stable in the Marchenko-Pastur sense, and $\lambda_{16} > \lambda_{17}$ is generic for distinct eigenvalues. The claim that the complex spectral layers organized representations "more structured than expected from the parameter count alone" is therefore suspended until the initialization-spectrum and random-weight ablations are run. The functional result (perplexity 9.02 at 24.5M parameters and modest compute) stands on its own.

## 5. Interpretation

The most useful outcome of this experiment is practical. A 24.5M parameter model can learn basic code structure while showing a stable dominant rank and bounded phase drift in its kernels.

I do not interpret the phase drift statistics as formal topological invariants, and they are not winding numbers. They are diagnostics whose structural reading depends on controls that were not yet run.
One unexpected observation was that the accumulated angular drift statistics appeared to organize around a relatively stable distribution during extended training intervals. The trajectories did not resemble pure random walks in phase space. Instead they exhibited bounded fluctuations with recurring directional persistence while the optimization remained stable.

This behavior may simply reflect correlated movement inside a constrained low-rank optimization manifold rather than any deeper geometric phenomenon. Even so, the measurements were useful because they exposed structure that was not visible from scalar loss alone.

The Fisher gap was positive, but positivity is generic for distinct eigenvalues; it does not by itself indicate that a stable functional subspace emerges. The normalized gap $\Delta_F/(\lambda_r+\lambda_{r+1})$ and a Marchenko-Pastur null are required before that reading is licensed.

These observations suggest that complex-valued spectral operators may offer a more efficient way to encode the structured patterns present in source code. The results do not prove superiority over real-valued baselines of similar size — that comparison remains to be done carefully — but they justify continued exploration of this direction.

### 5.1 Phase Diagnostics: Open Path, Not Winding

Beyond scalar optimization metrics, the dominant kernel subspace moved in phase throughout training.

While instantaneous phase measurements fluctuated in both directions, the accumulated statistic $W$ reached $+0.55$, corresponding to about $3.46$ radians: **less than one complete revolution**. It is therefore not a winding number, and $\mathrm{round}(\gamma/2\pi)$ is not an integer invariant of anything. The path is also open, so $W$ is gauge-dependent.

The earlier claim that the subspace "evolves coherently along a preferred trajectory on the underlying Grassmannian manifold" is withdrawn: the argument of an inner product is a $U(1)$ phase, not a Grassmannian holonomy; no closed loop was constructed; and no null model was tested.

What survives is narrower: $W$ is a reproducible trajectory diagnostic, and it is a candidate meter of residual gauge freedom. The decisive tests (gauge fixing, surrogate increments, and a closed loop) are implemented in `eval/diag_static.py --controls` and specified in `new_topogpt3.md` §8.

The coexistence of:

- a stable dominant rank,
- a positive (un-normalized) Fisher gap,
- bounded singular values,
- and bounded angular drift

is a description of the run, not evidence that optimization proceeds through structured low-dimensional flows rather than stochastic parameter diffusion.

## 5.2 Inference-Time Hierarchical Reasoning Dynamics

To explore whether additional iterative reasoning improves generation quality in the small complex-valued model, I implemented an inference-time hierarchical refinement mechanism (HRM) that performs repeated low-level and high-level latent updates during autoregressive decoding.

The mechanism introduces no new trainable parameters. Instead, it reuses the existing network activations through recurrent latent refinement passes:

- low-level refinement iterations: $L$
- high-level reasoning iterations: $H$
- short latent persistence window
- cached hidden-state reuse across decoding steps

For the experiment shown here I used:

- $L = 3$
- $H = 2$
- persistence window = 4
- local reasoning window = 2

The purpose was to test whether additional internal iterative transport on the learned representation manifold could improve coherence or algorithmic structure during generation.

### Baseline Decoding

Using standard autoregressive sampling on the prompt:

    #include <stdio.h>

the model generated a partially coherent continuation involving prime-number summation logic. The output demonstrated:

- valid local syntax,
- preservation of code formatting,
- semantically related procedural structure,
- but inconsistent function semantics and incomplete correctness.

Generation speed was approximately:

- 7.7 tokens/s

with:

- 200 generated tokens in 25.9 seconds.

### HRM-Enhanced Decoding

I then enabled hierarchical refinement during inference while keeping the underlying trained weights unchanged.

The resulting generation remained qualitatively similar to the baseline output. Local coherence and formatting were preserved, but algorithmic correctness did not substantially improve at the current training stage.

The refined decoding produced:

- 234 tokens in 111 seconds,
- approximately 2.1 tokens/s.

The runtime diagnostics reported:

- average high-level iterations: 1.19
- average low-level iterations: 5.65
- high-level convergence events: 0
- safety halts: 228
- hidden-state cache reuses: 234

These measurements suggest that the latent refinement dynamics were active, but the learned representation manifold had not yet developed sufficiently strong internal structure for iterative reasoning to yield large qualitative gains.

Importantly, inference-time refinement did not destabilize decoding. The generations remained syntactically continuous and semantically related to the prompt despite repeated latent transport operations.

### Interpretation

At the current stage of training, HRM appears to function primarily as a latent consistency refinement process rather than a source of emergent reasoning capability.

The absence of high-level convergence events indicates that the iterative dynamics rarely settled into stable attractor states during decoding. Instead, the refinement process continued operating near the safety limits imposed by the controller.

This behavior is consistent with the training diagnostics observed simultaneously:

- language modeling loss had largely plateaued,
- Fisher spectral separation remained positive,
- dominant singular modes stayed stable,
- and net angular drift continued increasing gradually (open path; not a winding number).

Together, these observations suggest that the model already possesses structured low-rank internal organization, but its representations may still lack the depth required for effective iterative reasoning.

One plausible interpretation is that HRM becomes more useful only after the dominant representation manifold acquires stronger algorithmic abstractions during later curriculum stages.

Another possibility is that the refinement dynamics themselves require explicit training objectives rather than purely inference-time application.

At minimum, these experiments show that:

- iterative latent transport can be layered on top of a compact complex-valued transformer without retraining,
- the internal dynamics remain numerically stable,
- and the additional instrumentation exposes reasoning-time behavior beyond token probabilities alone.

Although the qualitative gains were limited in this early experiment, the approach provides a useful framework for studying geometric refinement dynamics during inference in compact language models.

## 6. Limitations

This is a small-scale exploratory study. The model is only 24.5M parameters and was trained on a limited curriculum. Many effects observed here may depend on specific implementation details, initialization, or optimizer choices.

The phase and angular drift measurements are useful diagnostics but not rigorous mathematical invariants. Larger ablations, real-valued controls, and broader benchmarks are still needed before drawing stronger conclusions.

Early generations demonstrated syntactic continuity and local semantic consistency, although algorithmic correctness remained limited at this scale and training duration

## 7. Conclusion

I built and trained a small complex-valued language model for code and instrumented its training with phase and spectral measurements. The model achieved reasonable performance with a stable dominant rank and bounded phase drift; whether that structure is learned or inherited remains an open control.

The main takeaway is modest but encouraging: complex spectral representations appear promising for building more efficient code models at small scale. The additional diagnostics helped me see structure in the optimization process that would have been invisible using loss alone.

I plan to continue refining the instrumentation and running more controlled comparisons.

grisun0  
May 2026
