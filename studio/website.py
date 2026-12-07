"""Read a channel's website and write channels/<slug>/website.md (`channel website`).

Fetching is plain Python (httpx), politely: robots.txt first (RFC 9309, for the product token
`reel-studio`, else `*`), then the sitemap (the `Sitemap:` lines of robots.txt, else /sitemap.xml)
to find pages, else the links of the home page. One request at a time, an honest generic
User-Agent, HTML only, a size cap per page, at most `pages` pages of the same site.

SSRF guard: only http(s), and every address the host name resolves to must be a public one (no
10/8, 172.16/12, 192.168/16, 127/8, link-local, ...), checked again on every redirect.

Then one call to the configured LLM writes the brief (what the site promotes, links worth sending
people to, tone, what not to say) and returns the "I read it as" summary and a suggested ending.
"""
from __future__ import annotations

import ipaddress
import re
import socket
import time
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urljoin, urlsplit, urlunsplit
from xml.etree import ElementTree

import httpx

USER_AGENT = "reel-studio (+https://github.com/reel-studio; reads a site its owner gave it)"
TOKEN = "reel-studio"                    # the product token robots.txt groups are matched against
MAX_PAGE_BYTES = 1_500_000
MAX_TEXT_PER_PAGE = 6000
MAX_REDIRECTS = 5
TIMEOUT = 15.0
DEFAULT_PAGES = 6
MAX_PAGES = 20
BRIEF_FILE = "website.md"
ROBOTS_TTL = 24 * 3600                   # RFC 9309: a cached robots.txt is good for up to 24 hours
_robots_cache: dict[str, tuple[float, "Robots"]] = {}
GOOD_PATHS = ("about", "product", "shop", "store", "newsletter", "subscribe", "book", "course",
              "pricing", "services", "work", "blog", "podcast", "join", "membership")

Resolver = Callable[[str], list[str]]
# tests set these (httpx.MockTransport, a fake resolver, no pause between requests)
TRANSPORT: httpx.BaseTransport | None = None
RESOLVER: Resolver | None = None
DELAY = 0.5


class WebsiteError(ValueError):
    def __init__(self, message: str, hint: str = ""):
        super().__init__(message)
        self.hint = hint


# ---------- SSRF guard ----------

def _resolve(host: str) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except socket.gaierror as e:
        raise WebsiteError(f"can't find {host}: {e.strerror or e}", "check the address") from None
    return sorted({i[4][0] for i in infos})


