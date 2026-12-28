# Agnosticization plan: Omniscout

Audited at commit `e91ce59` on 2026-12-28. Nothing has been changed except adding this file.

## Verdict

Omniscout is not tied to one agent by design: planning, prompts, settings and the index are shared, and each provider is a thin adapter. It is tied in practice to **tools that can run shell commands on the user's computer**. Since commit `13c8cb4`, every scout must run `omniscout add` itself, which only the DeepSeek adapter confines, which the Gemini adapter probably cannot do, and which no provider has been seen to do in a real run.

The biggest risk is safety. The same commit removed limits that protected the user: GPT now runs with no sandbox and Claude with an unrestricted shell, while both read untrusted web pages.

Targets:

- **Running scouts:** Codex (GPT), Claude Code, Antigravity CLI (Gemini), DeepSeek Harness.
- **Working on this repository:** any agent that reads `AGENTS.md`.

Assumptions:

- Provider portability is in scope for the application code, because it is the product's stated purpose.
- Native Windows is a first-class platform, because real runs happen there.
- "Untested" means no evidence was found. The seven saved runs in the local project folder all predate `omniscout add`: none has the `status.json` that newer runs write.

## Scorecard

| Layer | Blocker | Degraded | Cosmetic | Keep |
| --- | --- | --- | --- | --- |
| Instructions | 0 | 2 | 0 | 0 |
| Skills | 0 | 0 | 0 | 0 |
| Delegation | 0 | 2 | 0 | 0 |
| Enforcement | 3 | 1 | 0 | 1 |
| Integrations | 0 | 0 | 0 | 0 |
| Automation | 0 | 2 | 0 | 0 |
| Application | 4 | 3 | 2 | 1 |
| **Total** | **7** | **10** | **2** | **2** |

There are no agent instruction files, skills, hooks, MCP configs or agent calls in CI, in the repository or in the local copy. No secrets were found in tracked files.

## Findings

### Enforcement

| ID | Location | What is tied | Severity | Disposition | Proposed change |
| --- | --- | --- | --- | --- | --- |
| E1 | `src/omniscout/providers.py:225` | Every GPT call, including planning calls that never write, runs with `danger-full-access`. Before `13c8cb4` it was `read-only` with the shell off. | Blocker | Adapt | Planning: back to `read-only`, shell off. Scouts: `workspace-write` limited to the run folders. |
| E2 | `src/omniscout/providers.py:255-257` | Every Claude call gets `Bash` pre-approved for any command. Claude Code has no shell sandbox on native Windows. | Blocker | Adapt | Planning: no shell. Scouts: approve only the two `omniscout` commands. |
| E3 | `src/omniscout/providers.py:97-107` | Each tool inherits the whole environment, so one provider's tool can read another's API keys. A filter existed and was removed in `13c8cb4`; the commit message does not mention it. | Blocker | Unify | Restore the per-provider key filter, with a test. |
| E4 | `src/omniscout/providers.py:220`, `:253`, `:283` | `writable` is meant to limit where a tool may write. Only the DeepSeek adapter uses it; the other three ignore it silently. | Degraded | Unify | Every adapter must apply the limit or declare that it cannot. A test checks each one. |
| E5 | `src/omniscout/providers.py:204-211`, `:244`, `:307-316` | Lists of features turned off, named per tool. | n/a | Keep | See "Deliberately kept". |

### Application

