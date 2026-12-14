A continuación, la reescritura. Los datos medidos se conservan **sin cambios** (principio editorial del libro: el log gana). Lo que cambia es el texto interpretativo, el registro de métricas y el estatus de cada afirmación. He añadido tres correcciones que se derivan de sus propios números y que no estaban en el original — la más importante: **max |W| = 0.55 < 1, es decir, nunca se completó una sola vuelta**. Llamar a eso *winding* es inadecuado incluso antes de la objeción de gauge.

Lo entrego en inglés, la lengua del original. Al final indico cómo obtener la versión española.

---

# TopoGPT3: A 24.5M Complex-Valued Code Model and an Audit of Its Optimization Diagnostics

**grisun0 (grisuno)** — ORCID 0009-0002-7622-3916
Revised edition · December 2026 · AGPL v3

> *Nota de edición.* Esta edición reescribe el manuscrito de mayo de 2026. Ningún valor medido se ha modificado. Se corrigen las afirmaciones interpretativas, se declara un registro único de métricas y se separa lo observado de lo no establecido. El nombre «TopoGPT3» es histórico y no implica ninguna afirmación topológica.

---

## Abstract

I trained a 24.5M-parameter autoregressive language model with complex-valued spectral layers on a four-tier code curriculum and instrumented its optimization with four diagnostics beyond scalar loss: leading singular values of the dominant kernel subspace, Pancharatnam phase accumulation between consecutive normalized kernels, net angular drift, and the gap in the empirical Fisher spectrum at rank 16.

After two epochs on the first tier the model reached validation perplexity 9.02 (holdout 9.07). The leading singular values remained within [2.34, 2.40] and the Fisher gap remained positive. The net angular drift never exceeded |W| = 0.55.

I report these as measurements, not as evidence of learned structure. Three controls that would license such a claim were not run: the initialization value of the spectrum, a random-weight ablation with identical architecture, and an iso-parameter real-valued baseline. Furthermore, the phase statistic is computed over an open checkpoint path and is therefore gauge-dependent, and its magnitude corresponds to less than one completed turn. An inference-time hierarchical refinement mechanism (HRM) produced no qualitative improvement at 3.66× the decoding cost, with zero high-level convergence events and safety halts on 97.4% of generated tokens.

The contribution of this work is the instrumentation and the honest delimitation of what it establishes. A pre-registered program with falsifiable predictions is specified in §8.

---

## 0. Reporting conventions

Adopted from the corrected edition of the companion manuscript. No value is comparable across sections if the script or checkpoint version differs.

**0.1 Parameter counting.** All parameter counts are **real scalars stored**. A complex weight counts as 2. The figure 24.5M must be accompanied by the counting convention and by the split between spectral, dense, and embedding parameters. Without this, iso-parameter comparisons are invalid.

**0.2 Algebra specification.** The phrase «quaternion-inspired elements» is not operationally defined in the original manuscript. It must be resolved into: (a) Hamilton product or weight-tying only; (b) split (componentwise) or fully hypercomplex activations; (c) block dimension. If activations are split, the layer **is** a real layer with a structured tying pattern, and the algebra is a prior, not a number system.

**0.3 Arithmetic vs. storage.** The Gauss-style complex product uses 3 real multiplications per contraction instead of 4. This is an arithmetic-level saving. If the real block matrix is materialized, no FLOP saving is realized. Report tokens/s and FLOPs alongside parameter count.

**0.4 One definition per symbol.** γ, W, Δ_F, r are defined once, in §3, with script and checkpoint version.

---

## 1. What this paper claims and what it does not

**Claims.** A 24.5M complex-valued spectral model reaches perplexity 9.02 on held-out code after two epochs of the first curriculum tier. Four optimization diagnostics were computed reproducibly over the training trajectory. HRM can be layered onto the trained model without retraining and without numerical destabilization.

**Does not claim.** Superiority over real-valued baselines. Topological invariants. Emergent reasoning. That the observed spectral stability is learned rather than inherited from initialization or from the spectral parameterization itself.

