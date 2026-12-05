"""channel website: polite fetching (robots.txt, sitemap, HTML only, size cap), the SSRF guard, the brief."""
import json
from pathlib import Path

import httpx
import pytest
import yaml

from studio import cli, website
from studio.providers.llm_fake import FakeLLM
from tests.test_cli import write_settings

PUBLIC = {"example.com": ["93.184.215.14"], "www.example.com": ["93.184.215.14"],
          "evil.example": ["10.0.0.5"], "rebind.example": ["93.184.215.14", "127.0.0.1"]}


def resolver(host):
    return PUBLIC.get(host, ["93.184.215.15"])


HOME = """<html><head><title>Strange History</title><meta name="description" content="True odd stories">
<script>var x = "not text";</script></head><body><nav>Menu</nav>
<h1>Strange History</h1><p>Weekly true stories from the past.</p>
<a href="/newsletter">Get the newsletter</a> <a href="/private/x">Secret</a>
<a href="https://other.example/">Elsewhere</a> <a href="mailto:a@b.c">Mail</a></body></html>"""


def site(routes, log=None):
    def handler(request: httpx.Request) -> httpx.Response:
        if log is not None:
            log.append(str(request.url))
        assert request.headers["user-agent"].startswith("reel-studio")
        r = routes.get(request.url.path)
        if r is None:
            return httpx.Response(404, text="nope")
        if callable(r):
            return r(request)
        status, ctype, body = r
        return httpx.Response(status, headers={"content-type": ctype}, text=body)
    return httpx.MockTransport(handler)


ROUTES = {
    "/robots.txt": (200, "text/plain", "User-agent: *\nDisallow: /private/\nSitemap: https://example.com/sm.xml\n"),
    "/sm.xml": (200, "application/xml",
                '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                "<url><loc>https://example.com/</loc></url><url><loc>https://example.com/newsletter</loc></url>"
                "<url><loc>https://example.com/private/x</loc></url><url><loc>https://example.com/file.pdf</loc></url>"
                "<url><loc>https://other.example/a</loc></url></urlset>"),
    "/": (200, "text/html; charset=utf-8", HOME),
    "/newsletter": (200, "text/html", "<html><title>Newsletter</title><body><p>Sign up, it is free.</p></body></html>"),
    "/private/x": (200, "text/html", "<p>should never be read</p>"),
}


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    website._robots_cache.clear()
    monkeypatch.setattr(website, "DELAY", 0)
    monkeypatch.setattr(website, "RESOLVER", resolver)


# ---------- SSRF guard ----------

@pytest.mark.parametrize("url", ["ftp://example.com/", "file:///etc/passwd", "http://localhost/", "http://127.0.0.1/",
                                 "http://10.1.2.3/", "http://192.168.1.1/", "http://172.16.0.1/", "http://169.254.169.254/",
                                 "http://[::1]/", "http://evil.example/", "http://rebind.example/", "http://user:pw@example.com/"])
def test_check_url_refuses_private_and_odd_addresses(url):
    with pytest.raises(website.WebsiteError):
        website.check_url(url, resolver)


def test_check_url_accepts_public_and_adds_https():
    assert website.check_url("example.com", resolver) == "https://example.com/"
    assert website.check_url("http://Example.com/a?b=1", resolver) == "http://example.com/a?b=1"


def test_redirect_to_a_private_address_is_refused():
    routes = dict(ROUTES)
    routes["/"] = lambda r: httpx.Response(302, headers={"location": "http://169.254.169.254/latest"})
    with pytest.raises(website.WebsiteError, match="private"):
        website.crawl("https://example.com/", 3, transport=site(routes))


# ---------- robots.txt ----------

def test_robots_groups_and_longest_match():
    r = website.Robots.parse("User-agent: *\nDisallow: /\n\nUser-agent: reel-studio\nAllow: /blog\n"
                             "Disallow: /blog/drafts\nDisallow: /*.pdf$\n")
    assert r.allowed("https://x/blog/post") and not r.allowed("https://x/blog/drafts/1")
    assert not r.allowed("https://x/a.pdf") and r.allowed("https://x/a.pdf?x=1") is True
    assert r.allowed("https://x/other")          # our group has no rule for it: allowed
    star = website.Robots.parse("User-agent: googlebot\nDisallow: /\nUser-agent: *\nDisallow: /tmp\nAllow: /tmp/ok\n")
    assert not star.allowed("https://x/tmp/a") and star.allowed("https://x/tmp/ok") and star.allowed("https://x/")
    assert website.Robots.parse("User-agent: *\nDisallow:\n").allowed("https://x/anything")


def test_robots_server_error_reads_nothing():
    routes = dict(ROUTES, **{"/robots.txt": (503, "text/plain", "down")})
    with pytest.raises(website.WebsiteError, match="robots.txt"):
        website.crawl("https://example.com/", 3, transport=site(routes))


