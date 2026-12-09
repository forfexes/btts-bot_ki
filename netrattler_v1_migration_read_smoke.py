"""One-shot V1 post-migration check. GET-only, no data output."""
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

class RefuseRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def checked_base(url, expected):
    p = urllib.parse.urlsplit(url)
    m = re.fullmatch(r"([a-z0-9]{20})\.supabase\.co", p.hostname or "")
    if (p.scheme != "https" or not m or p.username or p.password or
        p.port not in (None, 443) or p.path not in ("", "/") or p.query or p.fragment
        or hashlib.sha256(m[1].encode()).hexdigest() != expected):
        raise ValueError("V1 destination not verified")
    return "https://" + p.hostname

def response_count(header):
    h = re.fullmatch(r"0-0/([1-9][0-9]*)", header or "")
    if not h:
        raise ValueError("no visible V1 rows")
    return int(h[1])

def verify(base, key, restrict_market=False):
    vals = [("select", "market"), ("captured_date", "gte.2026-12-02"),
            ("captured_date", "lte.2026-12-06")]
    if restrict_market:
        vals.append(("market", "in.(btts,btts_ht,totals_2_5)"))
    req = urllib.request.Request(
        base + "/rest/v1/odds_history?" + urllib.parse.urlencode(vals),
        headers={"apikey": key, "Authorization": "Bearer " + key, "Prefer": "count=exact",
                 "Range": "0-0", "Range-Unit": "items", "Accept": "application/json"},
        method="GET")
    opener = urllib.request.build_opener(RefuseRedirect())
    with opener.open(req, timeout=15) as res:
        if res.status not in (200, 206):
            raise ValueError("invalid V1 response")
        n = response_count(res.headers.get("Content-Range"))
        data = json.loads(res.read(4096))
        if not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], dict) or set(data[0]) != {"market"}:
            raise ValueError("invalid V1 projection")
        return n

def tests():
    fake = "abcdefghijklmnopqrstuvwxyz"[:20]
    good = "https://" + fake + ".supabase.co"
    expected = hashlib.sha256(fake.encode()).hexdigest()
    assert checked_base(good + "/", expected) == good
    for bad in (good + "/rest", good + "?x=1", "http://" + fake + ".supabase.co",
                "https://evil.test/" + fake, "https://a@" + fake + ".supabase.co"):
        try:
            checked_base(bad, expected)
        except ValueError:
            pass
        else:
            raise AssertionError("wrong target accepted")
    assert response_count("0-0/901") == 901
    for bad in ("0-0/*", "*/0", None, "0-1/2"):
        try:
            response_count(bad)
        except ValueError:
            pass
        else:
            raise AssertionError("unsafe count accepted")
    print("Target and response checks passed")

if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        tests()
        sys.exit(0)
    try:
        base = checked_base(os.environ.get("SUPABASE_URL", ""), "6d3618d06186f6d64471ef9066fdafe1871b2711ae730c9e504af33d97387038")
        primary = os.environ.get("SUPABASE_KEY")
        service = os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or primary
        if not primary or not service:
            raise ValueError("runtime key not available")
        n = verify(base, primary)
        total, core = verify(base, service), verify(base, service, True)
        if n != total or not 0 < core <= total:
            raise ValueError("V1 runtime visibility differs")
        print("V1 copied dates readable through both configured runtime roles; core markets present. No writes or Telegram.")
    except urllib.error.HTTPError as e:
        print(f"V1 read-only smoke failed: HTTP {e.code}", file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f"V1 read-only smoke failed: {type(e).__name__}", file=sys.stderr)
        sys.exit(1)
