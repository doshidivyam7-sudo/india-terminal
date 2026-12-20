"""Backfill of NSE corporate announcements, day by day, from yesterday back to 1 January 2020.

Uses the same public data endpoint NSE's own announcements page calls, with plain
requests at a gentle pace (one day every two seconds). Progress is saved after every
day, so it resumes where it stopped. If NSE refuses the requests it pauses and, after
repeated refusals, stops — it does not try to get around a block.
"""
import asyncio
import time
from datetime import date, datetime, timedelta

import httpx

from . import filings, nse

START = date(2020, 1, 1)
API = "https://www.nseindia.com/api/corporate-announcements"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*", "Accept-Language": "en-IN,en;q=0.9",
    "Referer": "https://www.nseindia.com/companies-listing/corporate-filings-announcements",
}
PACE_SECONDS = 2.0
status = {"state": "starting", "cursor": None, "from": None, "rows_added": 0, "days_done": 0, "days_total": 0, "detail": ""}


def _load() -> dict:
    st = nse.cache_get("backfill:state", 3650 * 86400) or {}
    if "cursor" not in st:
        first = date.today() - timedelta(days=1)
        st = {"cursor": first.isoformat(), "from": first.isoformat(), "rows": 0, "done": False}
    return st


async def fetch_day(client: httpx.AsyncClient, day: date) -> list:
    d = day.strftime("%d-%m-%Y")
    r = await client.get(API, params={"index": "equities", "from_date": d, "to_date": d})
    if r.status_code in (401, 403, 429):
        raise PermissionError(f"NSE answered {r.status_code}")
    r.raise_for_status()
    data = r.json()
    return data if isinstance(data, list) else []


async def run_forever() -> None:
    st = _load()
    first = date.fromisoformat(st["from"])
    status.update(days_total=(first - START).days + 1, rows_added=st["rows"], **{"from": st["from"]})
    refusals = 0
    async with httpx.AsyncClient(headers=HEADERS, timeout=45, follow_redirects=True) as client:
        while not st.get("done"):
            day = date.fromisoformat(st["cursor"])
            if day < START:
                st["done"] = True
                break
            try:
                rows = await fetch_day(client, day)
                added = await asyncio.to_thread(filings.store_api_rows, rows, False)
                refusals = 0
            except PermissionError as exc:
                refusals += 1
                if refusals >= 4:
                    status.update(state="stopped", detail=f"{exc} repeatedly; NSE is refusing automated requests. Restart the terminal later to try again.")
                    return
                status.update(state="paused", detail=f"{exc}; waiting 20 minutes before trying again.")
                await asyncio.sleep(1200)
                continue
            except Exception as exc:
                status.update(state="retrying", detail=f"{type(exc).__name__}: {exc}"[:160])
                await asyncio.sleep(30)
                continue
            st["rows"] += added
            st["cursor"] = (day - timedelta(days=1)).isoformat()
            nse.cache_put("backfill:state", st)
            status.update(state="running", detail="", cursor=day.isoformat(), rows_added=st["rows"], days_done=(first - day).days + 1)
            await asyncio.sleep(PACE_SECONDS)
    nse.cache_put("backfill:state", st)
    status.update(state="complete", cursor=START.isoformat(), days_done=status["days_total"], detail="")


def progress() -> dict:
    out = dict(status)
    out["percent"] = round(100 * out["days_done"] / out["days_total"], 1) if out["days_total"] else 0
    remaining = max(0, out["days_total"] - out["days_done"])
    out["minutes_left"] = round(remaining * (PACE_SECONDS + 0.6) / 60) if out["state"] == "running" else None
    out["as_of"] = datetime.now().strftime("%H:%M:%S")
    return out