def test_robots_missing_allows_and_links_are_followed():
    routes = {k: v for k, v in ROUTES.items() if k not in ("/robots.txt", "/sm.xml")}
    log = []
    read = website.crawl("https://example.com/", 6, transport=site(routes, log))
    paths = [p["url"] for p in read]
    assert paths[0] == "https://example.com/" and "https://example.com/newsletter" in paths
    assert "https://example.com/private/x" in paths       # no robots.txt: nothing is forbidden
    assert not any("other.example" in u for u in log)     # other sites are never fetched


# ---------- crawl ----------

def test_crawl_obeys_robots_sitemap_and_page_limit():
    log = []
    read = website.crawl("https://example.com/", 6, transport=site(ROUTES, log))
    urls = [p["url"] for p in read]
    assert urls == ["https://example.com/", "https://example.com/newsletter"]
    assert not any("/private/" in u or u.endswith(".pdf") or "other.example" in u for u in log)
    assert log[0].endswith("/robots.txt") and log[1].endswith("/sm.xml")   # robots and sitemap first
    home = read[0]
    assert home["title"] == "Strange History" and home["description"] == "True odd stories"
    assert "not text" not in home["text"] and "Menu" not in home["text"] and "Weekly true stories" in home["text"]
    assert ("https://example.com/newsletter", "Get the newsletter") in home["links"]
    assert len(website.crawl("https://example.com/", 1, transport=site(ROUTES))) == 1


def test_crawl_skips_non_html_and_too_large_pages(monkeypatch):
    monkeypatch.setattr(website, "MAX_PAGE_BYTES", 200)
    routes = dict(ROUTES)
    routes["/newsletter"] = (200, "application/pdf", "%PDF")
    read = website.crawl("https://example.com/", 6, transport=site(dict(routes, **{"/": (200, "text/html", "<p>hi</p>")})))
    assert [p["url"] for p in read] == ["https://example.com/"]
    with pytest.raises(website.WebsiteError, match="too large"):
        website.crawl("https://example.com/", 2, transport=site(routes))      # the home page is over the cap
    with pytest.raises(website.WebsiteError, match="pages"):
        website.crawl("https://example.com/", 0, transport=site(ROUTES))


# ---------- the brief ----------

def test_read_site_writes_brief_and_suggests_an_ending(tmp_path):
    res = website.read_site({"llm": {}}, tmp_path, "https://example.com", pages=6, llm=FakeLLM(),
                            transport=site(ROUTES))
    assert res["pages_read"] == ["https://example.com/", "https://example.com/newsletter"]
    assert res["suggested_ending"] == {"kind": "link", "line": "The whole story is in my newsletter.",
                                       "url": "https://example.com/newsletter"}
    assert res["summary"]["links"] == [{"url": "https://example.com/newsletter", "label": "Newsletter"}]
    text = (tmp_path / "website.md").read_text()
    assert "What it promotes" in text and "https://example.com/newsletter" in text


def test_invented_links_are_dropped(tmp_path):
    class Liar(FakeLLM):
        def complete_json(self, **kw):
            r = super().complete_json(**kw)
            r.data["summary"]["links"] = [{"url": "https://example.com/made-up", "label": "x"}]
            r.data["suggested_ending"] = {"kind": "product", "line": "Buy it.", "url": "https://shop.invalid/"}
            return r
    res = website.read_site({"llm": {}}, tmp_path, "https://example.com", llm=Liar(), transport=site(ROUTES))
    assert res["summary"]["links"] == [] and res["suggested_ending"]["kind"] == "follow"
    assert res["suggested_ending"]["url"] == ""


def test_channel_website_command_and_prompt_block(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("STUDIO_CONFIG", str(write_settings(tmp_path)))
    monkeypatch.setattr(website, "TRANSPORT", site(ROUTES))
    assert cli.main(["channel", "create", "hist", "--niche", "odd history", "--audience", "adults",
                     "--website", "https://example.com", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["next"][0] == "./studio.sh channel website hist https://example.com/"
    rc = cli.main(["channel", "website", "hist", "https://example.com", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert rc == 0 and data["brief_file"].endswith("channels/hist/website.md")
    assert data["summary"]["topic"] and data["suggested_ending"]["kind"] == "link" and data["promote"] is True
    raw = yaml.safe_load((tmp_path / "channels/hist/channel.yaml").read_text())
    assert raw["website"] == {"url": "https://example.com/", "brief": "website.md", "promote": True}
    from studio import config
    ch = config.load_channel(tmp_path / "channels/hist/channel.yaml")
    block = website.prompt_text(ch)
    assert "https://example.com/" in block and "What it promotes" in block
    cli.main(["channel", "website", "hist", "https://example.com", "--no-promote", "--json"])
    capsys.readouterr()
    assert website.prompt_text(config.load_channel(tmp_path / "channels/hist/channel.yaml")) == ""
    rc = cli.main(["channel", "website", "hist", "http://10.0.0.1/", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert rc == 1 and "private" in data["error"]
