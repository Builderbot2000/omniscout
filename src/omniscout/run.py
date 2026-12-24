"""One scouting run: plan, scout, fill gaps, merge."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from omniscout import index, links, prompts, searches
from omniscout.models import Models
from omniscout.providers import Provider, ProviderError, stop_all


class RunError(Exception):
    """The run could not produce an index."""


@dataclass
class Options:
    scouts: int = 4
    links: int = 30
    rounds: int = 2
    timeout: int = 900
    models: Models = field(default_factory=Models)
    check_links: bool = True


@dataclass
class Result:
    folder: Path
    links: int
    failed: int


def scouting_run(
    direction: str,
    providers: list[Provider],
    options: Options,
    out: Path,
    say: Callable[[str], None],
) -> Result:
    started = datetime.now()
    names = [provider.name for provider in providers]
    models = {role: options.models.describe(role, names) for role in ("lead", "scouts")}
    say(f"Models for scouts: {models['scouts']}. For planning: {models['lead']}")
    examples = _example_urls(direction)
    profile = None
    if examples:
        profile, examples = _study(direction, examples, providers, options, say)
    say(f"Planning with {providers[0].tool}")
    prompt = prompts.plan(direction, profile, options.scouts, started.date())
    brief = _read_plan(_ask_any(providers, prompt, prompts.PLAN_SCHEMA, options), options.scouts)
    angles = brief.pop("angles")

    folder = _new_folder(out, started, brief["title"])
    _write(folder / "brief.json", {"direction": direction, "models": models, **brief})
    if profile:
        _write(folder / "profile.json", profile)
    say(f"Looking for: {brief['looking_for']}")

    reports: list[index.Report] = []
    searched: set[str] = set()
    for number in range(options.rounds):
        if number:
            angles = _next_angles(brief, profile, reports, providers, options)
            if not angles:
                break
            say("Filling gaps from the first round")
        shelves = _search_sites(
            brief, angles, searched, providers, options, folder, len(reports), say
        )
        reports += _send_scouts(
            brief, profile, angles, shelves, providers, options, folder, len(reports), say
        )

    if all(report.error for report in reports):
        reasons = "; ".join(sorted({f"{r.provider}: {r.error}" for r in reports}))
        raise RunError(f"every scout failed. {reasons}")

    entries = index.merge(reports, leave_out=examples)
    missed = index.unopened(reports, entries)
    if options.check_links:
        entries, dead = _drop_dead(entries, options.links)
        missed += dead
    entries = entries[: options.links]
    _write(folder / "index.json", index.as_data(brief, entries, missed))
    page = index.render(brief, entries, missed, reports)
    (folder / "index.md").write_text(page, encoding="utf-8")
    return Result(folder, len(entries), sum(bool(r.error) for r in reports))


def _example_urls(direction: str) -> list[str]:
    """The pages the person linked to that may be examples, at most five."""
    found = re.findall(r"https?://[!-;=?-~]+", direction)
    urls = [index.web_url(url.rstrip(".,;:!?'\")]}")) for url in found]
    return list(dict.fromkeys(url for url in urls if url and not _is_api(url)))[:5]


def _is_api(url: str) -> bool:
    return (urlsplit(url).hostname or "").startswith("api.")


def _study(
    direction: str,
    urls: list[str],
    providers: list[Provider],
    options: Options,
    say: Callable[[str], None],
) -> tuple[dict | None, list[str]]:
    """Build a search profile, trying providers until one can open the examples.

    Also returns the links that are examples, because a direction can link to other things too.
    """
    prompt = prompts.profile(direction, urls)
    for provider in providers:
        say(f"Studying {len(urls)} linked page(s) with {provider.tool}")
        try:
            model = options.models.get("lead", provider.name)
            answer = provider.ask(
                prompt, prompts.PROFILE_SCHEMA, model=model, timeout=options.timeout
            )
        except ProviderError as error:
            say(f"{provider.tool} could not study them: {error}")
            continue
        others = _not_examples(answer)
        examples = [url for url in urls if index.key(url) not in others]
        if not examples:
            say("The linked pages are not examples, so no profile is needed")
            return None, []
        profile = _read_profile(answer)
        if profile:
            tags = sum(len(example["tags"]) for example in profile["examples"])
            say(f"Profile ready: {tags} tags, {len(profile['queries'])} searches to try")
            return profile, examples
        say(f"{provider.tool} could not open them")
    say("Continuing without a profile")
    return None, urls


def _not_examples(answer: dict) -> set[str]:
    """Keys of the links that the study says are there for another reason."""
    items = answer.get("examples") if isinstance(answer.get("examples"), list) else []
    marked = [i for i in items if isinstance(i, dict) and i.get("is_example") is False]
    return {index.key(url) for item in marked if (url := index.web_url(item.get("url")))}


def _read_profile(answer: dict) -> dict | None:
    """The usable parts of a profile, or None if no example was opened."""

    def texts(value: object, limit: int) -> list[str]:
        items = value if isinstance(value, list) else []
        return [index.clean(item) for item in items if index.clean(item)][:limit]

    examples = []
    for item in answer.get("examples") if isinstance(answer.get("examples"), list) else []:
        if not isinstance(item, dict) or item.get("opened") is not True:
            continue
        if item.get("is_example") is False:
            continue
        example = {k: index.clean(item.get(k), 1500) for k in ("url", "title", "creator")}
        example["summary"] = index.clean(item.get("summary"), 1500)
        example |= {k: texts(item.get(k), 40) for k in ("tags", "facts", "other_works")}
        examples.append(example)
    if not examples:
        return None
    combined = {
        k: texts(answer.get(k), 20) for k in ("essence", "incidental", "site_search", "queries")
    }
    return {"examples": examples, **combined}


def _ask_any(providers: list[Provider], prompt: str, schema: dict, options: Options) -> dict:
    """Ask the first provider that answers."""
    problems = []
    for provider in providers:
        try:
            model = options.models.get("lead", provider.name)
            return provider.ask(prompt, schema, model=model, timeout=options.timeout)
        except ProviderError as error:
            problems.append(f"{provider.name}: {error}")
    raise RunError("no provider could plan the run. " + "; ".join(problems))


def _read_angles(value: object, limit: int) -> list[dict]:
    angles = []
    for item in value if isinstance(value, list) else []:
        if isinstance(item, dict) and index.clean(item.get("name")):
            angle = {k: index.clean(item.get(k)) for k in ("name", "focus", "leave_to_others")}
            angle["site_searches"] = searches.read_plan(item.get("site_searches"))
            angles.append(angle)
    return angles[:limit]


def _read_plan(answer: dict, scouts: int) -> dict:
    angles = _read_angles(answer.get("angles"), scouts)
    if not angles:
        raise RunError("the plan had no angles to scout")
    lists = {
        k: [index.clean(v) for v in answer.get(k) or [] if index.clean(v)]
        for k in ("interesting_when", "skip")
        if isinstance(answer.get(k) or [], list)
    }
    return {
        "title": index.clean(answer.get("title"), 80) or "Scouting run",
        "looking_for": index.clean(answer.get("looking_for")),
        "freshness": index.clean(answer.get("freshness")),
        **lists,
        "angles": angles,
    }


def _next_angles(
    brief: dict,
    profile: dict | None,
    reports: list[index.Report],
    providers: list[Provider],
    options: Options,
) -> list[dict]:
    gaps = [gap for report in reports for gap in report.gaps]
    gaps += [f"Nobody covered: {report.angle}" for report in reports if report.error]
    if not gaps:
        return []
    covered = [{"angle": r.angle, "links": len(r.findings)} for r in reports if not r.error]
    prompt = prompts.follow_up(brief, profile, covered, gaps, options.scouts)
    try:
        answer = _ask_any(providers, prompt, prompts.FOLLOW_UP_SCHEMA, options)
    except RunError:
        return []  # The first round still makes a useful index.
    return _read_angles(answer.get("angles"), options.scouts)


def _search_sites(
    brief: dict,
    angles: list[dict],
    searched: set[str],
    providers: list[Provider],
    options: Options,
    folder: Path,
    done: int,
    say: Callable[[str], None],
) -> list[str]:
    """Open each angle's searches and return what its scout is handed."""
    for angle in angles:
        # Two scouts with the same results would do the same work twice.
        fresh = [s for s in angle["site_searches"] if index.key(s["address"]) not in searched]
        angle["site_searches"] = list({index.key(s["address"]): s for s in fresh}.values())
        searched |= {index.key(s["address"]) for s in fresh}
    planned = [s for angle in angles for s in angle["site_searches"]]
    if not planned:
        return [""] * len(angles)

    say(f"Opening {len(planned)} searches on the sites themselves")
    pages = searches.open_all([s["address"] for s in planned])
    failed = [
        {**s, "problem": str(pages[s["address"]])}
        for s in planned
        if isinstance(pages[s["address"]], searches.SearchError)
    ]
    if failed:
        say(f"{len(failed)} could not be read, so asking for replacements")
        _replace_failed(brief, failed, angles, searched, providers, options)
        added = [s for angle in angles for s in angle["site_searches"]]
        pages |= searches.open_all([s["address"] for s in added if s["address"] not in pages])

    shelves = []
    (folder / "searches").mkdir(exist_ok=True)
    for number, angle in enumerate(angles, done + 1):
        opened = [(s, pages[s["address"]]) for s in angle["site_searches"]]
        good = [(s, page) for s, page in opened if isinstance(page, str)]
        shelves.append(searches.shelf(good))
        if opened:
            say(f"{len(good)} of {len(opened)} searches worked for {angle['name']}")
            record = [
                {**s, "problem": "" if isinstance(page, str) else str(page)} for s, page in opened
            ]
            name = f"{number:02}-{_slug(angle['name'])}.json"
            _write(folder / "searches" / name, {"searches": record, "handed_over": shelves[-1]})
    return shelves


