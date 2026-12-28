# The neighbour: Extropic's thermodynamic sampling units, checked against our front

Two open-source repositories were asked about, `extropic-ai/thrml` and `extropic-ai/torx`, along
with the demos that come with them. This document says what the company's machine actually is, what
is evidenced and what is projected, what it has to do with this project, and what, if anything, we
should do with it. Every number below that is ours came from `reports/extropic_probe.json`, which is
written by `experiments/extropic_probe.py`.

## 1. What their machine is

Extropic builds a **thermodynamic sampling unit**. It is not a processor that computes an answer; it
is a device that produces samples from a distribution you program into it.

- **The primitive is a p-bit**: a circuit made of ordinary transistors whose output voltage wanders
  between two states in the thermal noise, with the probability of each state set by a control
  voltage. It is a programmable Bernoulli source that costs a few transistors rather than a block of
  arithmetic.
- **The model is an energy-based model**, usually an Ising model: a graph of spins with biases and
  coupling weights. Sampling from it means drawing configurations with probability proportional to
  `exp(-E)`.
- **The algorithm is chromatic Gibbs sampling**: partition the graph into colour classes so that no
  two nodes in a class are neighbours, then update a whole class at once from the previous values,
  class by class. Every update is "compute the node's local field, compare it to noise, take the new
  state", and the local field is the weighted sum of that node's neighbours plus its bias.
- **The product line**: X0 (first silicon, 2025), XTR-0 (a desktop platform around two X0 chips,
  shipped to early partners, plus a small remote cluster), Z1 (announced design: eight cores,
  269,568 p-bits, 215,904 coupling parameters, sixteen neighbours per p-bit, above 50 MHz sampling,
  under 1 W, under 12 mm a side), Z1.5 planned at a US foundry, and a non-binding $75M letter of
  intent with the US Department of Commerce signed in July 2026.
- **The software**: `thrml` is the near-metal layer, block Gibbs sampling and energy-based models in
  JAX, with a pluggable backend so an external package can supply physical execution. `torx` is the
  high level, probabilistic circuits and directed factor graphs, differentiable, hardware agnostic,
  with results reported from XTR-0. `thermalizers` compiles the high level onto the models the
  hardware runs.

The headline algorithm is the **denoising thermodynamic model**: instead of sampling one hard
distribution, run a chain of easier ones, each clamped to the previous step's output, which is
structurally the reverse of a diffusion process. Their published benchmark is binarized Fashion-MNIST
generated from a simulated 70 by 70 grid of sampling cells.

## 2. What is evidenced, and what is projected

This is the part that matters to a project whose rule is that the bench decides.

| claim | status |
| --- | --- |
| p-bits work in silicon | **measured**, on X0, at small scale, and reported by early partners |
| the open-source simulator is correct | **checked here**, below: against exact enumeration |
| Z1's sampling rate, power and density | **announced design targets**, taped out, not characterised by anyone outside the company |
| about 10,000x less energy per sample than a GPU | **a system-level projection**: p-bit measurements plus circuit models plus process assumptions plus simulations, on binarized Fashion-MNIST with a simulated cell array. Not a measured production result, and not a comparison against a frontier model |
| customer names, pricing, volumes | **not published** |

Their own writing says the images in the demo come from **simulations of a 70 by 70 subsection** of
the next chip, and the interactive demos let you watch a sampler draw samples. That is a fair thing
to publish while a chip is in fabrication, and it is exactly why the claim has to be read as a
projection: the animations are the algorithm, not the silicon.

**Our own check of the library.** Before quoting anything from `thrml`, the probe validates it
against exact enumeration of a four-spin Ising model. The worst marginal error is **0.014** against a
tolerance of 0.05, so the simulator reproduces a distribution we can compute independently. That is
the same discipline this project applies to its own RTL, and it is the first thing worth doing with
anyone else's open-source number.

## 3. What one Gibbs sweep actually costs

A sweep over a graph touches each node's field exactly once, so it is `sum(deg(i)) = 2|E|`
multiply-accumulates, and its **depth is the number of colour classes**, because each class needs the
previous class's values. Measured with `thrml` at 1000 samples, and priced on our own generation 7
front (45,085 cells, 64 MACs per cycle, one cycle per tap):

| graph | spins | edges | colour classes (depth) | MACs a sweep | cycles a sweep on our front | integrated autocorrelation |
| --- | --- | --- | --- | --- | --- | --- |
| 8 by 8 lattice, 4 neighbours | 64 | 112 | 2 | 224 | 3.5 | 2.3 |
| 8 by 8 lattice, 8 neighbours | 64 | 210 | 4 | 420 | 6.6 | 2.9 |
| 16-regular circulant | 64 | 476 | 9 | 952 | 14.9 | 11.5 |
| complete graph | 64 | 2,016 | 64 | 4,032 | 63.0 | 9.4 |
| 16-regular circulant, large | 256 | 2,012 | 9 | 4,024 | 62.9 | 17.7 |

