"""Merges what the scouts found into one ranked index."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

TRACKING = re.compile(r"^(utm_.*|fbclid|gclid|msclkid|mc_cid|mc_eid|igshid|ref_src)$")


@dataclass
class Report:
    """What one scout brought back."""

    angle: str
    provider: str
    findings: list[dict] = field(default_factory=list)
    could_not_open: list[dict] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)


@dataclass
class Entry:
    url: str
    title: str
    why: str
    source: str
    published: str
    kind: str
    rating: int
    angle: str
    found_by: list[str]
    unverified: str = ""
    synopsis: str = ""

    @property
    def rank(self) -> tuple:
        # Two scouts that agree independently say more than one.
        return (-self.rating, -len(self.found_by), self.title.lower())


def clean(value: object, limit: int = 600) -> str:
    text = "".join(c if c.isprintable() else " " for c in str(value or ""))
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def key(url: str) -> str:
    """The same page under different spellings gives the same key."""
    parts = urlsplit(url)
    host = (parts.hostname or "").removeprefix("www.")
    port = f":{parts.port}" if parts.port not in (None, 80, 443) else ""
    query = sorted(
        (k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not TRACKING.match(k)
    )
    # Some sites route on the fragment, so "#/" and "#!" are part of the address.
    fragment = f"#{parts.fragment}" if parts.fragment.startswith(("/", "!")) else ""
    return f"{host}{port}{parts.path.rstrip('/')}?{urlencode(query)}{fragment}"


def web_url(value: object) -> str | None:
    """The URL if it is a well-formed web address without a login in it, else None."""
    text = str(value or "").strip()
    if not text or any(c.isspace() or not c.isprintable() for c in text):
        return None
    try:
        parts = urlsplit(text)
        _ = parts.port
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None:
        return None
    return text


def _items(value: object) -> list:
    return value if isinstance(value, list) else []


def read_report(answer: dict, angle: str, provider: str) -> Report:
    """Keep the usable parts of a scout's answer."""
    report = Report(angle, provider)
    for item in _items(answer.get("findings")):
        url = web_url(item.get("url")) if isinstance(item, dict) else None
        if url is None:
            continue
        try:
            rating = min(5, max(1, int(item.get("rating"))))
        except (TypeError, ValueError):
            rating = 1
        fields = {k: clean(item.get(k)) for k in ("title", "why", "source", "published", "kind")}
        fields["title"] = fields["title"] or url
        fields["synopsis"] = clean(item.get("synopsis"), 900)
        report.findings.append({"url": url, **fields, "rating": rating})
    for item in _items(answer.get("could_not_open")):
        url = web_url(item.get("url")) if isinstance(item, dict) else None
        if url:
            report.could_not_open.append({"url": url, "reason": clean(item.get("reason"), 200)})
    report.gaps = [clean(gap, 300) for gap in _items(answer.get("gaps")) if clean(gap)]
    return report


def merge(reports: list[Report], leave_out: list[str] | None = None) -> list[Entry]:
    skip = {key(url) for url in leave_out or []}
    entries: dict[str, Entry] = {}
    for report in reports:
        finder = f"{report.provider}: {report.angle}"
        for item in report.findings:
            page = key(item["url"])
            if page in skip:
                continue
            known = entries.get(page)
            if known is None:
                entries[page] = Entry(**item, angle=report.angle, found_by=[finder])
                continue
            if finder not in known.found_by:
                known.found_by.append(finder)
            synopsis = known.synopsis or item.get("synopsis", "")
            if item["rating"] > known.rating:
                found_by = known.found_by
                synopsis = item.get("synopsis") or synopsis
                known = entries[page] = Entry(**item, angle=report.angle, found_by=found_by)
            known.synopsis = synopsis
    return sorted(entries.values(), key=lambda entry: entry.rank)


def unopened(reports: list[Report], entries: list[Entry]) -> list[dict]:
    """Pages no scout could open, leaving out ones another scout did open."""
    seen = {key(entry.url) for entry in entries}
    result = []
    for report in reports:
        for item in report.could_not_open:
            if key(item["url"]) not in seen:
                seen.add(key(item["url"]))
                result.append(item)
    return result


def _text(value: str) -> str:
    """Page text shown as text, so a title cannot add its own links, images or HTML."""
    return re.sub(r"([\\`*_\[\]<>|#!~&])", r"\\\1", value)


def address(url: str) -> str:
    """The URL as it is written in a page."""
    return quote(url, safe=":/?#[]@!$&()*+,;=%~-._'")


def _link(title: str, url: str) -> str:
    return f"[{_text(title)}](<{address(url)}>)"


def render(brief: dict, entries: list[Entry], missed: list[dict]) -> str:
    lines = [f"# {_text(brief['title'])}", "", _text(brief["looking_for"]), ""]
    grouped: dict[str, list[Entry]] = {}
    for entry in entries:
        grouped.setdefault(entry.angle, []).append(entry)
    for angle, group in grouped.items():
        lines += [f"## {_text(angle)}", ""]
        for entry in group:
            details = [f"{entry.rating}/5", entry.kind, entry.source, entry.published]
            lines.append(f"- **{_link(entry.title, entry.url)}**  ")
            about = entry.synopsis or entry.why
            lines.append(f"  {_text(about)}  " if about else "  No synopsis given.  ")
            lines.append("  " + " · ".join(_text(d) for d in details if d) + "  ")
            lines.append(f"  Found by {_text('; '.join(entry.found_by))}")
            if entry.unverified:
                lines[-1] += f". Not verified: {_text(entry.unverified)}"
        lines.append("")
    if not entries:
        lines += ["No links were found.", ""]
    if missed:
        lines += ["## Could not be opened", ""]
        lines += [f"- {_link(m['url'], m['url'])}: {_text(m['reason'])}" for m in missed] + [""]
    return "\n".join(lines)


def as_data(brief: dict, entries: list[Entry], missed: list[dict]) -> dict:
    links = [asdict(e) for e in entries]
    return {"brief": brief, "links": links, "could_not_open": missed}