| ID | Location | What is tied | Severity | Disposition | Proposed change |
| --- | --- | --- | --- | --- | --- |
| A1 | `src/omniscout/prompts.py:277-291`, `src/omniscout/run.py:463-465` | A scout counts as failed unless its tool can run a shell command, write outside its own folder and start this Python. A tool with web access but no shell cannot take part. | Blocker | Rewrite | Accept finds in the scout's JSON answer, which every tool already returns. See decision 1. |
| A2 | `src/omniscout/providers.py:287`, `README.md:29-38` | Gemini runs with `--sandbox`, which Google describes as keeping commands inside the project folder without unapproved web access. Unapproved commands are refused while the run still exits 0. So `omniscout add` is likely to fail unless the user widens global settings. | Blocker | Rewrite | Solved by A1. No global setting beyond `read_url` is then needed. |
| A3 | `src/omniscout/providers.py:291`, `src/omniscout/searches.py:21-22` | The Gemini prompt is a command-line argument. Windows allows about 32,767 characters. A synthetic scout prompt was 23,051 characters with full search results, and 46,439 with a large profile and site rules added. | Blocker | Adapt | Send it on stdin with `--input-format stream-json`, or put the long material in a file in the scout's folder. Verify which one works with `--json-schema`. |
| A4 | `src/omniscout/providers.py:255` | The adapter allows only the tool named `Bash`. On Windows without Git Bash, Claude Code offers PowerShell instead, so the scout has no shell. | Blocker | Rewrite | Solved by A1. If shells stay, allow both. |
| A5 | `src/omniscout/links.py:31-32`, `src/omniscout/store.py:47-56` | Link checks run inside the scout's sandbox. If that sandbox blocks name lookup, the check can report "no such site" and refuse good links as dead. | Degraded | Unify | Check links from Omniscout's own process. Solved by A1. |
| A6 | `src/omniscout/providers.py:350-388`, `src/omniscout/models.py:14` | Adding a fifth provider means editing Python in two files. "Any subscription" currently means these four. | Degraded | Adapt | Keep built-in adapters. Add a generic one from settings: a command that takes the prompt on stdin and prints JSON. `_with_schema` and `extract_json` already do most of this. |
| A7 | `src/omniscout/cli.py:193-206` | `doctor` only checks that a program exists, not that it is signed in, can browse, or can deliver a result. Gaps between providers show up mid-run. | Degraded | Unify | Add `doctor --try`: one tiny question per provider, reporting sign-in, web access and valid JSON. |
| A8 | `src/omniscout/prompts.py:331` | `follow_up` is never called. | Cosmetic | Remove | Delete. |
| A9 | `src/omniscout/shared.py:41`, `README.md:10-12` | `set_synopses` is never called. The README says GPT and Claude worked in a real run, which was true only of the version before `omniscout add`. | Cosmetic | Remove | Delete the function, after checking that no private script uses it. Correct the note. |
| A10 | `src/omniscout/providers.py:172-192` | Finds Codex inside its Windows desktop app. | n/a | Keep | See "Deliberately kept". |

### Delegation

| ID | Location | What is tied | Severity | Disposition | Proposed change |
| --- | --- | --- | --- | --- | --- |
| D1 | `src/omniscout/models.py:14`, `README.md:84-95`, `tests/test_run.py:170` | Cheaper scout models are fixed for three providers. Gemini has none, so its scouts use the tool's default, which may be a costly model. Fixed names also go stale. | Degraded | Unify | Keep each default beside its adapter. Warn at the start of a run when a provider has no scout model set. |
| D2 | `src/omniscout/run.py:248`, `:308`, `:447` | The first provider always plans, which is GPT unless `--with` says otherwise. A failed scout is offered to only one other provider, even when four are available. | Degraded | Unify | Add a `[lead]` provider order to the settings. Try every remaining provider for a failed angle. |

### Instructions

| ID | Location | What is tied | Severity | Disposition | Proposed change |
| --- | --- | --- | --- | --- | --- |
| I1 | Repository root (no `AGENTS.md`) | Standing rules are in Claude's project memory, where other agents cannot see them: stay provider-agnostic, build in no specific site, use the same model settings for all, keep finds away from the coordinator. | Degraded | Unify | Add a short `AGENTS.md` with these rules, the test commands and the module map. |
| I2 | Not in the repository | The design document is a private claude.ai page. | Degraded | Unify | Put the decisions and their reasons in `docs/design.md`, linked from `AGENTS.md`. |

### Automation

| ID | Location | What is tied | Severity | Disposition | Proposed change |
| --- | --- | --- | --- | --- | --- |
| T1 | `tests/fake_tool.py:87-107`, `tests/conftest.py:14-17` | The stand-ins can always run a shell and write anywhere, so tests pass for providers that would fail. They are also POSIX scripts, and CI runs only on Ubuntu. | Degraded | Unify | Add stand-ins with no shell, and one that rejects long arguments. Add a Windows CI job. |
| T2 | `src/omniscout/prompts.py:314` | Not agent-specific, but it blocks a drift check: `ruff` fails on a 101-character line, so CI on `main` has failed since `e91ce59`. | Degraded | Rewrite | Wrap the line. |