The distinction matters because **functional success and structural order are orthogonal results**, as established in the companion manuscript: parity reached 100/100 functional generalization and 0/100 structural verification. Perplexity 9.02 is a functional result. Nothing in this paper is a structural one.

---

## 2. Model and training

Autoregressive transformer, complex-valued spectral layers, 24.5M parameters (convention §0.1). Four-tier curriculum: CodeAlpaca → Code Feedback → Magicoder Evol → a small Python subset of The Stack. Mixed precision, single GPU. Regular checkpointing. **Results reported here cover the first tier only.**

Two epochs is early training. With training loss 2.168 and validation loss 2.199, the model is **underfit, not converged**. Every diagnostic below therefore describes early optimization dynamics, not a settled solution. This is a limitation of scope, not a defect of measurement, and it must be stated before any interpretation.

---

## 3. Metric registry

| Symbol | Definition | Domain / caveat |
|---|---|---|
| σ_i | Leading singular values of truncated SVD (r=16) of the kernel tensor | Must be reported **at initialization** as well as during training |
| γ_P | Σ_t arg⟨K̃_t \| K̃_{t+1}⟩ over normalized dominant kernels | Pancharatnam phase on an **open path**: gauge-dependent, not quantized |
| W | (1/2π) Σ_t Δarg⟨K̃_t \| K̃_{t+1}⟩ | Net angular drift. **Not a winding number**: see §5.1 |
| Δ_F | λ_16 − λ_17 of the empirical Fisher | Positivity is generic for distinct eigenvalues. Requires normalization: report λ_16, λ_17 and Δ_F/(λ_16+λ_17) |
| r | mean min(s_i,s_{i+1})/max(s_i,s_{i+1}) | Poisson 0.3863 · GOE 0.5307 · GUE ≈ 0.6027. Covariance spectra follow Wishart/Marchenko–Pastur unless the operator is constructed otherwise |
| Φ | Structural verification against a canonical discrete target | **Undefined for code LM.** No canonical discrete target exists |
| κ_ε, T_eff | Not reported in this run | If added: declare ε ∈ {1e-4,1e-6,1e-8,1e-10}; κ_ε ≈ 1 when ‖Σ‖ ≪ ε is a convergence threshold, not isotropy |

**On Φ.** The companion taxonomy makes Φ the sole arbiter of success. Code language modeling has no canonical discrete target, so Φ cannot be evaluated and the model **cannot** be classified as a discrete crystal. The correct classification is *functional glass*, and by the companion result on continuous-target simulation, that is the appropriate engineering outcome, not a failure mode.

---

## 4. Measured results

Unchanged from the original logs.

**First tier, after two epochs (CodeAlpaca):**

| Metric | Value |
|---|---|
| Training loss | 2.168 |
| Training accuracy | 60.08% |
| Validation loss | 2.199 |
| Validation accuracy | 60.12% |
| Validation perplexity | 9.02 |
| Holdout perplexity | 9.07 |

**Consistency check (passes).** exp(2.199) = 9.016 ≈ 9.02; ln(9.07) = 2.205. The reported perplexities are consistent with the reported losses to within rounding. This check is not trivial: it fails elsewhere in the broader program.

**Optimization diagnostics, end of tier:**

| Metric | Value |
|---|---|
| Dominant subspace rank | r = 16, stable |
| Leading singular values | ≈ [2.383, 2.246] |
| Singular value range over tier | ≈ [2.34, 2.40] |
| Δ_F range | 7.87×10⁻⁴ – 1.54×10⁻³ |
| Δ_F final | 1.347×10⁻³ |
| max W | +0.55 |
| min W | −0.49 |

Validation accuracy marginally exceeds training accuracy while validation loss exceeds training loss. There is no overfitting gap at this stage.

---

## 5. Interpretation: what the diagnostics can and cannot support

### 5.1 The phase statistic is not a winding number, and not a holonomy

Two independent objections, the first decisive and arithmetic:

**(a) No completed turn.** max |W| = 0.55 implies total accumulated angle ≈ 3.46 rad < 2π. **The trajectory never completes a single revolution.** Whatever this statistic measures, it is not a winding number, and round(γ_P/2π) is not an integer invariant of anything. This objection holds independently of gauge considerations and was not noted in the original manuscript.

