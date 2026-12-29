# Chronos Memory Pager

> Virtual memory for agents, taken all the way.

An agent remembers more than its context can hold. This project treats the context as RAM: memories live on disk as pages and are brought in when the agent is unsure.

**Status:** bootstrap. The committed benchmark only measures how often an old note is still inside a fixed context window; there is no pager yet. The plan is in [docs/BUILD_PLAN.md](docs/BUILD_PLAN.md).

## Development

```bash
bash scripts/setup.sh   # once
bash scripts/check.sh   # the quality gate
```
