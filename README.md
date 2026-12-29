# Chronos Memory Pager

> Virtual memory for agents, taken all the way.

**[Watch a memory at work](https://chronos-memory-pager.shantpaulchanditala.workers.dev)**

An agent remembers more than its context can hold. This Python library treats the context as RAM and long-term memory
as disk: it fetches a memory when the agent is unsure, instead of at every step. Old memories are summarised while the
agent is idle, child agents share memory until they edit it, and an erased memory takes everything derived from it along.

![Memory over time, one row per person: orange marks are in context, circles were just fetched by a fault, and the panel on the right lists the context](docs/figure.png)

## Quickstart

You need Python 3.11 or newer, and Node 22 for the site.

```bash
git clone https://github.com/sharkkyyy10/chronos-memory-pager.git
cd chronos-memory-pager
bash scripts/setup.sh
```

```python
from chronos_pager.api import Pager

memory = Pager("agent.db", context_budget_tokens=500)
memory.write("Ana's favourite tea is mint.", "fact", ["Ana"], t=0, attribute="favourite tea", value="mint")
memory.write("Ana met Bo at the old library.", entities=["Ana", "Bo"], t=1)
chai = memory.write(
    "Ana's favourite tea is chai.", "fact", ["Ana"], t=2, attribute="favourite tea", value="chai"
)

context = memory.step("What should I pour for Ana?", uncertainty=0.8, t=3)
print(context.text())  # chai is there, mint is not: it is outdated

child = memory.fork("scout")  # shares every page until one side edits it
naive = memory.fork(without=[chai.id])  # an agent that never heard about chai
memory.erase([chai.id])  # gone from this memory, its forks, its summaries and its backups
```

`uncertainty` is any number between 0 and 1 that says how unsure your agent is, such as the entropy of the next token.

## How it works

- **Page faults.** A fault fires when uncertainty rises 1.5 standard deviations above its moving average, or when the
  question names something that nothing in context mentions. It loads the best pages by similarity and shared names. If
  the agent is still unsure, a second fault also searches what was compacted away.
- **Working set.** Pages that were not used for 50 steps leave the context. The token budget is a hard limit.
- **Facts replace each other.** A newer fact about the same thing retires the older one.
- **Sleep.** When the agent is idle, old stretches of 100 steps become merged facts and short summaries, made of
  sentences picked from the memories themselves. The library runs no language model.
- **Forks.** A child copies the list of pages, not the pages. An edit makes a private copy of one page.
- **Erasure by construction.** Every page is encrypted. The key of a summary can only be put together with a key from
  *every* memory it came from, so destroying one key makes all that depended on it unreadable, in backups too. Each
  erasure leaves a receipt in a hash chain.
- **Counterfactual forks.** `fork(without=[…])` leaves pages out together with everything derived from them and
  summarises again what is left. The tests compare it with an agent that really was never told: same pages, same
  beliefs, same answers.

## Results

Three synthetic histories, a personal assistant, a project tracker and a research log, with facts that keep changing.
The question is always the *current* value.

- **Ours loads fewer tokens** than fetching at every step: about half at 128 tokens of context, and a small fraction at
  1,024.
- **Ours beats plain fetching on recall only when the context is very small.** With 256 tokens or more, fetching at
  every step recalls more. If loading tokens costs you nothing, do that, and keep the rest of the pager: the last row
  shows that this combination has the best recall at every size.
- **Retiring outdated facts helps most.** Sleep adds 1.5 points of recall at best. What it buys is a smaller index.

<!-- results: start -->

Recall of the current value, at least 7,492 questions per number:

| Tokens of context | 128 | 256 | 512 | 1024 | 2048 |
| --- | ---: | ---: | ---: | ---: | ---: |
| **ours** | 85.8% | 86.5% | 86.6% | 87.9% | 89.7% |
| fetch at every step | 79.8% | 88.6% | 93.8% | 97.3% | 99.0% |
| ours, nothing retired or compacted | 73.6% | 72.6% | 72.0% | 72.5% | 74.9% |
| fault on unknown names only, LRU | 70.4% | 59.8% | 49.8% | 50.2% | 69.7% |
| newest memories only | 6.9% | 13.6% | 24.2% | 40.5% | 60.3% |
| ours, without sleep | 85.5% | 85.0% | 85.4% | 87.1% | 89.0% |
| ours, but fetching at every step | 88.0% | 92.3% | 95.8% | 98.4% | 99.5% |

Tokens loaded into the context per step:

| Tokens of context | 128 | 256 | 512 | 1024 | 2048 |
| --- | ---: | ---: | ---: | ---: | ---: |
| **ours** | 55 | 65 | 55 | 33 | 24 |
| fetch at every step | 112 | 223 | 432 | 809 | 1435 |
| ours, nothing retired or compacted | 42 | 33 | 26 | 21 | 16 |
| fault on unknown names only, LRU | 45 | 44 | 27 | 1 | 0 |
| newest memories only | 0 | 0 | 0 | 0 | 0 |
| ours, without sleep | 48 | 38 | 28 | 20 | 14 |
| ours, but fetching at every step | 103 | 216 | 420 | 770 | 1293 |

Erased sentences that can still be read, 300 erasures per number:

| Tokens per summary | 24 | 48 | 96 | 192 | in an old backup |
| --- | ---: | ---: | ---: | ---: | ---: |
| **ours** | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| delete the memory only | 11.7% | 20.3% | 32.3% | 34.3% | 100.0% |
| delete it and everything derived from it | 0.0% | 0.0% | 0.0% | 0.0% | 100.0% |

<!-- results: end -->

Every number comes from [results/mbb.json](results/mbb.json) and [results/metrics.json](results/metrics.json), which also
hold confidence intervals and results per history.

## Commands

| Command | What it does |
| --- | --- |
| `chronos-pager simulate --out runs/a.jsonl` | plays a synthetic history and logs every step |
| `chronos-pager erase 12 --db agent.db` | erases a memory and everything derived from it |
| `chronos-pager verify-erasure 12 --db agent.db` | tries every remaining key on what was erased |
| `chronos-pager whatif --without 12 --db agent.db` | shows which beliefs depend on a memory |
| `chronos-pager bench --full --out results/mbb.json` | repeats the benchmark, about four minutes on 16 threads |

The commands are in `.venv/bin` after the setup.

## Honest limits

- The histories are synthetic and the agent is simulated. No language model was run.
- Recall depends directly on the uncertainty signal. The simulated agent misses one gap in twenty; one that is
  wrongly sure more often does worse. At a threshold of 2 standard deviations instead of 1.5, recall collapses.
- Facts must arrive with an entity, an attribute and a value. The pager does not extract them from text.
- The embedding matches words and parts of words, not meaning.
- Erasure covers this memory only, not what the agent already said or sent. A sentence told twice has to be erased
  twice. Keep the key file (`agent.db.vault`) out of backups, or old backups stay readable.
- Ids, times, sizes and who derives from whom are not encrypted, and the receipts are not signed.
- A counterfactual fork says what the memory would hold, not what would have happened. Memories that exist only
  because of the missing one stay, unless you leave them out too.

## Privacy

The library writes two local files, an encrypted database and its keys, and never uses the network. The site is static:
no cookies, no analytics, no third-party requests.

## Prior art

Close prior art exists. This project builds on it and claims a combination, not a new technique.

- **Agent memory as an operating system:** [MemGPT](https://arxiv.org/abs/2310.08560) and
  [Letta](https://docs.letta.com/), including [sleep-time compute](https://arxiv.org/abs/2504.13171).
- **Retrieval when the model is unsure:** [FLARE](https://arxiv.org/abs/2305.06983).
- **Working sets:** [Denning, 1968](https://doi.org/10.1145/363095.363141).
- **Forgetting in agents:** [Deployment-Time Memorization](https://arxiv.org/abs/2606.10062), whose residue score our
  measure follows, [Agentic Unlearning](https://arxiv.org/abs/2602.17692),
  [Execution-State Unlearning](https://arxiv.org/abs/2609.04875),
  [Eternal Sunshine of the Spotless Mind](https://arxiv.org/abs/2609.36414) and
  [Deleted Is Not Forgotten](https://neurips.cc/virtual/2026/176972).
- **Destroying keys instead of data** is established practice, with patents such as
  [US 8,918,651](https://patents.google.com/patent/US8918651B2/en).
- **Copy-on-write snapshots** from operating systems and file systems; Letta lets agents share blocks of memory.

What we add: keys that follow the lineage of derived memories, forks that leave a memory out together with everything
derived from it, and one benchmark that measures each part by switching it off.

## Development

```bash
bash scripts/check.sh           # the quality gate: lint, types, tests, a small benchmark and the site
.venv/bin/chronos-pager report  # write the tables above from the result files
```

See [CONTRIBUTING.md](CONTRIBUTING.md), the [build plan](docs/BUILD_PLAN.md) and
[where we deviated from it](docs/DEVIATIONS.md).

Licensed under [MIT](LICENSE).