**(b) Open path.** γ_P is a Pancharatnam phase over an open checkpoint sequence. It is gauge-dependent. To claim topology one must close the loop (interpolation back to θ₀ or a parameter cycle) and verify gauge invariance.

**(c) The original §5.1 is withdrawn.** The claim of «coherent transport along a preferred trajectory on the underlying Grassmannian manifold» is not supported: arg of an inner product is a U(1) phase, not a Grassmannian holonomy; no closed loop was constructed; no null model was tested.

**What survives, and is worth keeping.** γ_P is a reproducible trajectory diagnostic. Reformulated honestly, it is a candidate **meter of residual gauge freedom**: in the companion HPU model, where function resides in kernel phases and 99.996% of magnitudes are near zero, γ_P is large; in the Dirac model, with near-integer weights (broken scaling symmetry), γ_P ≈ 0. The hypothesis is that γ_P tracks motion *along* the gauge orbit rather than in function space. §8 specifies the decisive test.

### 5.2 Spectral stability may be an epiphenomenon

A spectral operator acts as a filter by construction. Leading singular values of a random kernel are Marchenko–Pastur distributed and are also stable. Therefore «leading singular values remained in [2.34, 2.40]» is **not evidence of learned organization** until two controls are run:

1. **Initialization value.** If σ_lead at initialization lies inside [2.34, 2.40], the stability is inherited, not learned.
2. **Random-weight ablation.** Same architecture, untrained weights, same diagnostic pipeline. If the interval and the rank are reproduced, the observation is a property of the parameterization.

This is the same standard the companion manuscript applies to its quantum-simulator chapter, where the classical pipeline was found to be doing the work. It has not yet been applied here.

### 5.3 The Fisher gap requires a null

λ_16 > λ_17 is generic for distinct eigenvalues. «Δ_F became consistently positive» is therefore close to vacuous as stated. The informative quantity is the gap **relative to local mean spacing**, or relative to the Marchenko–Pastur expectation at the same aspect ratio. Report λ_16, λ_17, the normalized gap, and the null comparison. Until then, «a stable functional subspace emerges» is suspended.

### 5.4 r is a free test of whether the complex structure is doing anything

The companion manuscript built a spectral layer with a continuous imaginary-ratio parameter interpolating GOE ↔ GUE. That construction supplies a diagnostic never applied here:

- r ≈ 0.60 → complex structure active (GUE-like)
- r ≈ 0.53 → effectively real (GOE-like); imaginary parameters are dead weight
- r ≈ 0.39 → uncorrelated / localized

This is cheap, requires no retraining, and **directly informs the algebra choice** (real / complex / quaternion / PHM) that the architecture question reduces to. It must be measured on the constructed spectral operator, not on a weight covariance matrix (§3, caveat on r).

### 5.5 Classification

Functional glass. Φ undefined. Underfit at two epochs. This is the correct outcome for a continuous objective and carries no negative connotation.

---

## 6. HRM: a negative result, reported as such

Configuration: L = 3 low-level iterations, H = 2 high-level iterations, persistence window 4, local reasoning window 2. No new trainable parameters; cached hidden-state reuse. Prompt: `#include <stdio.h>`.

| | Baseline | HRM |
|---|---|---|
| Tokens generated | 200 | 234 |
| Wall time | 25.9 s | 111 s |
| Throughput | 7.7 tok/s | 2.1 tok/s |

Slowdown: **3.66×**.

Runtime diagnostics: mean high-level iterations 1.19; mean low-level iterations 5.65; **high-level convergence events 0**; **safety halts 228**; cache reuses 234.

**Reading.** 228 halts / 234 tokens = **97.4% of tokens terminated at the controller limit**. Zero convergence events means the refinement dynamics essentially never settled into an attractor. HRM was active but operated at its safety boundary almost continuously. Generation quality was qualitatively unchanged: local syntax and formatting preserved, algorithmic correctness not improved.

