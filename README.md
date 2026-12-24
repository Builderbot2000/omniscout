# Omniscout

Give Omniscout a direction and it sends AI scouts across the web, then hands you one ranked index
of links worth opening. Scouts can come from different providers in the same run, so GPT, Claude,
Gemini and DeepSeek can all feed one index.

Omniscout starts each provider's own command-line tool, signed in as you. That means GPT, Claude
and Gemini runs can use the plan you already pay for.

> [!NOTE]
> GPT and Claude scouts have worked together in a real run on Windows. Gemini and DeepSeek have
> only been tested with stand-ins for their tools.

## Set up

You need Python 3.11 or newer and at least one of these:

| Name | Tool | Sign in | Pays for runs |
| --- | --- | --- | --- |
| `gpt` | [Codex](https://learn.chatgpt.com/docs/codex/cli) (`codex`) | `codex login` | ChatGPT plan |
| `claude` | [Claude Code](https://code.claude.com/docs) (`claude`) | run `claude` once | Claude plan |
| `gemini` | [Antigravity CLI](https://antigravity.google/docs/cli/headless/) (`agy`) | run `agy` once | Google plan |
| `deepseek` | [DeepSeek Harness](https://deepseek.com/harness) (`dsh`) | set `DEEPSEEK_API_KEY` | API credit |

On Windows, the Codex desktop app is enough: Omniscout finds the tool inside it.

DeepSeek Harness asks for Node.js 24.22 or newer: `npm install -g @deepseek-ai/dsh`.

Antigravity CLI refuses to open pages unattended until you allow it. Add this to
`~/.gemini/antigravity-cli/settings.json`. It applies to everything you do with `agy`, not only
Omniscout:

```json
{ "permissions": { "allow": ["read_url(*)"] } }
```

If an API key such as `ANTHROPIC_API_KEY` or `OPENAI_API_KEY` is set, that provider's tool may bill
the key instead of your plan. Unset it to be sure.

Then install Omniscout and see which tools it finds:

```sh
uv tool install git+https://github.com/Builderbot2000/omniscout
omniscout doctor
```

## Use

```sh
omniscout scout "small workshops that still make mechanical calculators"
omniscout scout "new ideas in tidal power" --with gpt,claude --scouts 6 --links 40
```

If you have an example of what you want, put its link in the direction:

```sh
omniscout scout "stories similar in spirit to https://ncode.syosetu.com/n9270jl/"
```

Omniscout first opens the example and builds a search profile from it: its tags, creator, length,
story and tone, and how its site can be searched. Every scout then searches from that profile.

Other links are fine too, such as a site to look on. Omniscout works out which ones are examples.

For a longer direction, write it in a file and pass `@direction.txt`.

| Option | Meaning | Default |
| --- | --- | --- |
| `--with` | Providers to mix | every installed one |
| `--scouts` | Scouts per round | 4 |
| `--links` | Most links in the index | 30 |
| `--rounds` | Most rounds; later ones only fill gaps | 2 |
| `--scout-model`, `--lead-model` | Model for one provider, such as `claude=haiku`; repeatable | see below |
| `--settings` | Settings file to use | `omniscout.toml` here, then `~/.omniscout.toml` |
| `--timeout` | Seconds one scout may take | 900 |
| `--no-check` | Skip checking that links open | off |
| `--out` | Where runs are saved | `runs` |

### Models

Scouts do nearly all the reading, so they use a cheaper model by default: Sonnet for Claude,
GPT-6 Luna for GPT and DeepSeek Flash for DeepSeek. The lead, which studies examples, plans and
looks for gaps in a few calls a run, uses each tool's own default model.

The same settings work for every provider. To change them, create `omniscout.toml`:

```toml
[scouts]
claude = "haiku"
gpt = "gpt-6.2-sol"
deepseek = "deepseek-flash"
gemini = "..."  # names depend on your account: run `agy models`

[lead]
claude = "opus"
```

Write `"default"` to use a tool's own default. Gemini scouts do so until you choose a model.
`omniscout doctor` shows the models in use, and each run records them in `brief.json`.

Each run gets a folder with `index.md` to read, `index.json` for other programs, the brief, the
profile if there is one, the site searches with their results, and what every scout brought back.
The command prints only the number of links and the path, so another AI session can start a run
without filling up its own memory.

## How it works

1. If the direction has links, one provider picks out the examples, studies them and builds a
   search profile.
2. One provider turns your direction into a brief and splits it into angles that differ in topic
   and in search strategy.
3. Some providers' tools cannot use a site's own search and filters. So the plan includes the
   addresses of filtered searches, tag pages, feeds or open APIs on whichever sites suit the
   direction, and Omniscout opens them itself and hands the results to the scouts. If some cannot
   be read, it asks once for replacements.
4. Scouts take one angle each, in turn across the providers, and work at the same time in separate
   processes. They choose and change their own strategy, such as rare tag combinations, a site's
   filters and sort orders, or a creator's other works. If one fails, another
   provider takes over its angle.
5. If scouts report gaps, a second round may fill them.
6. Omniscout merges the results without AI: it joins duplicates, ranks by rating and by how many
   scouts found the page, and checks that links open.

Omniscout cannot open searches that need a sign-in, that only appear in a full browser, or that
sit behind bot checks. It also follows each site's `robots.txt`. On those sites, scouts search with
their own tools.

## Safety

Web pages can contain text that tries to steer an AI. Scouts start in an empty folder, and each
provider's keys are hidden from the others.
Omniscout's own page opening refuses addresses on private networks.

- **Claude Code** gets only web search and page reading.
- **Codex** has its shell, apps and plugins off and runs in its read-only sandbox.
- **DeepSeek Harness** has its shell, file and subagent tools off and runs read-only. Its page
  reader can reach addresses on your own network.
- **Antigravity CLI** runs in its terminal sandbox under your own permission rules, so keep those
  tight.

## Develop

```sh
uv run pytest
uv run ruff check . && uv run ruff format --check .
```
