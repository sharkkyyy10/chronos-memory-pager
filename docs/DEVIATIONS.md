# Deviations from the build plan

Everything below differs from [BUILD_PLAN.md](BUILD_PLAN.md) or settles something it left open, with the reason.

## Toolkit and site

- **CSP:** the `<meta>` tag omits `frame-ancestors`. Browsers ignore that directive there and log a console
  error, which the required zero-console-errors test rejects. The preview server sends it as a header instead.
- **MBB validator:** section 13 names `scripts/validate_mbb.py`; the appendix and `check.sh` use
  `scripts/validate_mbb.mjs`, which is the one shipped.
- **pytest-xdist** is an extra development dependency: it runs the tests in parallel.
