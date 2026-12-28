# Omniscout: instructions for AI agents

These instructions are for any AI agent working on this repository. Omniscout sends AI scouts from
several providers across the web and returns one ranked index of links. How it is used is in
[README.md](README.md). Why it is built this way is in [docs/design.md](docs/design.md); read that
before changing how a run works.

## Rules

- **Work the same with every provider.** GPT, Claude, Gemini and DeepSeek can all take part in one
  run. Anything only one provider's tool needs goes in its adapter in `providers.py`.
- **Use one set of settings.** Model settings have the same shape for every provider: `[scouts]` and
  `[lead]` in `omniscout.toml`.
- **Build in no website.** How a site is searched is learned at run time. Sites named in the README
  and tests are only examples.
- **Keep finds away from the coordinator.** It may see counts, flags and technical problems, never
  what scouts read or found. It never revises or deletes what they added.
- **Describe actions in prompts, not tools.** Say "open the page", not the name of one provider's
  tool.
- **Use only the Python standard library** at run time.

## Where things are

All in `src/omniscout/`:

| File | Holds |
| --- | --- |
| `cli.py` | The `omniscout` command |
| `run.py` | The coordinator: plan, send scouts, handle technical problems |
| `prompts.py` | What planners and scouts are told, and the JSON they return |
| `providers.py` | One adapter per provider's command-line tool |
| `models.py` | Which model each provider uses for which work |
| `sites.py`, `searches.py` | Learning how sites are searched, and opening those searches |
| `store.py`, `shared.py`, `index.py` | Adding finds, the index shared between runs, ranking |
| `links.py` | Checking that links open |

To add a provider, write a function that builds its command and one that reads its answer, then add
both to `PROVIDERS`. Give it a stand-in in `tests/fake_tool.py` and `tests/conftest.py`.

## Test

```sh
uv run pytest
uv run ruff check . && uv run ruff format --check .
```

The tests use stand-ins for the providers' tools, so they need no sign-in. A real
`omniscout scout` run uses the owner's paid plans, so start one only when asked.
