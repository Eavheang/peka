# PEKA web client

Next.js UI for PEKA. Routes, auth, data services and scripts are documented in [docs/webclient](../docs/webclient/README.md).

Run it with the rest of the stack from `config/` (`make setup`, then `make up`); see [Getting started](../docs/getting-started.md).

Checks before a PR:

```bash
bun run lint && bun run tsc && bun run test
```
