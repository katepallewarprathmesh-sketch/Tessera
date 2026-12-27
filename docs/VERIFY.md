# Tessera: how to reproduce every number

Nothing in this repository asks you to trust a table. Every figure in
[RESULTS.md](RESULTS.md) comes out of a command on this page, and most of those commands are
deterministic: the same run gives the same counters.

```bash
git clone <this repo> tessera && cd tessera
pip install -r requirements.txt                       # numpy, onnx, scikit-learn
export PATH=$HOME/.cache/eda/oss-cad-suite/bin:$PATH   # the open source EDA toolchain
python3 tools/check_toolchain.py                      # what this machine can do
make tests                                            # the whole suite, ~30 s
```

`check_toolchain.py` prints which tiers are available. Tier 1 (the integer reference, the cost
models and the pages) needs only Python. Tier 2 adds simulation. Tier 3 adds synthesis and
timing. Every check that needs a tier it does not have says so and skips, rather than guessing.

---

## The 30 second version

| you want to know | run | what you get |
| --- | --- | --- |
| does the arithmetic work | `python3 tests/test_all.py` | 21 checks: bit exactness, cycle counts, area, the pages |
| what does a digit cost | `make netbanked` | whole network on the shipped memory build |
| is it really bit exact | `make netsram` | 400 held out digits, three layer boundaries, no tolerance |

---

## The evidence, in the order it was built

Each row is one question and the command that answers it. Runtimes are on a four core laptop.

| question | command | runtime | result |
| --- | --- | --- | --- |
| Does one tile compute the right answer? | `make sim` | 1 min | 12 tile configurations, from K of 1 to 128, bit exact |
| Does the whole network? | `make net` | 4 min | conv1, conv2 and the logits identical to the reference |
| Which memory can actually be built? | `make p7` | ~20 min | six architectures, 400 digits each, one bit exact winner |
| Does the cost model agree with the machine? | `make p7-cal` | 2 min | model against simulation, stage by stage |
| What does the memory logic cost? | `make p7-synth` | ~10 min | cells and area of the new buffers |
| Are the two buffer builds equivalent? | `make memequiv` | 2 min | 235 reads, 0 errors, lane by lane |
| How fast is it? | `make p9` | ~10 min | static timing on both mappings |
| Where does the idle time come from? | `make p10` | 3 min | 206 cycles, located to two tiles |
| What is the best build overall? | `make p11` | 5 min | one Pareto point: 3,406 cycles, 0.530 mm² |
| Can the mesh be pipelined? | `make p12` | ~15 min | 162.0 MHz estimate, 1.26×, and the system stays at 122.8 |
| Is the repository reproducible? | `make p71` | 1 min | 12 checks: fresh clone, determinism, authorship |
| Can the activation store be a memory? | `make p14` | 2 s | 1,139 line reads, 416 line writes, 0 mismatches over 512 lines |
| What does banking cost the store? | `make actstore` | 1 s | 2 cycles in a batch where a write loses its bank |
| Does the network still work on it? | `make p14net` | 4 min | 400 images, 3,406 cycles, 98.75 %, bit exact, 0 dropped writes |
| What does a wider fill buy? | `make p13` | 8 min | 254 fewer fill cycles, 0 fewer cycles, 206 stalls either way |
| Does a surrogate earn its keep? | `make hil` | 3 min | 3 of 3 seeds reach 3,406 cycles, and 13 of 48 builds tie there |
| What is physical, and what is not? | `make p15` | 1 s | the measured list, and the five things no tool here can produce |

`make repro` runs `p71`, `p10` and `p11` together and takes about ten minutes; that is the quick
evidence run when you want to see the machine's own numbers without sitting through everything.

---

## Accuracy and the pages

| question | command | runtime |
| --- | --- | --- |
| does the network hold up on digits it never saw | `python3 chip/model/crossval.py` | ~15 min |
| how far does it fall outside its training distribution | `python3 chip/model/eval_mnist.py` | 2 min, needs the MNIST files |
| does the browser agree with the reference | `python3 chip/tools/check_page.py` | 2 min, 1,797 digits |
| rebuild the demo page from its template | `python3 chip/model/build_page.py` | instant |
| check the three public pages before a deploy | `make site` / `make sitebrowser` | 6 s / 40 s |

`chip/model/npu_model.js` carries the weights and the held out digits, so the harness runs with
no downloads. The optional MNIST set is described in `chip/data/GET_DATA.md`.

---

## The mapping engine

```bash
python3 run_optimizer.py --model resnet18 --array 16x16 --objective latency
python3 optimizer/memory_policy7.py     # the memory search and its feasibility masks
```

The engine prices a mapping analytically, improves it four ways, distils the search into a
policy, and a compiler validates what comes out. Reproducibility of the learned half is checked
over five seeds by `experiments/reproducibility.py`.

---

## What the checks are allowed to skip

A check that cannot run says so in words and continues; it never passes by default. Concretely:

- no simulation toolchain → the cycle checks report the missing tier and skip
- no synthesis toolchain → area checks skip
- no standard cell library → timing skips
- no MNIST files → the out of distribution check skips and says which files are missing

So a green run on a machine without the toolchain means "everything that could be checked
passed", and the printed tier list at the top tells you what that covered.