def is_public(addr: str) -> bool:
    ip = ipaddress.ip_address(addr.split("%")[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast
                                 or ip.is_reserved or ip.is_unspecified)


def check_url(url: str, resolver: Resolver | None = None) -> str:
    """The URL, normalised, if it is http(s) on a host that resolves to public addresses only."""
    url = (url or "").strip()
    if url and "://" not in url:
        url = "https://" + url
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise WebsiteError(f"only http(s) addresses can be read, not {parts.scheme or 'this'!r}",
                           "e.g. https://example.com")
    host = parts.hostname or ""
    if not host:
        raise WebsiteError(f"no host name in {url!r}", "e.g. https://example.com")
    if parts.username or parts.password:
        raise WebsiteError("an address with a user name or password can't be read")
    try:
        addrs = [str(ipaddress.ip_address(host))]
    except ValueError:
        if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
            raise WebsiteError(f"{host} is a private address; only public websites can be read") from None
        addrs = (resolver or RESOLVER or _resolve)(host)
    if not addrs:
        raise WebsiteError(f"can't find {host}")
    bad = [a for a in addrs if not is_public(a)]
    if bad:
        raise WebsiteError(f"{host} points to a private or local address ({bad[0]}); only public "
                           "websites can be read")
    path = parts.path or "/"
    return urlunsplit((parts.scheme, parts.netloc.lower(), path, parts.query, ""))


# ---------- robots.txt (RFC 9309) ----------

class Robots:
    """The rules of the group that applies to `reel-studio` (or `*`), plus the Sitemap: lines."""

    def __init__(self, rules: list[tuple[bool, str]] | None = None, sitemaps: list[str] | None = None,
                 allow_all: bool = False, disallow_all: bool = False):
        self.rules, self.sitemaps = rules or [], sitemaps or []
        self.allow_all, self.disallow_all = allow_all, disallow_all

    @classmethod
    def parse(cls, text: str) -> "Robots":
        groups: list[tuple[list[str], list[tuple[bool, str]]]] = []
        sitemaps: list[str] = []
        agents: list[str] = []
        rules: list[tuple[bool, str]] | None = None
        for raw in text.splitlines():
            line = raw.split("#", 1)[0].strip()
            if ":" not in line:
                continue
            key, value = (p.strip() for p in line.split(":", 1))
            key = key.lower()
            if key == "sitemap":
                if value:
                    sitemaps.append(value)
                continue
            if key == "user-agent":
                if rules is not None:            # a new group starts
                    agents, rules = [], None
                agents.append(value.lower())
                continue
            if key in ("allow", "disallow"):
                if rules is None:
                    if not agents:
                        continue
                    rules = []
                    groups.append((agents, rules))
                if value:
                    rules.append((key == "allow", value))
                elif key == "disallow":
                    pass                         # "Disallow:" (empty) allows everything
        mine = [r for a, r in groups if TOKEN in a]
        star = [r for a, r in groups if "*" in a]
        chosen = mine or star
        return cls([rule for r in chosen for rule in r], sitemaps)

    @staticmethod
    def _match(pattern: str, path: str) -> int:
        """Length of the pattern when it matches the path (RFC 9309: * any, $ end), else -1."""
        rx = "".join(".*" if c == "*" else ("$" if c == "$" and i == len(pattern) - 1 else re.escape(c))
                     for i, c in enumerate(pattern))
        return len(pattern) if re.match(rx, path) else -1

    def allowed(self, url: str) -> bool:
        if self.allow_all:
            return True
        if self.disallow_all:
            return False
        parts = urlsplit(url)
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        best, verdict = -1, True
        for allow, pattern in self.rules:
            n = self._match(pattern, path)
            if n > best or (n == best and n >= 0 and allow):
                best, verdict = n, allow
        return verdict


# ---------- HTML to text ----------

class _Page(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "template", "iframe", "form", "nav", "footer"}
    BLOCK = {"p", "li", "h1", "h2", "h3", "h4", "br", "div", "section", "article", "tr", "blockquote"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title, self.description = "", ""
        self.parts: list[str] = []
        self.links: list[tuple[str, str]] = []
        self._skip = 0
        self._in_title = False
        self._href: str | None = None
        self._link_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag in self.SKIP:
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag == "meta" and a.get("name", "").lower() in ("description", "og:description"):
            self.description = self.description or a.get("content", "")
        elif tag == "meta" and a.get("property", "").lower() == "og:description":
            self.description = self.description or a.get("content", "")
        elif tag == "a" and a.get("href"):
            self._href, self._link_text = a["href"], []
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        elif tag == "title":
            self._in_title = False
        elif tag == "a" and self._href is not None:
            self.links.append((self._href, " ".join(" ".join(self._link_text).split())))
            self._href = None

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
            return
        if self._skip:
            return
        self.parts.append(data)
        if self._href is not None:
            self._link_text.append(data)

    def text(self) -> str:
        lines = [" ".join(l.split()) for l in "".join(self.parts).splitlines()]
        return "\n".join(l for l in lines if l)


def html_text(html: str) -> dict[str, Any]:
    p = _Page()
    try:
        p.feed(html)
        p.close()
    except Exception:  # noqa: BLE001 - a broken page still gives what was read of it
        pass
    return {"title": " ".join(p.title.split()), "description": " ".join(p.description.split()),
            "text": p.text(), "links": p.links}


# ---------- fetching ----------

class Fetcher:
    """One request at a time, redirects followed by hand (each hop goes through the SSRF guard)."""

    def __init__(self, transport: httpx.BaseTransport | None = None, resolver: Resolver | None = None,
                 delay: float | None = None):
        self.resolver = resolver or RESOLVER
        self.delay = DELAY if delay is None else delay
        self.client = httpx.Client(transport=transport or TRANSPORT, timeout=TIMEOUT, follow_redirects=False,
                                   headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml,"
                                            "application/xml;q=0.9,text/plain;q=0.8"})
        self.requests = 0

    def close(self) -> None:
        self.client.close()

    def get(self, url: str, kinds: tuple[str, ...] = ("text/html", "application/xhtml+xml")) -> tuple[str, str, int]:
        """(final url, body text, status). Non-2xx statuses are returned, not raised; a body of
        another type than `kinds`, or one larger than the cap, raises WebsiteError."""
        for _ in range(MAX_REDIRECTS + 1):
            url = check_url(url, self.resolver)
            if self.requests and self.delay:
                time.sleep(self.delay)
            self.requests += 1
            try:
                with self.client.stream("GET", url) as r:
                    if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                        url = urljoin(url, r.headers["location"])
                        continue
                    if r.status_code >= 300:
                        return url, "", r.status_code
                    ctype = r.headers.get("content-type", "").split(";")[0].strip().lower()
                    if ctype and not any(ctype == k for k in kinds):
                        raise WebsiteError(f"{url} is {ctype}, not a web page")
                    size = int(r.headers.get("content-length") or 0)
                    if size > MAX_PAGE_BYTES:
                        raise WebsiteError(f"{url} is too large ({size // 1000} kB)")
                    body = bytearray()
                    for chunk in r.iter_bytes():
                        body += chunk
                        if len(body) > MAX_PAGE_BYTES:
                            raise WebsiteError(f"{url} is too large (over {MAX_PAGE_BYTES // 1000} kB)")
                    return url, bytes(body).decode(r.encoding or "utf-8", "replace"), r.status_code
            except httpx.HTTPError as e:
                raise WebsiteError(f"can't reach {urlsplit(url).netloc}: {type(e).__name__}",
                                   "check the address and the connection") from None
        raise WebsiteError(f"{url}: too many redirects")

    def robots(self, base: str) -> Robots:
        """robots.txt of the site (cached up to 24 h). 4xx: no rules. 5xx or unreachable: read nothing."""
        root = urlunsplit(urlsplit(base)[:2] + ("/", "", ""))
        hit = _robots_cache.get(root)
        if hit and time.time() - hit[0] < ROBOTS_TTL:
            return hit[1]
        try:
            _, body, status = self.get(urljoin(root, "/robots.txt"), kinds=("text/plain", "text/html"))
        except WebsiteError as e:
            if "not a web page" in str(e) or "too large" in str(e):
                rob = Robots(allow_all=True)
            else:
                raise
        else:
            if 200 <= status < 300:
                rob = Robots.parse(body[:500_000])
            elif 400 <= status < 500:
                rob = Robots(allow_all=True)
            else:
                rob = Robots(disallow_all=True)
        _robots_cache[root] = (time.time(), rob)
        return rob


def _same_site(url: str, base: str) -> bool:
    a, b = urlsplit(url).netloc.lower(), urlsplit(base).netloc.lower()
    strip = lambda h: h[4:] if h.startswith("www.") else h  # noqa: E731
    return strip(a) == strip(b)


def _clean_link(href: str, page: str) -> str | None:
    if href.startswith(("mailto:", "tel:", "javascript:", "#")):
        return None
    url = urljoin(page, href.strip())
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        return None
    return urlunsplit((parts.scheme, parts.netloc.lower(), parts.path or "/", parts.query, ""))


def _rank(url: str) -> tuple[int, int, str]:
    path = urlsplit(url).path.lower().strip("/")
    good = 0 if any(w in path for w in GOOD_PATHS) else 1
    skip = any(path.endswith(x) for x in (".pdf", ".jpg", ".png", ".zip", ".xml", ".mp4"))
    return (2 if skip else good, path.count("/"), path)


def sitemap_urls(fetch: Fetcher, robots: Robots, base: str, limit: int = 200) -> list[str]:
    """Page URLs from the sitemap (robots' Sitemap: lines, else /sitemap.xml); one level of index."""
    queue = list(robots.sitemaps) or [urljoin(base, "/sitemap.xml")]
    seen, out = set(), []
    kinds = ("application/xml", "text/xml", "application/rss+xml", "text/plain", "text/html")
    while queue and len(seen) < 4 and len(out) < limit:
        sm = queue.pop(0)
        if sm in seen or not _same_site(sm, base):
            continue
        seen.add(sm)
        try:
            _, body, status = fetch.get(sm, kinds=kinds)
        except WebsiteError:
            continue
        if status >= 300 or not body.strip():
            continue
        try:
            root = ElementTree.fromstring(body.encode("utf-8", "replace"))
        except ElementTree.ParseError:
            continue
        locs = [(el.text or "").strip() for el in root.iter() if el.tag.endswith("loc")]
        if root.tag.endswith("sitemapindex"):
            queue += locs[:3]
        else:
            out += [u for u in locs if u and _same_site(u, base)]
    return out[:limit]


def crawl(url: str, pages: int = DEFAULT_PAGES, transport: httpx.BaseTransport | None = None,
          resolver: Resolver | None = None, progress: Callable[[str], None] | None = None,
          delay: float | None = None) -> list[dict[str, Any]]:
    """Read up to `pages` pages of the site at `url`: [{url, title, description, text, links}]."""
    if not 1 <= int(pages) <= MAX_PAGES:
        raise WebsiteError(f"--pages must be between 1 and {MAX_PAGES}")
    start = check_url(url, resolver)
    fetch = Fetcher(transport, resolver, delay)
    say = progress or (lambda _t: None)
    try:
        robots = fetch.robots(start)
        candidates = [start]
        say(f"reading {urlsplit(start).netloc}")
        candidates += sorted({u for u in sitemap_urls(fetch, robots, start) if u != start}, key=_rank)
        read: list[dict[str, Any]] = []
        done: set[str] = set()
        blocked = 0
        while candidates and len(read) < int(pages):
            page = candidates.pop(0)
            if page in done or not _same_site(page, start) or _rank(page)[0] == 2:
                continue
            done.add(page)
            if not robots.allowed(page):
                blocked += 1
                continue
            try:
                final, body, status = fetch.get(page)
            except WebsiteError as e:
                if not read and page == start:
                    raise
                say(f"skipped {page}: {e}")
                continue
            if status >= 300 or not body:
                if not read and page == start:
                    raise WebsiteError(f"{start} answered {status}", "check the address")
                continue
            info = html_text(body)
            info["url"] = final
            info["text"] = info["text"][:MAX_TEXT_PER_PAGE]
            info["links"] = [(u, t) for u, t in ((_clean_link(h, final), t) for h, t in info["links"]) if u]
            read.append(info)
            say(f"read {urlsplit(final).path or '/'}")
            if len(read) == 1:                       # no sitemap pages: follow the home page's links
                own = [u for u, _ in info["links"] if _same_site(u, start) and u not in done]
                candidates += sorted(set(own) - set(candidates), key=_rank)
        if not read:
            if blocked:
                raise WebsiteError(f"{urlsplit(start).netloc}'s robots.txt does not let reel-studio read it",
                                   "add the brief by hand, or leave the website out")
            raise WebsiteError(f"nothing could be read from {start}")
        return read
    finally:
        fetch.close()


# ---------- the brief ----------

SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "object", "properties": {
            "topic": {"type": "string"}, "audience": {"type": "string"}, "tone": {"type": "string"},
            "avoid": {"type": "string"},
            "promote": {"type": "array", "items": {"type": "string"}},
            "links": {"type": "array", "items": {"type": "object", "properties": {
                "url": {"type": "string"}, "label": {"type": "string"}}, "required": ["url", "label"]}}},
            "required": ["topic", "audience", "tone", "avoid", "promote", "links"]},
        "suggested_ending": {"type": "object", "properties": {
            "kind": {"type": "string", "enum": ["follow", "link", "product"]},
            "line": {"type": "string"}, "url": {"type": "string"}}, "required": ["kind", "line", "url"]},
        "brief": {"type": "string"},
    },
    "required": ["summary", "suggested_ending", "brief"],
}
SYSTEM = (
    "You read the website of someone starting a faceless short-video channel, so the channel's writers "
    "know what it promotes. From the pages given (text only, already fetched), write: `summary.topic` "
    "(what the site is about, at most 12 words), `summary.audience` (who it is for, at most 12 words), "
    "`summary.tone` (how it sounds, at most 8 words), `summary.avoid` (what the videos must not say or "
    "promise, e.g. prices that change, medical or money claims; at most 20 words), `summary.promote` "
    "(one to four things worth pointing viewers to: a newsletter, a product, a course, a book; a few "
    "words each), `summary.links` (the one to four pages worth sending people to, full URLs taken from "
    "the pages only, never invented, each with a 2-5 word label). `suggested_ending`: how every video "
    "should end: `kind` link (send them to a page), product (point to something they can buy) or follow "
    "(nothing worth linking), `line` (what the narrator says last, one short spoken sentence, no web "
    "address in it), `url` (the page for link/product, from summary.links; empty for follow). `brief`: "
    "Markdown for the writers, at most 300 words, under the headings What it promotes, Links, Tone, "
    "Don't say. Use only what the pages say. Write in the language of the site, except `suggested_ending.line`: "
    "the narrator says it, so write it in the channel's language when one is given.")


