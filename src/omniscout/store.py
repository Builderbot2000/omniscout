"""Where scouts put what they find.

Scouts run `omniscout add` and `omniscout seen` themselves, so what they fetch goes from them to the
index without passing through the coordinator. Only `add` writes to an index, and only scouts run
it. The coordinator may call `ticket`, `status` and `counts`, which never change an index and give
back nothing that was found.

A job is what one run shares: its folders, brief and limits. A ticket is a job plus one scout.
"""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path

from omniscout import index, links, shared


def ticket(job: dict, number: int, angle: str, provider: str) -> Path:
    """Write what one scout needs to add its finds, and return where."""
    path = Path(job["run"]) / "tickets" / f"{number:02}-{provider}.json"
    path.parent.mkdir(exist_ok=True)
    name = f"{number:02}-{provider}-{slug(angle)}.json"
    _write(path, {**job, "angle": angle, "provider": provider, "report": name})
    return path


def add(path: Path, data: bytes) -> dict:
    """Put a scout's finds in the index. Returns what the scout needs to know about them."""
    scout = _read(path)
    # Some shells write UTF-16 when a program's text is saved to a file.
    utf16 = data.startswith((b"\xff\xfe", b"\xfe\xff"))
    given = json.loads(data.decode("utf-16" if utf16 else "utf-8-sig"))
    if not isinstance(given, dict):
        raise ValueError("expected one JSON object")
    new = index.read_report(given, scout["angle"], scout["provider"])
    offered = given.get("findings") if isinstance(given.get("findings"), list) else []
    unusable = len(offered) - len(new.findings)

    dead = []
    if scout["check_links"]:
        results = links.check_all([item["url"] for item in new.findings])
        alive = []
        for item in new.findings:
            state, reason = results[item["url"]]
            if state == "dead":
                dead.append({"url": item["url"], "reason": reason})
            else:
                alive.append({**item, "unverified": index.clean(reason, 120)})
        new.findings = alive

    with _locked(scout):
        report = _report(scout)
        report.findings += new.findings
        report.could_not_open += new.could_not_open + dead
        report.gaps += new.gaps
        _publish(scout, report)
    return {"added": len(new.findings), "without_a_usable_url": unusable, "dead": dead}


def status(path: Path) -> dict:
    """What the coordinator may know about a scout: how much it added, never what."""
    report = _report(_read(path))
    return {"links": len(report.findings), "gaps": bool(report.gaps)}


def seen(path: Path) -> dict:
    """For a scout: what earlier runs found, and what this run's scouts could not cover."""
    scout = _read(path)
    with _locked(scout):
        state = shared.load(Path(scout["combined"]))
        gaps = [gap for report in _reports(scout) for gap in report.gaps]
    run = Path(scout["run"]).name
    # Pages from this run are left in, so that two scouts can agree on one.
    old = [e for e in state["links"] if e.get("added_by") != run] + state["removed"]
    return {"already_found": shared.already_found({"links": old, "removed": []}), "gaps": gaps}


def counts(job: dict) -> dict:
    """How many links the run's scouts added, and how many are new to the request's index."""
    with _locked(job):
        entries = index.merge(_reports(job), leave_out=job["leave_out"])
        state = shared.load(Path(job["combined"]))
    run = Path(job["run"]).name
    new = sum(e.get("added_by") == run for e in state["links"])
    return {"links": len(entries), "new": new}


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40].strip("-") or "run"


def _report(scout: dict) -> index.Report:
    path = Path(scout["run"]) / "scouts" / scout["report"]
    if path.exists():
        return index.Report(**_read(path))
    return index.Report(scout["angle"], scout["provider"])


def _reports(job: dict) -> list[index.Report]:
    folder = Path(job["run"]) / "scouts"
    return [index.Report(**_read(path)) for path in sorted(folder.glob("*.json"))]


def _publish(scout: dict, report: index.Report) -> None:
    _write(Path(scout["run"]) / "scouts" / scout["report"], asdict(report))
    _write_index(scout, _reports(scout))
    mine = index.merge([report], leave_out=scout["leave_out"])
    combined = Path(scout["combined"])
    shared.add(combined, scout["title"], Path(scout["run"]).name, mine)


def _write_index(job: dict, reports: list[index.Report]) -> None:
    entries = index.merge(reports, leave_out=job["leave_out"])
    missed = index.unopened(reports, entries)
    folder = Path(job["run"])
    _write(folder / "index.json", index.as_data(job["brief"], entries, missed))
    shared.replace(folder / "index.md", index.render(job["brief"], entries, missed))


@contextmanager
def _locked(job: dict) -> Iterator[None]:
    """One writer at a time, across scouts and across runs of the same request."""
    folder = Path(job["combined"])
    folder.mkdir(parents=True, exist_ok=True)
    lock = folder / ".lock"
    deadline = time.monotonic() + 120
    while True:
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL))
            break
        except (FileExistsError, PermissionError):
            if time.monotonic() > deadline:
                raise TimeoutError(f"the index stayed locked: {lock}") from None
            try:
                # A writer that was stopped leaves its lock behind.
                if time.time() - lock.stat().st_mtime > 60:
                    lock.unlink()
            except OSError:
                pass
            time.sleep(0.05)
    try:
        yield
    finally:
        lock.unlink(missing_ok=True)


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path: Path, value: object) -> None:
    shared.replace(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")