def _replace_failed(
    brief: dict,
    failed: list[dict],
    angles: list[dict],
    searched: set[str],
    providers: list[Provider],
    options: Options,
) -> None:
    """Ask once for searches that work instead, and add them to the same angles."""
    try:
        answer = _ask_any(providers, prompts.repair(brief, failed), prompts.REPAIR_SCHEMA, options)
    except RunError:
        return  # The scouts can still search for themselves.
    items = answer.get("searches") if isinstance(answer.get("searches"), list) else []
    waiting = {s["address"] for s in failed}
    for item in items:
        replaces = item.get("replaces") if isinstance(item, dict) else None
        new = searches.read_plan([item])
        if replaces not in waiting or not new or index.key(new[0]["address"]) in searched:
            continue
        waiting.remove(replaces)
        searched.add(index.key(new[0]["address"]))
        for angle in angles:
            if replaces in [s["address"] for s in angle["site_searches"]]:
                angle["site_searches"] += new


def _send_scouts(
    brief: dict,
    profile: dict | None,
    angles: list[dict],
    shelves: list[str],
    providers: list[Provider],
    options: Options,
    folder: Path,
    done: int,
    say: Callable[[str], None],
) -> list[index.Report]:
    # Ask for more than needed, because scouts overlap and some links turn out dead.
    per_scout = max(3, -(-options.links * 3 // (2 * options.scouts)))

    def scout(position: int) -> index.Report:
        angle = angles[position]
        today = datetime.now().date()
        prompt = prompts.scout(brief, profile, angle, shelves[position], per_scout, today)
        # Start on this scout's own provider and fall back to one other.
        turn = (done + position) % len(providers)
        problems = []
        for provider in (providers[turn:] + providers[:turn])[:2]:
            try:
                model = options.models.get("scouts", provider.name)
                answer = provider.ask(
                    prompt, prompts.FINDINGS_SCHEMA, model=model, timeout=options.timeout
                )
            except ProviderError as error:
                problems.append(f"{provider.name}: {error}")
                say(f"{provider.tool} failed on {angle['name']}: {error}")
                continue
            report = index.read_report(answer, angle["name"], provider.name)
            say(f"{provider.tool} found {len(report.findings)} links on {angle['name']}")
            break
        else:
            first = providers[turn].name
            report = index.Report(angle["name"], first, error=index.clean("; ".join(problems)))
        name = f"{done + position + 1:02}-{report.provider}-{_slug(angle['name'])}.json"
        _write(folder / "scouts" / name, asdict(report))
        return report

    say(f"Sending {len(angles)} scouts")
    with ThreadPoolExecutor(max_workers=len(angles)) as pool:
        try:
            return list(pool.map(scout, range(len(angles))))
        except BaseException:
            stop_all()  # Leaving the pool waits for its scouts, so end them first.
            raise


def _drop_dead(entries: list[index.Entry], wanted: int) -> tuple[list[index.Entry], list[dict]]:
    """Check links from the top until enough good ones are found."""
    good: list[index.Entry] = []
    dead: list[dict] = []
    rest = entries
    while rest and len(good) < wanted:
        batch, rest = rest[: wanted - len(good)], rest[wanted - len(good) :]
        results = links.check_all([entry.url for entry in batch])
        for entry in batch:
            state, reason = results[entry.url]
            if state == "dead":
                dead.append({"url": entry.url, "reason": reason})
                continue
            entry.unverified = index.clean(reason, 120)
            good.append(entry)
    return good, dead


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40].strip("-") or "run"


def _new_folder(out: Path, started: datetime, title: str) -> Path:
    base = f"{started:%Y-%m-%d-%H%M%S}-{_slug(title)}"
    for suffix in ["", *(f"-{n}" for n in range(2, 100))]:
        folder = out / (base + suffix)
        try:
            folder.mkdir(parents=True)
        except FileExistsError:
            continue
        (folder / "scouts").mkdir()
        return folder.resolve()
    raise RunError(f"could not create a folder in {out}")


def _write(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
