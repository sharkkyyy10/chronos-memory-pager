# Chronos Memory Pager

> Virtual memory for agents, taken all the way.

An agent remembers more than its context can hold. This project treats the context as RAM: memories live on disk as pages and are brought in when the agent is unsure.

**Status:** the pager works and is benchmarked; encryption, erasure and the site are next. The plan is in [docs/BUILD_PLAN.md](docs/BUILD_PLAN.md).

## Development

```bash
bash scripts/setup.sh   # once
bash scripts/check.sh   # the quality gate
```