**Reporting requirement (audit item).** Configured H = 2 but mean high-level iterations 1.19; configured L = 3 but mean low-level 5.65 ≈ H×L = 6. These are reconcilable if low-level counts are cumulative across high-level passes and high-level passes terminate early — but the counting convention must be documented explicitly, and «convergence event» and «safety halt» must be given operational definitions. Until then the two averages are not interpretable.

**What is established.** Iterative latent refinement can be layered onto a compact complex-valued transformer without retraining; decoding remains numerically stable and syntactically continuous; the instrumentation exposes inference-time behavior invisible from token probabilities.

**What is not.** Any reasoning gain. The two candidate explanations — insufficient representation depth at this training stage, versus refinement dynamics requiring an explicit training objective — are not distinguished by these data.

---

## 7. Limitations

24.5M parameters; first curriculum tier only; two epochs; underfit. Single run, no seed variance reported. No real-valued baseline. No random-weight control. No initialization spectrum. No null model for the phase statistic. Open-path phase, sub-turn magnitude. Φ undefined for this objective. «Quaternion-inspired» not operationally specified. HRM counting conventions undocumented. Many effects may depend on implementation, initialization, or optimizer choices.

---

## 8. Pre-registered program

Predictions recorded **before** execution. Ordered by cost/benefit.

| # | Experiment | Cost | Falsifiable prediction |
|---|---|---|---|
| 1 | σ_lead at initialization + random-weight ablation, identical pipeline | hours | If σ_lead(init) ∈ [2.34, 2.40], §5.2 stability is inherited. **Predicted: partially yes** |
| 2 | Report λ_16, λ_17, normalized Δ_F vs. MP null | hours | Normalized gap will be far less impressive than the raw positive sign |
| 3 | Surrogate test for W: shuffled and sign-randomized Δarg increments, 1000 replicates | hours | Observed W trajectory will fall **inside** the surrogate envelope |
| 4 | Gauge-fixing: fix one kernel's phase to 0, recompute γ_P | hours | γ_P collapses toward 0 with perplexity unchanged ⟹ gauge mode |
| 5 | Measure r on the constructed spectral operator | hours | r ∈ [0.53, 0.60]; if ≈ 0.53, complex parameters are underused |
| 6 | Closed loop θ_T → θ₀ with gauge-invariance check | days | No stable integer invariant. Decides the topological label |
| 7 | Iso-parameter, iso-token arms: real / complex / PHM n ∈ {1,2,4,8}, ≥3 seeds | days | Optimum at n ∈ {2,4}; real arm slightly worse perplexity, better throughput |
| 8 | κ_ε with ε ∈ {1e-4,1e-6,1e-8,1e-10} + full Σ spectrum + r_eff | hours | κ_ε ≈ 1 vanishes as ε decreases ⟹ convergence threshold, not isotropy |
| 9 | HRM with explicit refinement training objective | weeks | Convergence events > 0 and halts ≪ tokens; otherwise the mechanism is inert at this scale |

**Evaluation for arms 7–9.** Since Φ is undefined, success is perplexity at matched parameter and token budgets with seed variance, plus measurable functional proxies at this scale: AST parse rate of generated completions, indentation consistency, identifier reuse. HumanEval-style scores are expected to be near zero at 24.5M and two epochs and should not be the primary endpoint.

If experiments 1–3 return the predicted results, §5.2 and §5.3 are withdrawn and the paper's contribution reduces to the instrumentation and the negative results. **That outcome is acceptable and is the reason for pre-registering.**

---

## 9. Conclusion

I built and instrumented a small complex-valued code model. It reached perplexity 9.02 while exhibiting bounded singular values, a positive Fisher gap, and sub-turn angular drift. None of these observations is yet separated from its null. The phase statistic completes less than one revolution and is gauge-dependent; the spectral stability has no initialization or random-weight control; the Fisher gap has no normalization.

What the work establishes is that these diagnostics are cheap, reproducible, and expose behavior invisible from scalar loss — and that each requires a specific control before it can support a structural claim. The controls are specified, the predictions are recorded, and the negative outcomes are admissible.

The main takeaway is narrower than in the original edition and better supported: **complex spectral layers are a reasonable engineering choice for compact code models, and the instrumentation to evaluate them properly is now defined.**

---

## Appendix A — Correction table