Three things fall out of that table.

1. **On sparse graphs the two architectures are depth-comparable.** A four-neighbour lattice is two
   colour steps for a sampling unit and 3.5 cycles on our front. The systolic array is not
   embarrassed by the *structure* of the work.
2. **The cost that separates them is per coupling update, not per sweep.** Ours is a multiplier path
   measured at **520 cells** in generation 9. Theirs is a p-bit, a few transistors and a control
   voltage. That ratio, times the fact that their state lives where it is computed, is the entire
   basis of their energy claim, and it is a device-level argument, not an architectural one.
3. **Density is where their locality constraint bites.** The complete graph needs 64 colour steps:
   every node is its own class, so the parallel axis disappears. Their public writing names this
   limitation and points at extra variables and host assistance as the escape.

## 4. The arithmetic of competing

From the announced Z1 target: 269,568 p-bits times 16 couplings times 50 MHz is
**2.16 x 10^14 coupling updates a second**, at under one watt, which is **4.6 x 10^-15 joules per
coupling update**.

Ours: 64 MACs a cycle at an estimated 122.8 MHz is **7.9 x 10^9 coupling updates a second** per
front, and we have never measured this array's power, so our side of the energy comparison cannot be
stated at all.

The ratio in throughput is **27,440 of our fronts to one Z1 target**, or about **1.24 billion cells**
to match a die smaller than 12 mm on a side. Halving the multiplier count with 2:4 sparsity helps by
2. Doubling the port helps by 2. Nothing in our roadmap closes four to five orders of magnitude, and
pretending otherwise would be the first dishonest number on this project.

**So: sampling is not a workload this machine can win, and it should not try.** The interesting
question is not how to compete with a TSU, it is what a deterministic array is *for* in a world where
one exists.

## 5. What a deterministic array is for, next to a sampler

Three uses, in order of how cheap they are to test.

**1. The evidence layer, applied to somebody else's claim.** Their headline number is a projection
built from measured p-bits, modelled circuits and a simulated array. Nobody outside the company has
published the sample counts, autocorrelation times or acceptance behaviour of the models they quote.
We can: the library is open source, the validation above took twenty minutes, and the table in
section 3 is the shape of the artifact this project already produces for its own designs. A
replication report with a validated sampler, measured mixing, and an operation count per effective
sample is cheap, defensible, and useful to buyers of either machine.

**2. The dense half of a hybrid.** Locality is their constraint and it is exactly where we are
strongest: on a complete graph their sweep is 64 sequential colour steps while ours is 63 cycles, and
ours does not care about graph diameter, only about edge count. If a workload's interactions are long
range, the honest split is dense part on a deterministic front, local part in physics. That is a real
architectural idea and it is testable in simulation: build a graph with a dense core and a sparse
periphery, run the sampler with and without the deterministic core, and count sweeps to a fixed
mixing criterion. Kill it if the hybrid needs more sweeps than the pure local graph, or if the dense
part is under a tenth of the total cost.

**3. A workload for the spike thread.** Section 11.3's probe currently uses a rate-coded LIF layer on
the same 400 images, a benchmark invented for the occasion. A block Gibbs sweep is a better one:
it is somebody else's real algorithm, it is open source, it comes with a validated reference
implementation, and it is the workload the probabilistic-computing direction is actually aiming at.
The 1.5x gate does not change; the denominator gets more honest.

## 6. What not to do

- **Do not pivot to sampling.** The gap is four orders of magnitude in area and energy per coupling
  update, and it is a properties-of-devices gap. A systolic array of int8 multipliers cannot become a
  p-bit array by being reorganised.
- **Do not quote their 10,000x as a fact**, in either direction. It is a projection on a binarized
  Fashion-MNIST benchmark, from a company with silicon in hand, and it is neither verified nor
  refuted.
- **Do not copy the demo.** The animations are a simulated 70 by 70 cell grid. Our own rule is that a
  number on a page has a bundle behind it, and this is where that rule pays: their claim cannot be
  checked by a viewer, ours can.

## 7. The recommendation

Keep the plan's order. The self learner closed the optimization thread's first gate, sparse is still
the novelty thread, and the spike probe is still the cheap bet with a kill criterion. Take two
concrete things from the neighbour and nothing else:

1. **Swap the spike probe's workload** for a validated block-Gibbs sweep on an 8 by 8 derived graph,
   keeping the 1.5x gate and the three-day box. This is a documentation and benchmark change, not a
   hardware one.
2. **Write the replication note**: validated sampler, measured autocorrelation, operations per
   effective sample, and the depth table above, published in the same shape as a generation. One day.

The hybrid is worth exactly one probe, after sparse ships, because it is the only direction here
where our machine has an advantage that is structural rather than numerical, and because it can be
killed in simulation in a day.
