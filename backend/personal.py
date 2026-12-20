"""Things that are yours: portfolio holdings and price alerts."""
import asyncio
import time

from fastapi import APIRouter, Body, HTTPException

from . import nse, yahoo

router = APIRouter()
alert_listeners: list = []      # callables(symbol, op, level, price)
nse.db.executescript(
    """
    CREATE TABLE IF NOT EXISTS holdings (symbol TEXT PRIMARY KEY, qty REAL, cost REAL);
    CREATE TABLE IF NOT EXISTS alerts (
        id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT, op TEXT, level REAL,
        created REAL, hit_ts REAL, hit_px REAL);
    """
)
nse.db.commit()


# ---- portfolio ------------------------------------------------------------
@router.get("/api/portfolio")
def get_portfolio():
    return [{"symbol": s, "qty": q, "cost": c}
            for s, q, c in nse.db.execute("SELECT symbol, qty, cost FROM holdings ORDER BY symbol")]


@router.put("/api/portfolio/{symbol}")
def put_holding(symbol: str, qty: float = Body(..., embed=True), cost: float = Body(..., embed=True)):
    if qty <= 0 or cost < 0:
        raise HTTPException(status_code=400, detail="Quantity must be positive and cost cannot be negative")
    nse.db.execute("REPLACE INTO holdings VALUES (?, ?, ?)", (symbol.upper(), qty, cost))
    nse.db.commit()
    return get_portfolio()


@router.delete("/api/portfolio/{symbol}")
def delete_holding(symbol: str):
    nse.db.execute("DELETE FROM holdings WHERE symbol = ?", (symbol.upper(),))
    nse.db.commit()
    return get_portfolio()


# ---- price alerts ---------------------------------------------------------
KEYS = ("id", "symbol", "op", "level", "created", "hit_ts", "hit_px")


@router.get("/api/alerts")
def get_alerts():
    return [dict(zip(KEYS, r)) for r in nse.db.execute(
        f"SELECT {', '.join(KEYS)} FROM alerts ORDER BY hit_ts IS NOT NULL, created DESC")]


@router.post("/api/alerts")
def add_alert(symbol: str = Body(..., embed=True), op: str = Body(..., embed=True), level: float = Body(..., embed=True)):
    if op not in (">", "<") or level <= 0:
        raise HTTPException(status_code=400, detail="Use: ALRT SYMBOL > PRICE  or  ALRT SYMBOL < PRICE")
    nse.db.execute("INSERT INTO alerts (symbol, op, level, created) VALUES (?, ?, ?, ?)",
                   (symbol.upper(), op, level, time.time()))
    nse.db.commit()
    return get_alerts()


@router.delete("/api/alerts/{alert_id}")
def delete_alert(alert_id: int):
    nse.db.execute("DELETE FROM alerts WHERE id = ?", (alert_id,))
    nse.db.commit()
    return get_alerts()


async def alert_loop() -> None:
    """Once a minute, check untriggered alerts against (delayed) Yahoo prices."""
    while True:
        await asyncio.sleep(60)
        try:
            pending = nse.db.execute("SELECT id, symbol, op, level FROM alerts WHERE hit_ts IS NULL").fetchall()
            if not pending:
                continue
            snap = await yahoo.snapshot(sorted({p[1] for p in pending}), ttl=50)
            for aid, sym, op, level in pending:
                px = (snap.get(sym) or {}).get("last")
                if px is not None and ((op == ">" and px >= level) or (op == "<" and px <= level)):
                    nse.db.execute("UPDATE alerts SET hit_ts = ?, hit_px = ? WHERE id = ?", (time.time(), px, aid))
                    for fn in alert_listeners:
                        try:
                            fn(sym, op, level, px)
                        except Exception:
                            pass
            nse.db.commit()
        except Exception:
            continue
