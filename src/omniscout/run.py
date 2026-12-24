"""One scouting run: plan, scout, fill gaps, merge."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from omniscout import index, links, prompts
from omniscout.providers import Provider, ProviderError, stop_all


class RunError(Exception):
    """The run could not produce an index."""


@dataclass
class Options:
    scouts: int = 4
    links: int = 30
    rounds: int = 2
    timeout: int = 900
    models: dict[str, str] = field(default_factory=dict)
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
    say(f"Planning with {providers[0].tool}")
    prompt = prompts.plan(direction, options.scouts, started.date())
    brief = _read_plan(_ask_any(providers, prompt, prompts.PLAN_SCHEMA, options), options.scouts)
    angles = brief.pop("angles")

    folder = _new_folder(out, started, brief["title"])
    _write(folder / "brief.json", {"direction": direction, **brief})
    say(f"Looking for: {brief['looking_for']}")

    reports: list[index.Report] = []
    for number in range(options.rounds):
        if number:
            angles = _next_angles(brief, reports, providers, options)
            if not angles:
                break
            say("Filling gaps from the first round")
        reports += _send_scouts(brief, angles, providers, options, folder, len(reports), say)

    if all(report.error for report in reports):
        reasons = "; ".join(sorted({f"{r.provider}: {r.error}" for r in reports}))
        raise RunError(f"every scout failed. {reasons}")

    entries = index.merge(reports)
    missed = index.unopened(reports, entries)
    if options.check_links:
        entries, dead = _drop_dead(entries, options.links)
        missed += dead
    entries = entries[: options.links]
    _write(folder / "index.json", index.as_data(brief, entries, missed))
    page = index.render(brief, entries, missed, reports)
    (folder / "index.md").write_text(page, encoding="utf-8")
    return Result(folder, len(entries), sum(bool(r.error) for r in reports))


def _ask_any(providers: list[Provider], prompt: str, schema: dict, options: Options) -> dict:
    """Ask the first provider that answers."""
    problems = []
    for provider in providers:
        try:
            model = options.models.get(provider.name)
            return provider.ask(prompt, schema, model=model, timeout=options.timeout)
        except ProviderError as error:
            problems.append(f"{provider.name}: {error}")
    raise RunError("no provider could plan the run. " + "; ".join(problems))


def _read_angles(value: object, limit: int) -> list[dict]:
    angles = []
    for item in value if isinstance(value, list) else []:
        if isinstance(item, dict) and index.clean(item.get("name")):
            angle = {k: index.clean(item.get(k)) for k in ("name", "focus", "leave_to_others")}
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
    brief: dict, reports: list[index.Report], providers: list[Provider], options: Options
) -> list[dict]:
    gaps = [gap for report in reports for gap in report.gaps]
    gaps += [f"Nobody covered: {report.angle}" for report in reports if report.error]
    if not gaps:
        return []
    covered = [{"angle": r.angle, "links": len(r.findings)} for r in reports if not r.error]
    prompt = prompts.follow_up(brief, covered, gaps, options.scouts)
    try:
        answer = _ask_any(providers, prompt, prompts.FOLLOW_UP_SCHEMA, options)
    except RunError:
        return []  # The first round still makes a useful index.
    return _read_angles(answer.get("angles"), options.scouts)


def _send_scouts(
    brief: dict,
    angles: list[dict],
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
        prompt = prompts.scout(brief, angle, per_scout, datetime.now().date())
        # Start on this scout's own provider and fall back to one other.
        turn = (done + position) % len(providers)
        problems = []
        for provider in (providers[turn:] + providers[:turn])[:2]:
            try:
                model = options.models.get(provider.name)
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
