"""The index that every run of one request adds to.

`links.json` holds it, `index.md` is for reading and `log.md` says what each run changed. Deleting
an entry from `index.md` removes it for good.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, fields
from pathlib import Path

from omniscout import index


def folder_for(out: Path, direction: str, name: str = "") -> Path:
    """One folder per direction file, or per exact text for a direction typed in."""
    if not name:
        words = re.sub(r"[^a-z0-9]+", "-", direction.lower()).strip("-")[:40].strip("-")
        name = f"{words or 'request'}-{hashlib.sha1(direction.encode()).hexdigest()[:8]}"
    return out / "indexes" / name


def load(folder: Path) -> dict:
    """The saved index, after taking out whatever was deleted from index.md."""
    try:
        state = json.loads((folder / "links.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"links": [], "removed": []}
    page = folder / "index.md"
    if page.exists():
        text = page.read_text(encoding="utf-8")
        deleted = [e for e in state["links"] if f"(<{index.address(e['url'])}>)" not in text]
        state["removed"] += deleted
        state["links"] = [e for e in state["links"] if e not in deleted]
    return state


def set_synopses(folder: Path, title: str, synopses: dict[str, str]) -> int:
    """Fill in what entries are about, by address. Returns how many were filled."""
    state = load(folder)
    by_page = {index.key(url): index.clean(text, 900) for url, text in synopses.items()}
    filled = 0
    for entry in state["links"]:
        if text := by_page.get(index.key(entry["url"])):
            entry["synopsis"] = text
            filled += 1
    _save(folder, title, state)
    return filled


def already_found(state: dict) -> list[dict]:
    return [{"url": e["url"], "title": e["title"]} for e in state["links"] + state["removed"]]


def add(folder: Path, title: str, run: str, entries: list[index.Entry]) -> int:
    """Merge one run's entries in. Returns how many links this run has added."""
    state = load(folder)
    known = {index.key(e["url"]): e for e in state["links"]}
    removed = {index.key(e["url"]) for e in state["removed"]}
    for entry in entries:
        page = index.key(entry.url)
        if page in removed:
            continue
        new = asdict(entry)
        old = known.get(page)
        if old is None:
            known[page] = {**new, "added_by": run, "seen_in": [run], "changed_by": []}
            continue
        if run not in old["seen_in"]:
            old["seen_in"].append(run)
        found_by = list(dict.fromkeys(old["found_by"] + new["found_by"]))
        new["synopsis"] = new["synopsis"] or old.get("synopsis", "")
        old["synopsis"] = old.get("synopsis") or new["synopsis"]
        if entry.rating > old["rating"]:
            old.update(new)
            if run != old["added_by"] and run not in old["changed_by"]:
                old["changed_by"].append(run)
        old["found_by"] = found_by
    state["links"] = list(known.values())
    _save(folder, title, state)
    return sum(e["added_by"] == run for e in state["links"])


def _save(folder: Path, title: str, state: dict) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    names = [field.name for field in fields(index.Entry)]
    entries = [index.Entry(**{n: e[n] for n in names if n in e}) for e in state["links"]]
    entries.sort(key=lambda entry: entry.rank)
    brief = {"title": title, "looking_for": f"{len(entries)} links"}
    replace(folder / "links.json", json.dumps(state, ensure_ascii=False, indent=2) + "\n")
    replace(folder / "index.md", index.render(brief, entries, []))
    replace(folder / "log.md", _log(state))


def _log(state: dict) -> str:
    runs = sorted({run for e in state["links"] for run in e["seen_in"]}, reverse=True)
    lines = ["# What each run changed", ""]
    for run in runs:
        lines += [f"## {run}", ""]
        lines += [
            f"- added {e['url']} {e['title']}" for e in state["links"] if e["added_by"] == run
        ]
        lines += [
            f"- changed {e['url']} {e['title']}" for e in state["links"] if run in e["changed_by"]
        ]
        lines.append("")
    return "\n".join(lines)


def replace(path: Path, text: str) -> None:
    """Swap in the whole file at once, so stopping a run cannot leave half of one."""
    draft = path.with_name(path.name + ".tmp")
    draft.write_text(text, encoding="utf-8")
    draft.replace(path)
