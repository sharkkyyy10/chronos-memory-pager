# Deviations from the build plan

Everything below differs from [BUILD_PLAN.md](BUILD_PLAN.md) or settles something it left open, with the reason.

## Toolkit and site

- **CSP:** the `<meta>` tag omits `frame-ancestors`. Browsers ignore that directive there and log a console
  error, which the required zero-console-errors test rejects. The preview server sends it as a header instead.
- **MBB validator:** section 13 names `scripts/validate_mbb.py`; the appendix and `check.sh` use
  `scripts/validate_mbb.mjs`, which is the one shipped.
- **pytest-xdist** is an extra development dependency: it runs the tests in parallel.
- **Pre-commit hook:** the appendix version pipes the staged diff into `grep -q`. With `pipefail`, a match near
  the top of a large diff ends the pipe early and counts as "no match", so the hook lets it through.
  `tests/test_hooks.py` proves this; the shipped hook reads the diff from a here-string.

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
