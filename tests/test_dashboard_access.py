"""The dashboard on a public address behind Cloudflare Access (studio/dashboard/access.py): the RS256 token
check, and the server letting the public Host in only with a valid token. Keys are made here (stdlib)."""
import base64
import hashlib
import http.client
import json
import random
import threading
from http.server import ThreadingHTTPServer

import pytest

from studio.dashboard import access

TEAM = "acme.cloudflareaccess.com"
AUD = "a" * 64
NOW = 1_800_000_000


def _prime(bits, rng):
    while True:
        n = rng.getrandbits(bits) | (1 << (bits - 1)) | 1
        if all(pow(a, n - 1, n) == 1 for a in (2, 3, 5, 7, 11, 13, 17, 19, 23)) and all(n % p for p in (3, 5, 7, 11, 13)):
            return n


@pytest.fixture(scope="module")
def key():
    rng = random.Random(7)
    e = 65537
    while True:
        p, q = _prime(512, rng), _prime(512, rng)
        phi = (p - 1) * (q - 1)
        if p != q and phi % e:
            return p * q, e, pow(e, -1, phi)


def b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def sign(key, claims, kid="k1", alg="RS256"):
    n, _, d = key
    h = b64(json.dumps({"alg": alg, "kid": kid}).encode())
    p = b64(json.dumps(claims).encode())
    k = (n.bit_length() + 7) // 8
    t = access._SHA256_PREFIX + hashlib.sha256(f"{h}.{p}".encode()).digest()
    em = b"\x00\x01" + b"\xff" * (k - len(t) - 3) + b"\x00" + t
    sig = pow(int.from_bytes(em, "big"), d, n).to_bytes(k, "big")
    return f"{h}.{p}.{b64(sig)}"


def certs(key, kid="k1"):
    n, e, _ = key
    nb = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return json.dumps({"keys": [{"kid": kid, "kty": "RSA", "alg": "RS256", "n": b64(nb),
                                 "e": b64(e.to_bytes(3, "big"))}]}).encode()


def good(**over):
    c = {"aud": [AUD], "iss": f"https://{TEAM}", "exp": NOW + 600, "nbf": NOW - 5, "email": "a@b.test"}
    c.update(over)
    return c


@pytest.fixture
def verifier(key):
    calls = []

    def fetch(url):
        calls.append(url)
        return certs(key)
    v = access.Verifier("acme", AUD, fetch=fetch, now=lambda: NOW)
    v.calls = calls
    return v


def test_team_domain():
    assert access.team_domain("acme") == TEAM
    assert access.team_domain("https://Acme.cloudflareaccess.com/") == TEAM
    assert access.team_domain(TEAM) == TEAM


def test_valid_token(key, verifier):
    assert verifier.claims(sign(key, good()))["email"] == "a@b.test"
    assert verifier.calls == [f"https://{TEAM}/cdn-cgi/access/certs"]
    verifier.claims(sign(key, good()))
    assert len(verifier.calls) == 1   # cached


@pytest.mark.parametrize("claims", [good(aud=["b" * 64]), good(iss="https://evil.cloudflareaccess.com"),
                                    good(exp=NOW - 120), good(nbf=NOW + 120), good(exp=None)])
def test_wrong_claims_refused(key, verifier, claims):
    assert verifier.claims(sign(key, claims)) is None


def test_bad_signature_alg_and_garbage_refused(key, verifier):
    tok = sign(key, good())
    h, p, s = tok.split(".")
    other = b64(json.dumps(good(email="x@y.test")).encode())
    assert verifier.claims(f"{h}.{other}.{s}") is None          # claims changed after signing
    assert verifier.claims(sign(key, good(), alg="none")) is None
    assert verifier.claims("") is None and verifier.claims("a.b") is None and verifier.claims("x.y.z") is None


def test_unknown_kid_refetches_once_then_refuses(key, verifier):
    assert verifier.claims(sign(key, good(), kid="other")) is None
    assert len(verifier.calls) == 2


def test_certs_down_means_no_entry(key):
    def fetch(url):
        raise OSError("down")
    assert access.Verifier(TEAM, AUD, fetch=fetch, now=lambda: NOW).claims(sign(key, good())) is None


def test_public_host_needs_access_settings():
    assert access.public_host({"DASHBOARD_PUBLIC_URL": "https://app.example.com"}) == ""
    env = {"DASHBOARD_PUBLIC_URL": "https://App.example.com", "CF_ACCESS_TEAM": TEAM, "CF_ACCESS_AUD": AUD}
    assert access.public_host(env) == "app.example.com"
    assert access.public_host({**env, "DASHBOARD_PUBLIC_URL": "http://app.example.com"}) == ""


# ---------- the server ----------

@pytest.fixture
def server(tmp_path, monkeypatch, key):
    from studio.dashboard import server as S
    monkeypatch.setenv("DASHBOARD_PUBLIC_URL", "https://app.example.com")
    monkeypatch.setenv("CF_ACCESS_TEAM", TEAM)
    monkeypatch.setenv("CF_ACCESS_AUD", AUD)
    v = access.Verifier(TEAM, AUD, fetch=lambda url: certs(key), now=lambda: NOW)
    monkeypatch.setattr(access, "verifier", lambda env=None: v)
    settings = {"database_url": "postgresql://nobody@127.0.0.1:1/none", "channels_dir": str(tmp_path / "channels"),
                "storage": {"provider": "local", "path": str(tmp_path / "data")},
                "publish": {"provider": "none"}, "tts": {"provider": "fake"}, "limits": {}}
    (tmp_path / "channels").mkdir()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), S.make_handler(S.App(settings)))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1]
    httpd.shutdown()
    httpd.server_close()


def get(port, path, headers):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        c.request("GET", path, headers=headers)
        r = c.getresponse()
        return r.status, dict(r.getheaders()), r.read()
    finally:
        c.close()


def test_public_host_only_with_a_valid_token(server, key):
    port = server
    assert get(port, "/", {"Host": "app.example.com"})[0] == 403
    assert get(port, "/", {"Host": "app.example.com", "Cf-Access-Jwt-Assertion": "x.y.z"})[0] == 403
    assert get(port, "/", {"Host": "other.example.com", "Cf-Access-Jwt-Assertion": sign(key, good())})[0] == 403
    assert get(port, "/", {"Host": "app.example.com", "Cf-Access-Jwt-Assertion": sign(key, good())})[0] == 200
    code, hdrs, _ = get(port, "/api/hello", {"Host": "app.example.com", "Cf-Access-Jwt-Assertion": sign(key, good())})
    assert code == 200 and "Secure" in hdrs["Set-Cookie"]
    code, hdrs, _ = get(port, "/api/hello", {"Host": "localhost:4020"})
    assert code == 200 and "Secure" not in hdrs["Set-Cookie"]


def test_public_host_without_access_settings_is_refused(server, key, monkeypatch):
    monkeypatch.delenv("CF_ACCESS_AUD")
    assert get(server, "/", {"Host": "app.example.com", "Cf-Access-Jwt-Assertion": sign(key, good())})[0] == 403
