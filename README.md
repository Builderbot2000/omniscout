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

Scouts also run a shell command to add what they find, so `agy` must be allowed to run commands and
to write to the `--out` folder. This has not been tried with the real tool.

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
| `--links` | Links to aim for; everything the scouts add is kept | 30 |
| `--rounds` | Most rounds; later ones only go back to angles that failed or left gaps | 2 |
| `--scout-model`, `--lead-model` | Model for one provider, such as `claude=haiku`; repeatable | see below |
| `--settings` | Settings file to use | `omniscout.toml` here, then `~/.omniscout.toml` |
| `--timeout` | Seconds one scout may take | 900 |
| `--no-check` | Skip checking that links open | off |
| `--out` | Where runs are saved | `runs` |

### Models

Scouts do nearly all the reading, so they use a cheaper model by default: Sonnet for Claude,
GPT-6 Luna for GPT and DeepSeek Flash for DeepSeek. The lead, which studies examples, plans and
learns how sites are searched in a few calls a run, uses each tool's own default model.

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
profile if there is one, the site searches with their results, what every scout added, and
`status.json`, which says whether the run is complete and what went wrong technically.
Every run of one direction file also adds to `runs/indexes/<file name>/index.md`, so finds build
up over time; a typed direction gets an index for that exact text. Scouts are told what is already
there. `log.md` beside it says what each run added. Delete an entry from that `index.md` and it
stays deleted.
Scouts add to the index while they work, so a run that is stopped early keeps what they had added.
The command prints only the number of links and the path, so another AI session can start a run
without filling up its own memory.

## How it works

1. For each linked site it knows nothing about, one provider learns how to search it. Then, if
   the direction has links, one provider picks out the examples, studies them and builds a
   search profile.
2. One provider turns your direction into a brief and splits it into angles that differ in topic
   and in search strategy.
3. Some providers' tools cannot use a site's own search and filters. So the plan includes the
   addresses of filtered searches, tag pages, feeds or open APIs on whichever sites suit the
   direction, and Omniscout opens them itself and hands the results to the scouts. If some cannot
   be read, it asks once for replacements.
   What a provider learns about a site's search is tried, saved in `~/.omniscout/sites` and
   given to later runs. Omniscout learns it again when a search on that site goes wrong. Delete a
   file there to force that sooner.
4. Scouts take one angle each, in turn across the providers, and work at the same time in separate
   processes. They choose and change their own strategy, such as rare tag combinations, a site's
   filters and sort orders, or a creator's other works. If one fails, another
   provider takes over its angle.
5. Each scout puts its finds in the index itself with `omniscout add`, and looks up what is already
   there with `omniscout seen`. Adding uses no AI: it refuses links that do not open, joins
   duplicates, and ranks by rating and by how many scouts found the page.
6. The coordinator, which plans and starts the scouts, never sees what they read or found, and never
   revises or deletes what they added. Scouts report only technical problems to it, such as links
   that fail or searches that ignore their filters. It learns those sites again and sends scouts
   back to angles that failed or left gaps.

## Develop

```sh
uv run pytest
uv run ruff check . && uv run ruff format --check .
```
