"""What earlier runs learned about searching each site.

A planner that guesses a site's parameters can get a normal-looking page of unrelated results, so
a provider probes the site, this program tries what it says, and the result is kept for later runs.
"""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

from omniscout import index, searches

SECOND_LEVEL = {"ac", "co", "com", "edu", "go", "gov", "ne", "net", "or", "org"}


def name(url_or_host: str) -> str:
    """The site an address belongs to, so that its subdomains share what is known."""
    text = url_or_host.strip().lower()
    host = (urlsplit(text).hostname if "//" in text else text.split("/")[0]) or ""
    labels = [label for label in re.sub(r"[^a-z0-9.-]", "", host).split(".") if label]
    if len(labels) < 2 or all(label.isdigit() for label in labels):
        return ".".join(labels)
    country = len(labels) > 2 and len(labels[-1]) == 2 and labels[-2] in SECOND_LEVEL
    return ".".join(labels[-3 if country else -2 :])


def load(folder: Path) -> dict[str, dict]:
    """Every saved record that can still be trusted."""
    known = {}
    for path in sorted(folder.glob("*.json")):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(record, dict) and record.get("site") and not record.get("problems"):
            known[record["site"]] = record
    return known


def save(folder: Path, record: dict) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    text = json.dumps(record, ensure_ascii=False, indent=2) + "\n"
    (folder / f"{record['site']}.json").write_text(text, encoding="utf-8")


def mark_wrong(folder: Path, record: dict, problems: list[str]) -> None:
    """Keep a record that stopped working for reading, and probe the site again next time."""
    save(folder, {**record, "problems": problems})


def read_probe(answer: dict, today: date) -> list[dict]:
    """The usable records in a probe's answer."""
    records = {}
    for item in answer.get("sites") if isinstance(answer.get("sites"), list) else []:
        if not isinstance(item, dict) or not (site := name(str(item.get("site") or ""))):
            continue
        rules = item.get("rules") if isinstance(item.get("rules"), list) else []
        record = {
            "site": site,
            "checked": today.isoformat(),
            "rules": [index.clean(rule, 400) for rule in rules if index.clean(rule)][:30],
        }
        for field in ("example_address", "nothing_address"):
            found = searches.read_plan([{"address": item.get(field)}])
            record[field] = found[0]["address"] if found else ""
        records[site] = record
    return list(records.values())


def test(record: dict) -> str:
    """Try a record on the site. Returns what is wrong with it, or an empty string."""
    example, nothing = record["example_address"], record["nothing_address"]
    if not record["rules"] or not example or not nothing:
        return "no rules, or no pair of addresses to try them with"
    if {name(example), name(nothing)} != {record["site"]}:
        return "the addresses to try are on another site"
    pages = searches.open_all([example, nothing])
    found, empty = pages[example], pages[nothing]
    if isinstance(found, searches.SearchError):
        return f"the example search failed: {found}"
    # A site that ignores the search words answers both with a full page.
    if isinstance(empty, str) and len(empty) * 2 > len(found):
        return "a search for a nonsense word returned as much as a real one"
    return ""
