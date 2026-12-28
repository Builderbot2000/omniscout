# Design decisions

What was decided for Omniscout and why. The README describes how a run works step by step.

## A separate program, not a skill for one agent

Omniscout must work with any AI subscription. A skill or plugin would tie it to one agent, so it is
a program that starts each provider's own command-line tool, signed in as the user.

## Providers mix within one run

Scouts from different providers feed one index in the same run, rather than one provider per run.
Every provider is asked the same way: a prompt and a JSON schema go in, one JSON object comes out.

## Browsing stays out of the main session

Scouts do the browsing in separate processes. The command prints only counts and paths, so any AI
session can start a run without filling up its own memory.

Scouts put finds in the index themselves with `omniscout add`. The coordinator gets counts, flags
and technical problems only.

## Cheaper models do the reading

Scouts do nearly all the reading, so by default they use a cheaper model than the lead, which makes
only a few calls. The settings are the same for every provider.

## An example becomes a profile first

When the direction links to an example, one provider studies its page and records its tags, creator,
story and so on. Planning and every scout then search from that profile.

## Any site, with flexible strategy

No site is built in. Scouts choose their own strategy, including a site's filters, and do not only
look at new works. Some providers' tools cannot use a site's own search, so Omniscout opens those
searches itself and hands every scout its results.
