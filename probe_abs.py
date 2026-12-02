"""One-off probe: find the ABS series we need (CPI, unemployment, wages).
Reads data only; nothing is saved or changed. Needs no installs.
Run:  python probe_abs.py        (takes 1-3 minutes)"""
import csv
import io
import re
import urllib.error
import urllib.request

BASE = "https://data.api.abs.gov.au/rest"
UA = {"User-Agent": "Mozilla/5.0 (asx-platform personal research probe)"}
STATES = ["new south wales", "victoria", "queensland", "western australia", "south australia",
          "tasmania", "northern territory", "australian capital territory"]
FLOWS = {
    "CPI": ["all groups", "trimmed mean", "weighted median"],
    "CPI_Q": ["all groups", "trimmed mean", "weighted median"],
    "LF": ["unemployment rate"],
    "WPI": ["total hourly rates of pay excluding bonuses"],
}
MAX_ROWS = 15
MAX_DISTINCT = 12


def get(url, timeout=180):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", errors="replace")


def list_flows(xml):
    found = []
    for m in re.finditer(r"<structure:Dataflow\b[^>]*>", xml):
        tag = m.group(0)
        i = re.search(r'\bid="([^"]+)"', tag)
        v = re.search(r'\bversion="([^"]+)"', tag)
        if i and (i.group(1) in FLOWS or i.group(1).startswith("CPI")):
            found.append(f"{i.group(1)} (version {v.group(1) if v else '?'})")
    return found


def analyse(flow, text, keywords):
    rows = list(csv.reader(io.StringIO(text)))
    if len(rows) < 2:
        print("   no data rows returned")
        return
    header, body = rows[0], rows[1:]
    print(f"   rows returned: {len(body)}   columns: {len(header)}")
    print("   COLUMNS:", " | ".join(header)[:600])
    print("   DISTINCT VALUES (columns with few values):")
    for ci, name in enumerate(header):
        vals = sorted({r[ci] for r in body if ci < len(r) and r[ci] != ""})
        if 1 < len(vals) <= MAX_DISTINCT and name.upper() not in ("OBS_VALUE",):
            print(f"      {name[:34]}: " + "; ".join(v[:44] for v in vals))
    print(f"   MATCHING ROWS (national only, up to {MAX_ROWS}):")
    shown = 0
    for r in body:
        low = " ".join(r).lower()
        if not any(k in low for k in keywords):
            continue
        if any(s in low for s in STATES):
            continue
        print("      " + " | ".join(c[:40] for c in r if c)[:330])
        shown += 1
        if shown >= MAX_ROWS:
            break
    if shown == 0:
        print("      (no matches - the labels may differ from what I expected)")


def main():
    print("Listing ABS dataflows...")
    try:
        print("   found:", "; ".join(list_flows(get(f"{BASE}/dataflow/all?detail=allstubs"))) or "none matched")
    except Exception as e:  # noqa: BLE001
        print("   could not list dataflows:", type(e).__name__, str(e)[:80])
    for flow, keywords in FLOWS.items():
        print(f"\n=== {flow} ===")
        text = None
        for label, suffix in [("latest value only", "lastNObservations=1"), ("from 2026", "startPeriod=2026")]:
            url = f"{BASE}/data/ABS,{flow}/all?{suffix}&format=csvfilewithlabels"
            try:
                text = get(url)
                print(f"   downloaded ({label})")
                break
            except urllib.error.HTTPError as e:
                print(f"   {label}: HTTP error {e.code}")
            except Exception as e:  # noqa: BLE001
                print(f"   {label}: {type(e).__name__}: {str(e)[:80]}")
        if text:
            analyse(flow, text, keywords)
    print("\nPROBE DONE. Copy everything above and paste it to me.")


if __name__ == "__main__":
    main()