def _pages_prompt(url: str, read: list[dict[str, Any]], language: str | None) -> str:
    out = [f"Website: {url}"]
    if language:
        out.append(f"The channel's language: {language}")
    for p in read:
        links = "; ".join(f"{t or '-'} <{u}>" for u, t in p["links"][:40])
        out += ["", f"## Page: {p['url']}", f"Title: {p['title']}",
                *( [f"Description: {p['description']}"] if p.get("description") else []),
                p["text"], f"Links on this page: {links}"]
    return "\n".join(out)


def _known_urls(read: list[dict[str, Any]]) -> set[str]:
    urls = {p["url"].rstrip("/") for p in read}
    for p in read:
        urls |= {u.rstrip("/") for u, _ in p["links"]}
    return urls


def summarize(settings: dict[str, Any], url: str, read: list[dict[str, Any]], language: str | None = None,
              llm: Any = None) -> dict[str, Any]:
    """One Claude call over the pages. Links the pages don't have are dropped."""
    from studio.ideas import ask_json
    data = ask_json(settings, system=SYSTEM, prompt=_pages_prompt(url, read, language), schema=SCHEMA,
                    key="write", llm=llm)
    known = _known_urls(read)
    s = data.get("summary") or {}
    links = [{"url": str(l.get("url") or "").strip(), "label": " ".join(str(l.get("label") or "").split())}
             for l in s.get("links") or [] if isinstance(l, dict)]
    links = [l for l in links if l["url"].rstrip("/") in known][:4]
    summary = {k: " ".join(str(s.get(k) or "").split()) for k in ("topic", "audience", "tone", "avoid")}
    summary["promote"] = [" ".join(str(x).split()) for x in s.get("promote") or [] if str(x).strip()][:4]
    summary["links"] = links
    e = data.get("suggested_ending") or {}
    kind = e.get("kind") if e.get("kind") in ("follow", "link", "product") else "follow"
    eurl = str(e.get("url") or "").strip()
    if kind != "follow" and eurl.rstrip("/") not in known:
        eurl = links[0]["url"] if links else ""
    if kind != "follow" and not eurl:
        kind = "follow"
    from studio.ending import DEFAULT_LINES
    ending = {"kind": kind, "line": " ".join(str(e.get("line") or "").split())[:140] or DEFAULT_LINES[kind],
              "url": eurl if kind != "follow" else ""}
    return {"summary": summary, "suggested_ending": ending, "brief": str(data.get("brief") or "").strip()}


