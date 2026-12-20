"""One-off check: can GitHub's servers reach the data sources the terminal needs?
Writes a plain-text report to cloud/nse_test_result.txt. Uses no keys."""
import time, datetime, httpx

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
H = {"User-Agent": UA, "Accept": "application/json, text/plain, */*", "Accept-Language": "en-IN,en;q=0.9",
     "Referer": "https://www.nseindia.com/"}
TESTS = [
    ("NSE announcements (order wins, MoUs)", "https://www.nseindia.com/api/corporate-announcements?index=equities"),
    ("NSE financial results list", "https://www.nseindia.com/api/corporates-financial-results?index=equities&period=Quarterly"),
    ("NSE insider trades (RELIANCE)", "https://www.nseindia.com/api/corporates-pit?index=equities&symbol=RELIANCE"),
    ("NSE shareholding (RELIANCE)", "https://www.nseindia.com/api/corporate-share-holdings-master?index=equities&symbol=RELIANCE"),
    ("NSE circulars RSS", "https://nsearchives.nseindia.com/content/RSS/Circulars.xml"),
    ("BSE announcements XML", "https://www.bseindia.com/data/xml/announcements.xml"),
    ("Yahoo price RELIANCE.NS", "https://query1.finance.yahoo.com/v8/finance/chart/RELIANCE.NS?range=1d&interval=5m"),
    ("Groq API (no key: 401 = reachable)", "https://api.groq.com/openai/v1/models"),
    ("Telegram API (no token: 404 = reachable)", "https://api.telegram.org/bot/getMe"),
    ("Economic Times RSS", "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms"),
]
lines = [f"Run at {datetime.datetime.utcnow():%Y-%m-%d %H:%M} UTC from a GitHub Actions server", ""]
with httpx.Client(headers=H, timeout=30, follow_redirects=True) as c:
    for name, url in TESTS:
        try:
            r = c.get(url, headers={"Referer": "https://www.bseindia.com/"} if "bseindia" in url else {})
            ok = r.status_code == 200 or ("401 =" in name and r.status_code == 401) or ("404 =" in name and r.status_code == 404)
            lines.append(f"{'PASS' if ok else 'FAIL'}  {r.status_code}  {len(r.content):>9} B  {name}")
        except Exception as e:
            lines.append(f"FAIL  ---  {type(e).__name__}: {str(e)[:80]}  {name}")
        time.sleep(1)
    try:
        a = c.get(TESTS[0][1]).json()
        pdf = next((x["attchmntFile"] for x in a if str(x.get("attchmntFile", "")).endswith(".pdf")), None)
        if pdf:
            r = c.get(pdf); lines.append(f"{'PASS' if r.status_code == 200 else 'FAIL'}  {r.status_code}  {len(r.content):>9} B  NSE filing PDF download")
    except Exception as e:
        lines.append(f"FAIL  ---  {type(e).__name__}  NSE filing PDF download")
    codes = []
    for i in range(10):
        codes.append(c.get(TESTS[0][1]).status_code); time.sleep(3)
    lines.append(f"{'PASS' if set(codes) == {200} else 'FAIL'}  repeat NSE calls x10: {codes}")
open("cloud/nse_test_result.txt", "w").write("\n".join(lines) + "\n")
print("\n".join(lines))