## Support matrix

Checked 2026-12-28 unless noted. "Unverified" items are tasks in phase 4 or 5.

### Running scouts

| Capability | Codex | Claude Code | Antigravity CLI | DeepSeek Harness | Source |
| --- | --- | --- | --- | --- | --- |
| Prompt on stdin | Yes, used today and seen in real runs | Yes, used today and seen in real runs | Only with `--input-format stream-json` | Yes, with `-` | [Antigravity](https://antigravity.google/docs/cli/headless.md), [DeepSeek, third party](https://computingforgeeks.com/deepseek-harness-cheat-sheet/) |
| JSON schema for the answer | Yes | Yes | Yes | None found; Omniscout puts the schema in the prompt | Same, plus `claude --help` 2.1.358 |
| Limit where commands may write | `workspace-write` with `writable_roots` | Sandbox on macOS, Linux and WSL2 only | `--sandbox`: project folder | `workspace-write` with `--add-dir` | [Codex](https://learn.chatgpt.com/docs/config-file/config-reference.md), [Claude](https://code.claude.com/docs/en/sandboxing.md), [Antigravity](https://antigravity.google/docs/learn/permissions-and-unattended-runs/) |
| Works on native Windows | Yes, three sandbox types; some need set-up | Tool yes, sandbox no | Unverified | Unverified | [Codex](https://learn.chatgpt.com/docs/windows/windows-sandbox) |
| Network for sandboxed commands | Off until `network_access = true` | By allowed domain | Off unless approved | Unverified | [Codex](https://learn.chatgpt.com/docs/agent-approvals-security.md), rows above |
| Approve one command only, per run | Unverified | Yes, `--allowedTools` patterns | No, global settings file | Unverified | [Claude](https://code.claude.com/docs/en/permissions.md), [Antigravity](https://antigravity.google/docs/permissions) |

### Working on this repository

| Capability | Codex | Claude Code | Antigravity CLI | DeepSeek Harness | Source |
| --- | --- | --- | --- | --- | --- |
| Reads root `AGENTS.md` | Yes | Yes from 2.1.277, when there is no `CLAUDE.md` | Yes | Yes | [Codex](https://learn.chatgpt.com/docs/customization/overview.md) (copy from 2026-12-01), [Claude](https://code.claude.com/docs/en/memory.md), [Antigravity](https://antigravity.google/docs/customization-discovery.md), DeepSeek as above |
| Nested `AGENTS.md` | Yes | Yes | Not below the start folder | Unverified | Same |

One root `AGENTS.md` therefore covers all four with no adapter. Older versions of Claude Code need a one-line `CLAUDE.md` containing `@AGENTS.md`.

## Target layout

```
AGENTS.md                      shared: rules, commands, module map
docs/design.md                 shared: decisions and reasons
src/omniscout/
  prompts.py, run.py, store.py shared: no provider names, no shell assumed
  providers/
    base.py                    shared: process handling, key filter, limits, JSON reading
    codex.py                   adapter
    claude.py                  adapter
    antigravity.py             adapter
    deepseek.py                adapter
    custom.py                  adapter built from omniscout.toml
tests/test_providers.py        shared: the same checks for every adapter
```

Each adapter declares its command, how it takes the prompt, how it limits writing, its default scout model and its own key names.

## Phases

### Phase 1: Restore the safety limits

- Changes: E1, E2, E3, E4, T2. Files: `providers.py`, `prompts.py`, tests.
  - Planning calls get no shell. They worked without one before `13c8cb4`.
  - GPT scouts use `workspace-write`, the two run folders and `network_access = true`. If the Windows sandbox cannot start, the provider is reported as unavailable. It never falls back to full access.
  - Claude scouts may run only `omniscout add` and `omniscout seen`. They lose the `curl` fallback in `prompts.py:301`.
- Done when: a test fails if any adapter passes `danger-full-access`, pre-approves an unrestricted shell or passes on another provider's key, and CI is green.
- Undo: revert one commit.
- Effort: S

### Phase 2: Shared instructions

- Changes: I1, I2. Files: `AGENTS.md`, `docs/design.md`.
- Done when: two different agents, asked "what must a change to this project respect, and how do I test it?", both name the provider rule, the no-specific-site rule and the test commands.
- Undo: delete two files.
- Effort: S

### Phase 3: Deliver finds without a shell

- Changes: A1, A2, A4, A5. Depends on decision 1. Files: `run.py`, `store.py`, `prompts.py`, `providers.py`.
  - A scout returns its finds in its JSON answer, and Omniscout's own code checks and stores them. No planning prompt receives them, so no AI coordinator sees them.
  - What earlier runs found goes into the scout's prompt, cut to a fixed size.
  - The shell is then turned off for every scout where the tool allows it.
- Done when: a stand-in with no shell adds links from all four adapters, and a test confirms that no planning prompt contains a find.
- Undo: revert; phase 1 limits still apply.
- Effort: M

### Phase 4: Even out the adapters

- Changes: A3, A6, A7, A8, A9, D1, D2. Files: `providers/`, `models.py`, `cli.py`, `run.py`, `README.md`.
- Verify first: stdin with a schema on Antigravity CLI.
- Done when: one test file runs the same checks on every adapter, a 60,000-character prompt reaches each stand-in intact, and a provider defined only in `omniscout.toml` completes a run.
- Undo: revert by commit; one commit per finding.
- Effort: M

### Phase 5: Prove it and keep it so

- Changes: T1, plus a CI check that no provider name appears in `prompts.py`, `run.py` or `store.py`.
- Real test: give the same small direction to GPT alone, then to Claude alone, and compare finds, failures and technical issues. Repeat for Gemini and DeepSeek once they are installed and signed in. **This is a real search, so it waits for the owner's go-ahead.** DeepSeek also bills an API key.
- Fill in the unverified rows of the matrix from what is seen.
- Done when: both runs end with `"complete": true` and at least one link, and CI passes on Ubuntu and Windows.
- Undo: remove the CI job.
- Effort: M

## Deliberately kept

| Item | Reason |
| --- | --- |
| E5: per-tool lists of disabled features | They restrict what a scout can do, and each tool names its features differently. Removing them would widen access. |
| A10: finding Codex in its Windows app | A thin adapter for one tool's install location. Nothing else depends on it. |
| Provider names in `--with` and the settings | The user chooses providers by name. The settings have the same shape for all of them. |
| Attribution lines in old commits | History, not behavior. |
| The current hold on new searches | A temporary choice by the owner, so it stays in project memory rather than in the repository. |

## Gaps no plan can close

| Capability | Affected | What users lose |
| --- | --- | --- |
| Subscription instead of an API key | DeepSeek | No subscription for it was found earlier in the project, so runs cost API credit. |
| Shell sandbox on native Windows | Claude Code | If scouts keep a shell, command approval is the only limit. Anthropic's documentation says such rules are not a security boundary around a program. |
| Reading limits | GPT scouts, if they keep a shell | `workspace-write` limits writing, not reading. A misled scout with network access could still send out a file it can read. Phase 3 closes this by removing the shell. |
| Per-run permission to open pages | Gemini | The user must allow `read_url` once in a global settings file. |
| Same reading ability | All | Providers' web tools differ. In the seven saved runs, 8 of 24 GPT scouts and 5 of 21 Claude scouts found no links. Opening site searches centrally helps but does not remove this. |

If phase 3 goes ahead, two current behaviors are reduced:

- A scout stopped partway loses its finds. Finished scouts keep theirs.
- A scout can no longer replace a dead link while it is still working.

## Decisions needed

1. **How should scouts deliver what they find?** Recommended: in their answer, stored by Omniscout's code. It works with every tool, needs no shell and is how the seven saved runs worked. It changes the current rule that scouts write to the index themselves, though no AI coordinator would see the finds. The alternative keeps `omniscout add`, saves finds as they come, and leaves Gemini and Claude on Windows dependent on shell permissions. Blocks phase 3.
2. **Should any other AI tool be usable through settings alone?** Recommended: yes, as one small generic adapter. Blocks only A6 in phase 4.
3. **When may the comparison searches run?** Recommended: after phase 3, with GPT and Claude first. Blocks the real test in phase 5.