def brief_markdown(url: str, result: dict[str, Any], read: list[dict[str, Any]]) -> str:
    s = result["summary"]
    out = [f"# Website brief: {url}", "",
           "Written by `./studio.sh channel website`; the writers read it when promote is on. Edit freely.", "",
           result.get("brief") or "", ""]
    if s.get("links"):
        out += ["## Links worth sending people to", *[f"- {l['label'] or l['url']}: {l['url']}" for l in s["links"]], ""]
    out += ["## Pages read", *[f"- {p['url']}" for p in read]]
    return "\n".join(out).strip() + "\n"


def read_site(settings: dict[str, Any], channel_dir: Path, url: str, pages: int = DEFAULT_PAGES,
              language: str | None = None, llm: Any = None, transport: httpx.BaseTransport | None = None,
              resolver: Resolver | None = None, progress: Callable[[str], None] | None = None,
              delay: float | None = None) -> dict[str, Any]:
    """Crawl, summarise and write channel_dir/website.md. Returns {pages_read, brief_file, summary,
    suggested_ending, url}. Does not touch channel.yaml."""
    start = check_url(url, resolver)
    read = crawl(start, pages, transport=transport, resolver=resolver, progress=progress, delay=delay)
    if progress:
        progress("Claude is reading the pages")
    result = summarize(settings, start, read, language, llm)
    path = Path(channel_dir) / BRIEF_FILE
    path.write_text(brief_markdown(start, result, read))
    return {"url": start, "pages_read": [p["url"] for p in read], "brief_file": path,
            "summary": result["summary"], "suggested_ending": result["suggested_ending"]}


def prompt_text(channel: dict[str, Any]) -> str:
    """{website} for the writers: the brief when the channel promotes its website, else ""."""
    w = channel.get("website")
    if not isinstance(w, dict) or w.get("promote") is False or not w.get("url"):
        return ""
    brief = ""
    f = Path(channel.get("dir") or ".") / str(w.get("brief") or BRIEF_FILE)
    if w.get("brief") and f.is_file():
        brief = f.read_text(errors="replace").strip()[:3000]
    head = (f"\n\nThe channel's website is {w['url']}. Mention what it offers only where it fits the "
            "story naturally, never as an advert in the middle, and never promise what it does not say.")
    return head + (f"\nWhat the website promotes (its brief):\n{brief}\n" if brief else "\n")
