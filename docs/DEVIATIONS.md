# Deviations from the build plan

Everything below differs from [BUILD_PLAN.md](BUILD_PLAN.md) or settles something it left open, with the reason.

## Toolkit and site

- **CSP:** the `<meta>` tag omits `frame-ancestors`. Browsers ignore that directive there and log a console
  error, which the required zero-console-errors test rejects. The preview server sends it as a header instead; the live site does not.
- **MBB validator:** section 13 names `scripts/validate_mbb.py`; the appendix and `check.sh` use
  `scripts/validate_mbb.mjs`, which is the one shipped.
- **pytest-xdist** is an extra development dependency: it runs the tests in parallel.
- **Pre-commit hook:** the appendix version pipes the staged diff into `grep -q`. With `pipefail`, a match near
  the top of a large diff ends the pipe early and counts as "no match", so the hook lets it through.
  `tests/test_hooks.py` proves this; the shipped hook reads the diff from a here-string.
- **Deploy script:** two fixes after real deploys failed. Cloudflare answers every asset upload but the last with
  HTTP 202, which the script did not accept. And `curl … | grep -q` fails under `pipefail` when `grep` stops
  reading early, so the check of the fallback route now reads the whole page.

## Pager

- **Facts are retired when a newer one is written,** not only during sleep. Otherwise an old value could be
  returned as current until the next idle period. The benchmark measures the pager with and without this.
- **Time is part of the text in context** (`@120 …`), and its tokens count, because a reader needs it to tell old
  from new.
- **A deep fault** is a second fault for the same question at the same step ("still unsure"), or one for which the
  hot pages have no useful hit. Only a deep fault searches pages that were compacted away.
- **Summaries are filtered when shown.** A summary line that states an outdated fact is left out of the context,
  while the stored summary stays as it was.
- **Embeddings are not stored.** They are a function of the text, so they are computed again on load. This also
  keeps them from revealing anything once pages are encrypted.
- **Tokens** are words and punctuation marks, counted without a model's vocabulary.

## Benchmark

- **`--full` plays 5,000 steps** per history, two histories for each of three workloads (30,000 steps per point),
  and takes about four minutes on 16 threads.
- **The host may ask twice.** If it is still unsure after a step, it repeats the question once; the second fault is
  a deep one. The extra tokens count.
- **Settings were chosen on seed 900001 only** (`top_k`, `min_lines`). The benchmark uses seeds 1234 and 1235.
- **Two ablations were added.** `no_sleep` keeps the retiring of outdated facts but never merges or summarises.
  `always_retrieve_ours` keeps consolidation but fetches at every step, which shows what faulting costs in recall.
  `no_consolidation` has neither retiring nor sleep.
- **`always_retrieve` fills the whole budget** instead of stopping at a fixed number of pages. That makes it a
  stronger baseline.
- **`metrics.json`** beside `mbb.json` holds the other metrics, per workload.

## Erasure

- **Keys live in a second file** (`<database>.vault`), not in the database. SQLite copies rows into its log, free
  pages and backups, so a key inside it could outlive its deletion. The key file must stay out of backups.
- **"Wrapped with every source key" means n-of-n sharing.** The key of a derived page is the XOR of one random share
  per source, and each share is encrypted under that source's key. All shares are needed.
- **Encryption keys are not seeded.** They come from the operating system, which is the one exception to the rule
  that all randomness is seeded. Recorded traces and results do not depend on them.
- **Only written pages can be erased.** A derived page would come back at the next sleep; erase its sources.
- **Erasing also reaches copy-on-write copies** of a page in every namespace. A copy is host-supplied text with a key
  of its own, so it is destroyed explicitly rather than by lineage.
- **The hash of a receipt covers a JSON list** of its parts, not their plain concatenation, which would be ambiguous.
- **One process at a time.** The key file is locked while a memory is open, because an erasure could not reach what
  another process holds in its working memory.
- **`mbb.json` has an extra key, `extra_tasks`,** for the residue task, since the format describes one task per file.
  The budget there is the largest size of a summary.
- **A third method, `cascade_delete`,** was added to the residue task. It is the stronger baseline: it finds and
  deletes every derived page, and fails only in backups.
- **Two settings are varied in the full benchmark:** the spike threshold and the share of gaps that the host does not
  notice. The results depend on both.

## Counterfactual forks

- **A name is optional, and the flag is an environment variable.** `pager.fork(without=[…])` names the fork itself.
  `MOONSHOT=0` hides the `whatif` command and leaves its section out of the site; the default is on, because every
  acceptance check passes. The method itself is always there.
- **Such a fork starts with an empty context** and a fresh moving average, since both may have been shaped by the
  pages left out. The exact comparison with a pager that was never told therefore starts both with an empty context.
- **Only written pages can be left out.** Leaving out a derived page means leaving out its sources.
- **Pages that would come out the same are kept.** Consolidating an epoch again reuses every merged fact and summary
  whose text and sources did not change, so they stay shared.
- **Ties no longer depend on the ids of derived pages.** Otherwise two equal memories could rank equally good pages
  differently. The benchmark was run again after this change and gave the same numbers.
