"""Opens a site's own search pages for the scouts, because some of their tools cannot.

The planner works out the addresses at run time, so any site with public search pages, tag
pages, feeds or an open API can be used.
"""

from __future__ import annotations

import json
import re
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from urllib.parse import quote, urljoin, urlsplit
from urllib.robotparser import RobotFileParser

from omniscout import index, links

USER_AGENT = "Mozilla/5.0 (compatible; omniscout)"
MOST_BYTES = 3_000_000
PER_ANGLE = 4
# What one scout is handed. Some tools take the prompt as an argument, which Windows limits.
SHELF_CHARACTERS = 16_000


class SearchError(Exception):
    """The search page could not be read. The message says why."""


def read_plan(value: object) -> list[dict]:
    """The usable searches in a planner's answer."""
    found = []
    for item in value if isinstance(value, list) else []:
        if not isinstance(item, dict):
            continue
        # Planners often leave spaces and non-Latin words as they are.
        written = quote(str(item.get("address") or "").strip(), safe="%/:=&?~#+!$,;'@()*[]")
        address = index.web_url(written)
        if address:
            rest = {k: index.clean(item.get(k), 300) for k in ("shows", "item_address")}
            found.append({"address": address, **rest})
    return found[:PER_ANGLE]


def open_all(addresses: list[str]) -> dict[str, str | SearchError]:
    """Read each address: different sites at the same time, one site's pages in turn."""
    by_site: dict[str, list[str]] = {}
    for address in dict.fromkeys(addresses):
        by_site.setdefault(urlsplit(address).netloc.lower(), []).append(address)

    def one_site(site: list[str]) -> dict[str, str | SearchError]:
        pages: dict[str, str | SearchError] = {}
        try:
            rules = _robots(site[0])
        except SearchError as error:
            return dict.fromkeys(site, error)
        for address in site:
            try:
                if not rules.can_fetch("omniscout", address):
                    raise SearchError("the site asks programs not to read this address")
                pages[address] = to_text(*_fetch(address), address)
            except SearchError as error:
                pages[address] = error
        return pages

    pages: dict[str, str | SearchError] = {}
    if by_site:
        with ThreadPoolExecutor(max_workers=8) as pool:
            for result in pool.map(one_site, by_site.values()):
                pages |= result
    return pages


