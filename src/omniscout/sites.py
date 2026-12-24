"""Searches that Omniscout runs itself, because some scouts cannot use a site's own filters.

Each site gives a guide for the planner and a function that turns one search into works.
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass

from omniscout import index

USER_AGENT = "omniscout"
PER_SEARCH = 40
# What one scout is handed. Some tools take the prompt as an argument, which Windows limits.
SHELF_CHARACTERS = 12_000

LOOK_IN = ("tags", "everywhere")
STATUSES = ("any", "ongoing", "finished", "short")
ORDERS = ("updated", "points", "bookmarks", "monthly", "longest", "oldest")


class SiteError(Exception):
    """The site did not answer a search."""


@dataclass(frozen=True)
class Site:
    guide: str
    search: Callable[[dict], tuple[int, list[dict]]]


def _syosetu(search: dict) -> tuple[int, list[dict]]:
    """See https://dev.syosetu.com/man/api/."""
    query = {
        "out": "json",
        "of": "t-n-w-s-k-gl-nt-e-ga",
        "lim": PER_SEARCH,
        "word": search["words"],
        "notword": search["without"],
        "order": {
            "updated": "new",
            "points": "hyoka",
            "bookmarks": "favnovelcnt",
            "monthly": "monthlypoint",
            "longest": "lengthdesc",
            "oldest": "old",
        }[search["order"]],
    }
    if search["look_in"] == "tags":
        query["keyword"] = 1
    if search["status"] != "any":
        query["type"] = {"ongoing": "r", "finished": "er", "short": "t"}[search["status"]]
    count, *novels = _get_json("https://api.syosetu.com/novelapi/api/", query)
    works = []
    for novel in novels:
        if novel.get("noveltype") == 2:
            length = "one-shot"
        else:
            state = "ongoing" if novel.get("end") == 1 else "finished"
            length = f"{novel.get('general_all_no')} chapters, {state}"
        works.append(
            {
                "url": f"https://ncode.syosetu.com/{novel['ncode'].lower()}/",
                "title": index.clean(novel.get("title"), 120),
                "creator": index.clean(novel.get("writer"), 60),
                "tags": index.clean(novel.get("keyword"), 200),
                "facts": f"{length}, last chapter {str(novel.get('general_lastup'))[:10]}",
                "summary": index.clean(novel.get("story"), 200),
            }
        )
    return int(count["allcount"]), works


SITES = {
    "syosetu": Site(
        "syosetu (小説家になろう), Japanese web novels at ncode.syosetu.com. Write the words in "
        "Japanese.",
        _syosetu,
    ),
}


def guide() -> str:
    """What planners are told about these searches."""
    sites = "\n".join(f"- {site.guide}" for site in SITES.values())
    return f"""Some sites can be searched for you before the scouts start, with the site's own \
filters:
{sites}
When one of them suits the direction, give each angle that should use it 2 to 4 site_searches, \
and vary them between angles. The angle's scout receives the results. For each search:
- words: separated by spaces. A work must match every word, so use one to three.
- without: words that rule a work out, or an empty string
- look_in: "tags", or "everywhere" to include titles, summaries and creators
- status: any, ongoing, finished or short
- order: updated, points, bookmarks, monthly, longest or oldest. Only the first {PER_SEARCH} \
works are read, so choose what brings the best ones forward.
Make one search per angle broad enough to be sure of results. Leave site_searches empty when no \
listed site suits the direction."""


def read_searches(value: object) -> list[dict]:
    """The usable searches in a planner's answer, at most four."""

    def choice(item: dict, name: str, allowed: tuple[str, ...]) -> str:
        return item[name] if item.get(name) in allowed else allowed[0]

    searches = []
    for item in value if isinstance(value, list) else []:
        if not isinstance(item, dict) or item.get("site") not in SITES:
            continue
        words = index.clean(item.get("words"), 100)
        if words:
            searches.append(
                {
                    "site": item["site"],
                    "words": words,
                    "without": index.clean(item.get("without"), 100),
                    "look_in": choice(item, "look_in", LOOK_IN),
                    "status": choice(item, "status", STATUSES),
                    "order": choice(item, "order", ORDERS),
                }
            )
    return searches[:4]


def run_search(search: dict) -> tuple[int, list[dict]]:
    """How many works match, and the first of them."""
    try:
        return SITES[search["site"]].search(search)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise SiteError(str(error) or type(error).__name__) from error


def fill_shelf(results: list[list[dict]], seen: set[str]) -> list[dict]:
    """Take works from each search in turn, skipping ones already handed out, until it is full."""
    shelf: list[dict] = []
    room = SHELF_CHARACTERS
    for rank in range(max(map(len, results), default=0)):
        for works in results:
            if rank >= len(works):
                continue
            work = works[rank]
            size = len(json.dumps(work, ensure_ascii=False))
            if index.key(work["url"]) in seen:
                continue
            if size > room:
                return shelf
            seen.add(index.key(work["url"]))
            shelf.append(work)
            room -= size
    return shelf


def _get_json(address: str, query: dict) -> list:
    url = f"{address}?{urllib.parse.urlencode(query)}"
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.load(response)