| Original claim | Status | Reason |
|---|---|---|
| «Net angular drift / winding statistic W» as winding | **Renamed** | max \|W\| = 0.55 < 1: no completed turn |
| «Persistent directional transport on the underlying Grassmannian manifold» (§5.1) | **Withdrawn** | U(1) phase ≠ Grassmannian holonomy; open path; no null model |
| «Stable low-rank structure … more structured than expected from parameter count» | **Suspended** | No initialization value, no random-weight control |
| «Positive Fisher gap indicates a stable functional subspace» | **Reformulated** | λ_r > λ_{r+1} generic; requires normalized gap vs. null |
| «Coherent accumulation rather than unconstrained random fluctuations» | **Suspended** | No surrogate test performed |
| «24.5M parameters» | **Convention required** | Real scalars stored; complex = 2 |
| «Quaternion-inspired elements» | **Specification required** | Hamilton product vs. tying; split vs. full activations |
| HRM «no substantial improvement» | **Retained, strengthened** | 0 convergence events; 228/234 = 97.4% safety halts |
| HRM «did not destabilize decoding» | **Retained** | Measured: syntactic continuity preserved |
| «Complex spectral layers deserve further study» | **Retained** | No superiority claim made |

## Appendix B — Preserved measurements

All numerical values of §4 and §6 are reproduced verbatim from the May 2026 logs. Checkpoint identifiers, script names, and commit hashes must be attached before submission; the original manuscript did not record them, and the companion manuscript's version registry shows why this is mandatory.

## Appendix C — Implementation status (December 2026)

Applied in the repository against this revised edition. Measured values are untouched.

| Item | Where applied |
|---|---|
| §0.1 parameter counting (real scalars; spectral / dense / embedding split) | `topogpt3/diagnostics.py::parameter_count_breakdown`; atlas metadata |
| §0.2 algebra specification | `TopoGPT2Config.SPECTRAL_ALGEBRA`; `QuaternionLinear` / `QuaternionSpectralLayer` docstrings: split activations, block n=4, Hamilton product default, componentwise tying arm |
| §0.3 arithmetic vs. storage | Gauss patch retained (`USE_GAUSS_COMPLEX_MULT`); throughput already recorded by the efficiency meter |
| §3 single metric registry | `topogpt3/diagnostics.py` module docstring |
| §5.1 W renamed and §5.1 withdrawn | `GrassmannianTracker` logs `angular_drift` and `angular_drift_gauge_fixed`; `topogpt3.md`, `tutorial.md`, `essentials.md` corrected |
| §5.2 initialization spectrum + random-weight ablation | `eval/diag_static.py --controls` |
| §5.3 normalized Fisher gap + Marchenko–Pastur null | tracker fields `fisher_lambda_r`, `fisher_lambda_r1`, `fisher_gap_normalized`, `fisher_mp_mean_spacing`, `fisher_gap_vs_mp`; context diagnostic |
| §5.4 r on the constructed spectral operator | `spacing_report` in `eval/diag_static.py` |
| §6 HRM counting conventions | `inference_hrm.py`: documented definitions; `drift_guard_halts` and `iteration_cap_halts` reported separately from convergences |
| §8.3 surrogate test for W | `surrogate_phase_test` (sign randomization; a shuffle leaves the sum invariant) |
| §8.4 gauge fixing | `gauge_comparison` in `eval/diag_static.py --controls` |
| §8.6 closed loop θ_T → θ₀ | `closed_loop_report` (init → trained → init) with gauge-invariance residual |
| §8.8 κ_ε and Σ spectrum | `kappa_epsilon` in `topogpt3/diagnostics.py`; `eval/diag_static.py` |
| §8.7 iso-parameter algebra arms | `SPECTRAL_ALGEBRA ∈ {hamilton, tying}` implemented; n ∈ {1,2,8} and full hypercomplex activations remain open |
| Atlas reflects the specification | `atlas/neural-atlas` recorder exports algebra, activations and block size; viewer rebuilt |

The pre-registered predictions themselves remain unexecuted where they require training runs, multiple seeds, or a second checkpoint; the code paths above exist so that they can be run without further instrumentation work.

---