def shelf(results: list[tuple[dict, str]]) -> str:
    """The results one scout is handed, with an equal share of the room for each search."""
    parts = []
    for search, text in results:
        head = f"Search: {search['shows']}\nAddress: {search['address']}\n"
        if search["item_address"]:
            head += f"Address of one result: {search['item_address']}\n"
        parts.append(head + _cut(text, SHELF_CHARACTERS // len(results) - len(head)))
    return "\n\n".join(parts)


def _cut(text: str, room: int) -> str:
    if len(text) <= room:
        return text
    kept = text[: max(room, 0)]
    # Never leave half a link behind.
    return kept[: kept.rfind("\n")] if "\n" in kept else kept


def _robots(address: str) -> RobotFileParser:
    rules = RobotFileParser()
    try:
        body, _ = _fetch(urljoin(address, "/robots.txt"))
        rules.parse(body.decode("utf-8", "replace").splitlines())
    except SearchError as error:
        status = getattr(error.__cause__, "code", 0)
        if not 400 <= status < 500:
            raise
        rules.parse([])  # The site has no rules.
    return rules


def _fetch(address: str) -> tuple[bytes, str]:
    try:
        with links.open_public(address, USER_AGENT, timeout=20) as response:
            return response.read(MOST_BYTES), response.headers.get("Content-Type") or ""
    except urllib.error.HTTPError as error:
        raise SearchError(f"site answered {error.code}") from error
    except Exception as error:  # noqa: BLE001 - one odd site must not end the run
        reason = getattr(error, "reason", error)
        raise SearchError(str(reason) or type(reason).__name__) from error


def to_text(body: bytes, content_type: str, address: str) -> str:
    """The readable part of a web page, feed or JSON answer."""
    text = _decode(body, content_type)
    if "json" in content_type or text.lstrip()[:1] in ("[", "{"):
        try:
            return _json_lines(json.loads(text))
        except ValueError as error:
            raise SearchError("the answer was not readable JSON") from error
    if "html" not in content_type and "xml" not in content_type and "<" not in text[:200]:
        raise SearchError(f"not a page that can be read ({content_type or 'unknown type'})")
    page = _Page(address)
    page.feed(text.replace("<![CDATA[", "").replace("]]>", ""))
    page.close()
    readable = page.text()
    if page.links < 3:
        raise SearchError("the page had no list of results; it may need a browser or a sign-in")
    return readable


def _decode(body: bytes, content_type: str) -> str:
    named = re.search(r"charset=[\"']?([\w-]+)", content_type) or re.search(
        r"(?:charset|encoding)=[\"']?([\w-]+)", body[:2000].decode("ascii", "ignore")
    )
    try:
        return body.decode(named[1] if named else "utf-8", "replace")
    except LookupError:
        return body.decode("utf-8", "replace")


def _json_lines(value: object) -> str:
    def shorten(item: object) -> object:
        if isinstance(item, dict):
            short = {key: shorten(inner) for key, inner in item.items()}
            return {key: inner for key, inner in short.items() if inner not in (None, "", [], {})}
        if isinstance(item, list):
            return [shorten(inner) for inner in item]
        if isinstance(item, str) and not item.startswith("http"):
            return index.clean(item, 200)
        return item

    value = shorten(value)
    if isinstance(value, dict):
        # Answers usually wrap their results in one long list.
        lists = [inner for inner in value.values() if isinstance(inner, list)]
        value = max(lists, key=len, default=[value])
    items = value if isinstance(value, list) else [value]
    if not items:
        raise SearchError("the search had no results")
    return "\n".join(json.dumps(item, ensure_ascii=False) for item in items)


class _Page(HTMLParser):
    """Turns a page into lines of text with its links written as [text](address)."""

    SKIP = {"script", "style", "noscript", "template", "svg", "select", "button", "textarea"}
    SKIP |= {"nav", "footer"}
    INLINE = {"a", "abbr", "b", "bdi", "cite", "code", "em", "font", "i", "img", "mark", "q"}
    INLINE |= {"rb", "rp", "rt", "ruby", "s", "small", "span", "strong", "sub", "sup", "time", "u"}

    def __init__(self, address: str):
        super().__init__()
        self.address = address
        parts = urlsplit(address)
        self.site = f"{parts.scheme}://{parts.netloc}"
        self.lines = [""]
        self.links = 0
        self.skipping = 0
        self.main: list[int] = []
        self.link: tuple[str, list[str]] | None = None

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skipping += 1
        if self.skipping:
            return
        values = dict(attrs)
        if tag == "main" and not self.main:
            self.main.append(len(self.lines))
        if tag not in self.INLINE:
            self._break()
        if tag == "a" and values.get("href"):
            self._end_link()
            self.link = (values["href"], [])
        elif tag == "link" and values.get("href") and values.get("rel", "alternate") == "alternate":
            self.links += 1  # An Atom feed's entry.
            self.lines[-1] += f"[link]({self._short(values['href'])})"
        elif tag == "img" and self.link and values.get("alt"):
            self.link[1].append(values["alt"])

    def handle_startendtag(self, tag, attrs):
        if tag not in self.SKIP:
            self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skipping = max(0, self.skipping - 1)
            return
        if self.skipping:
            return
        if tag == "a":
            self._end_link()
        if tag == "main" and len(self.main) == 1:
            self._break()
            self.main.append(len(self.lines))
        if tag not in self.INLINE:
            self._break()

    def handle_data(self, data):
        if self.skipping:
            return
        if self.link:
            self.link[1].append(data)
            return
        self.lines[-1] += data
        if data.strip().startswith(("http://", "https://")):
            self.links += 1  # An RSS feed writes its links as text.

    def _break(self):
        if self.link:
            self.link[1].append(" ")
        elif self.lines[-1]:
            self.lines.append("")

    def _end_link(self):
        if not self.link:
            return
        (href, words), self.link = self.link, None
        text = index.clean(" ".join("".join(words).split()), 200)
        target = self._short(href)
        if text and target:
            self.links += 1
            self.lines[-1] += f"[{text}]({target})"
        else:
            self.lines[-1] += text

    def _short(self, href: str) -> str:
        """The full address, or only its path on the page's own site to save room."""
        try:
            full = urljoin(self.address, href.strip())
        except ValueError:
            return ""
        if not full.startswith(("http://", "https://")):
            return ""
        return full.removeprefix(self.site) if full.startswith(self.site + "/") else full

    def text(self) -> str:
        self._end_link()
        lines = self.lines[slice(*self.main)] if len(self.main) == 2 else self.lines
        clean = (index.clean(line, 500) for line in lines)
        return "\n".join(dict.fromkeys(line for line in clean if line))
