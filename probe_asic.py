"""One-off probe: what does ASIC publish for short positions, and in what format? Prints facts only."""
import re
import urllib.error
import urllib.request

HDR = {"User-Agent": "Mozilla/5.0 (personal research; asx-platform probe)"}


def get(url, limit=400000):
    req = urllib.request.Request(url, headers=HDR)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.headers.get("Content-Type", ""), r.read(limit)
    except urllib.error.HTTPError as e:
        return e.code, "", b""
    except Exception as e:  # noqa: BLE001
        return 0, str(e)[:60], b""


page = "https://asic.gov.au/regulatory-resources/markets/short-selling/short-position-reports-table/"
code, ctype, body = get(page)
print("table page:", code, ctype, len(body), "bytes")
links = sorted(set(re.findall(r'href="([^"]*short-selling[^"]*)"', body.decode("utf-8", "ignore"))))
print("links with 'short-selling':", len(links))
for l in links[:12]:
    print("  ", l)
csv_links = [l for l in links if l.lower().endswith(".csv")]
print("csv links:", len(csv_links))
for l in csv_links[:5]:
    print("  ", l)

# probe the file name pattern seen on ASIC's download site, as CSV, for a recent weekday
for day in ["20251217", "20260105", "20260311"]:
    for ext in ("csv", "txt"):
        url = f"https://download.asic.gov.au/short-selling/RR{day}-001-SSDailyAggShortPos.{ext}"
        code, ctype, body = get(url, 3000)
        print(url.rsplit("/", 1)[1], code, ctype)
        if code == 200:
            print("   first lines:")
            for line in body.decode("utf-8", "ignore").splitlines()[:4]:
                print("   ", line[:150])
