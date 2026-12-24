"""One scouting run: plan, send scouts, deal with their technical problems.

This is the coordinator. Scouts write to the index themselves, through `store`. Nothing here may
read what they found, or revise or delete what they added.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from omniscout import index, prompts, searches, shared, sites, store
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
    # Names the index this run adds to; empty to go by the direction's text.
    name: str = ""
    sites: Path = field(default_factory=lambda: Path.home() / ".omniscout" / "sites")


class Sites:
    """What is known about searching sites, probing each at most once a run."""

    def __init__(
        self,
        direction: str,
        providers: list[Provider],
        options: Options,
        say: Callable[[str], None],
    ):
        self.direction, self.providers, self.options, self.say = direction, providers, options, say
        self.records = sites.load(options.sites)
        self.probed: set[str] = set()

    def known(self) -> list[dict]:
        return list(self.records.values())

    def learn(self, addresses: list[str]) -> bool:
        """Probe the sites among these that nothing is known about. True if any was learned."""
        wanted = {sites.name(url) for url in addresses} - set(self.records) - {""}
        return self._probe(sorted(wanted - self.probed), [])

    def relearn(self, wrong: list[dict]) -> None:
        """Probe again the sites whose searches went wrong."""
        problems: dict[str, list[str]] = {}
        for search in wrong:
            if site := sites.name(search["address"]):
                problems.setdefault(site, []).append(f"{search['address']}: {search['problem']}")
        wanted = sorted(set(problems) - self.probed)
        for site in wanted:
            if record := self.records.pop(site, None):
                sites.mark_wrong(self.options.sites, record, problems[site])
        self._probe(wanted, [p for site in wanted for p in problems[site]])

    def _probe(self, wanted: list[str], problems: list[str]) -> bool:
        if not wanted:
            return False
        self.probed |= set(wanted)
        self.say(f"Learning how to search {', '.join(wanted)}")
        learned = False
        for _ in range(2):  # A second try is told why the first did not hold up.
            prompt = prompts.probe(self.direction, wanted, problems)
            try:
                answer = _ask_any(self.providers, prompt, prompts.PROBE_SCHEMA, self.options)
            except RunError as error:
                self.say(f"Could not probe: {error}")
                break
            failed = []
            for record in sites.read_probe(answer, datetime.now().date()):
                if record["site"] not in wanted:
                    continue
                problem = sites.test(record)
                if problem:
                    failed.append(f"{record['site']}: {problem}")
                    continue
                sites.save(self.options.sites, record)
                self.records[record["site"]] = record
                learned = True
                self.say(f"Saved how to search {record['site']}")
            if not failed:
                break
            for problem in failed:
                self.say(f"The rules did not hold up for {problem}")
            wanted = [site for site in wanted if site not in self.records]
            problems = problems + failed
        return learned


@dataclass
class Status:
    """All the coordinator learns about one scout: no page, title or note it came across."""

    angle: str
    provider: str
    links: int = 0
    gaps: bool = False
    error: str = ""
    issues: list[dict] = field(default_factory=list)


@dataclass
class Result:
    folder: Path
    links: int
    failed: int
    index: Path
    new: int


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
    known = Sites(direction, providers, options, say)
    known.learn(_links(direction))
    examples = _example_urls(direction)
    profile = None
    if examples:
        profile, examples = _study(direction, examples, providers, options, known, say)

    def plan() -> dict:
        say(f"Planning with {providers[0].tool}")
        prompt = prompts.plan(direction, profile, options.scouts, started.date(), known.known())
        answer = _ask_any(providers, prompt, prompts.PLAN_SCHEMA, options)
        return _read_plan(answer, options.scouts)

    brief = plan()
    # The planner can pick sites the direction never linked to. Plan again once they are known.
    if known.learn([s["address"] for a in brief["angles"] for s in a["site_searches"]]):
        brief = plan()
    angles = brief.pop("angles")

    folder = _new_folder(out, started, brief["title"])
    _write(folder / "brief.json", {"direction": direction, "models": models, **brief})
    if profile:
        _write(folder / "profile.json", profile)
    say(f"Looking for: {brief['looking_for']}")
    combined = shared.folder_for(out, direction, options.name).resolve()
    job = {
        "run": str(folder),
        "combined": str(combined),
        "title": options.name or brief["title"],
        "brief": brief,
        "leave_out": examples,
        "check_links": options.check_links,
    }
    combined.mkdir(parents=True, exist_ok=True)
    say(f"Scouts add to the index as they work: {combined / 'index.md'}")

    done: list[Status] = []

    def record(complete: bool) -> None:
        scouts = [asdict(status) for status in done]
        _write(folder / "status.json", {"complete": complete, "scouts": scouts})

    record(complete=False)
    searched: set[str] = set()
    for number in range(options.rounds):
        if number:
            angles = _retries(angles, done[-len(angles) :])
            if not angles:
                break
            say("Sending scouts back to angles that failed or left gaps")
        shelves = _search_sites(
            brief, angles, searched, providers, options, known, folder, len(done), say
        )
        found = _send_scouts(
            brief, profile, angles, shelves, providers, options, known, job, len(done), say
        )
        done += found
        issues = [issue for status in found for issue in status.issues]
        record(complete=False)
        known.relearn([i for i in issues if i["kind"] == "broken_search"])

    if all(status.error for status in done) and not any(status.links for status in done):
        reasons = "; ".join(sorted({f"{s.provider}: {s.error}" for s in done}))
        raise RunError(f"every scout failed. {reasons}")

    counts = store.counts(job)
    record(complete=True)
    failed = sum(bool(s.error) for s in done)
    return Result(folder, counts["links"], failed, combined / "index.md", counts["new"])


def _retries(angles: list[dict], statuses: list[Status]) -> list[dict]:
    """The angles worth a second scout, told what went wrong technically the first time."""
    return [
        {**angle, "site_searches": [], "earlier_problems": status.issues}
        for angle, status in zip(angles, statuses, strict=True)
        if status.error or status.gaps
    ]


def _links(direction: str) -> list[str]:
    found = re.findall(r"https?://[!-;=?-~]+", direction)
    urls = [index.web_url(url.rstrip(".,;:!?'\")]}")) for url in found]
    return list(dict.fromkeys(url for url in urls if url))


def _example_urls(direction: str) -> list[str]:
    """The pages the person linked to that may be examples, at most five."""
    return [url for url in _links(direction) if not _is_api(url)][:5]


def _is_api(url: str) -> bool:
    return (urlsplit(url).hostname or "").startswith("api.")


def _study(
    direction: str,
    urls: list[str],
    providers: list[Provider],
    options: Options,
    known: Sites,
    say: Callable[[str], None],
) -> tuple[dict | None, list[str]]:
    """Build a search profile, trying providers until one can open the examples.

    Also returns the links that are examples, because a direction can link to other things too.
    """
    prompt = prompts.profile(direction, urls, known.known())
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


def _search_sites(
    brief: dict,
    angles: list[dict],
    searched: set[str],
    providers: list[Provider],
    options: Options,
    known: Sites,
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
        # Finding nothing is normal for a narrow search, so it says nothing about the rules.
        known.relearn([s for s in failed if s["problem"] != searches.NOTHING])
        _replace_failed(brief, failed, angles, searched, providers, options, known)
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
            name = f"{number:02}-{store.slug(angle['name'])}.json"
            _write(folder / "searches" / name, {"searches": record, "handed_over": shelves[-1]})
    return shelves


def _replace_failed(
    brief: dict,
    failed: list[dict],
    angles: list[dict],
    searched: set[str],
    providers: list[Provider],
    options: Options,
    known: Sites,
) -> None:
    """Ask once for searches that work instead, and add them to the same angles."""
    try:
        prompt = prompts.repair(brief, failed, known.known())
        answer = _ask_any(providers, prompt, prompts.REPAIR_SCHEMA, options)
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
    known: Sites,
    job: dict,
    done: int,
    say: Callable[[str], None],
) -> list[Status]:
    # Ask for more than needed, because scouts overlap and some links turn out dead.
    per_scout = max(3, -(-options.links * 3 // (2 * options.scouts)))

    def scout(position: int) -> Status:
        angle = angles[position]
        # Start on this scout's own provider and fall back to one other.
        turn = (done + position) % len(providers)
        problems = []
        added = 0
        for provider in (providers[turn:] + providers[:turn])[:2]:
            ticket = store.ticket(job, done + position + 1, angle["name"], provider.name)
            today = datetime.now().date()
            prompt = prompts.scout(
                brief, profile, angle, shelves[position], per_scout, today, known.known(), ticket
            )
            try:
                model = options.models.get("scouts", provider.name)
                answer = provider.ask(
                    prompt,
                    prompts.STATUS_SCHEMA,
                    model=model,
                    timeout=options.timeout,
                    writable=[Path(job["run"]), Path(job["combined"])],
                )
                issues = _read_issues(answer)
                if answer.get("could_add") is not True:
                    reasons = "; ".join(i["problem"] for i in issues) or "no reason given"
                    raise ProviderError(f"could not add to the index: {reasons}")
            except ProviderError as error:
                problems.append(f"{provider.name}: {error}")
                say(f"{provider.tool} failed on {angle['name']}: {error}")
                added += store.status(ticket)["links"]
                continue
            status = store.status(ticket)
            added += status["links"]
            say(f"{provider.tool} added {status['links']} links on {angle['name']}")
            for issue in issues:
                say(f"{provider.tool} reported {issue['kind']}: {issue['problem']}")
            return Status(angle["name"], provider.name, added, status["gaps"], issues=issues)
        error = index.clean("; ".join(problems))
        return Status(angle["name"], providers[turn].name, added, error=error)

    say(f"Sending {len(angles)} scouts")
    with ThreadPoolExecutor(max_workers=len(angles)) as pool:
        try:
            return list(pool.map(scout, range(len(angles))))
        except BaseException:
            stop_all()  # Leaving the pool waits for its scouts, so end them first.
            raise


def _read_issues(answer: dict) -> list[dict]:
    items = answer.get("issues") if isinstance(answer.get("issues"), list) else []
    limits = {"kind": 40, "address": 600, "problem": 300}
    return [
        {field: index.clean(item.get(field), limit) for field, limit in limits.items()}
        for item in items
        if isinstance(item, dict) and index.clean(item.get("problem"))
    ]


def _new_folder(out: Path, started: datetime, title: str) -> Path:
    base = f"{started:%Y-%m-%d-%H%M%S}-{store.slug(title)}"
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
    path.write_text(_json(value), encoding="utf-8")


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"
