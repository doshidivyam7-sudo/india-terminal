"""Live prices from your Groww Trade API account (needs Groww's paid Trading API subscription).

You set it up once in the terminal (function GROWW) with either
  - an API key and its TOTP secret (from the Groww Cloud API keys page): never expires, the terminal makes a
    fresh access token each morning by itself, or
  - an access token copied from Groww: works until 6:00 the next morning, then has to be pasted again.
Keys are stored encrypted (Windows DPAPI). The terminal only reads prices: it never places or changes orders.
"""
import asyncio
import json
import time

from . import nse, secret

SETTINGS = nse.DATA_DIR / "groww.json"
status = {"state": "not set up", "detail": "", "last": None, "symbols": 0, "error": None, "token_made": None}
_ltp: dict[str, tuple[float, float]] = {}       # symbol -> (price, when)
_client = {"api": None, "made": 0.0}


def settings() -> dict:
    try:
        cfg = json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    for k in ("api_key", "totp_secret", "access_token"):
        try:
            cfg[k] = secret.reveal(cfg.get(k) or "")
        except OSError:
            cfg[k] = ""
    return cfg


def save(cfg: dict) -> None:
    SETTINGS.write_text(json.dumps({k: secret.protect(v) if k in ("api_key", "totp_secret", "access_token") and v else v
                                    for k, v in cfg.items()}, indent=2), encoding="utf-8")


def public() -> dict:
    cfg = settings()
    return {**status, "method": "API key + TOTP" if cfg.get("api_key") else "access token" if cfg.get("access_token") else None,
            "configured": bool(cfg.get("api_key") or cfg.get("access_token")), "prices_held": len(_ltp)}


def _expired(made: float) -> bool:
    """Groww tokens lapse at 06:00 IST each day."""
    lt = time.localtime(made)
    six = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 6, 0, 0, 0, 0, -1))
    nxt = six if made < six else six + 86400
    return time.time() >= nxt


def _connect():
    from growwapi import GrowwAPI
    cfg = settings()
    if _client["api"] is not None and not _expired(_client["made"]):
        return _client["api"]
    if cfg.get("api_key") and cfg.get("totp_secret"):
        import pyotp
        tok = GrowwAPI.get_access_token(api_key=cfg["api_key"], totp=pyotp.TOTP(cfg["totp_secret"].replace(" ", "")).now())
        token = tok.get("token") if isinstance(tok, dict) else tok
        made = time.time()
    elif cfg.get("access_token"):
        token, made = cfg["access_token"], float(cfg.get("token_saved") or time.time())
        if _expired(made):
            raise PermissionError("The Groww access token expired at 06:00. Paste a new one in GROWW, or use an API key + TOTP so it renews itself.")
    else:
        raise LookupError("not set up")
    _client.update(api=GrowwAPI(token), made=made)
    status["token_made"] = made
    return _client["api"]


def _fetch(symbols: list[str]) -> dict:
    api = _connect()
    out = {}
    for i in range(0, len(symbols), 50):
        chunk = tuple(f"NSE_{s}" for s in symbols[i:i + 50])
        got = api.get_ltp(exchange_trading_symbols=chunk, segment=api.SEGMENT_CASH)
        for k, v in (got or {}).items():
            try:
                out[k.split("_", 1)[1]] = float(v)
            except (TypeError, ValueError, IndexError):
                continue
        time.sleep(0.15)                        # Groww allows about 10 requests a second
    return out


def ltp(symbol: str, max_age: float = 30) -> float | None:
    v = _ltp.get(symbol)
    return v[0] if v and time.time() - v[1] < max_age else None


async def test(cfg: dict) -> dict:
    """Try the given keys once (a single price) before saving them."""
    old = settings()
    save({**cfg, "token_saved": time.time()})
    _client.update(api=None, made=0)
    try:
        got = await asyncio.to_thread(_fetch, ["SBIN"])
        if not got:
            raise ValueError("Groww answered but returned no price")
        status.update(state="live", detail="", error=None)
        return {"ok": True, "price": got.get("SBIN")}
    except Exception as exc:
        save(old)
        _client.update(api=None, made=0)
        status.update(state="live" if (old.get("api_key") or old.get("access_token")) and status.get("last") else "not set up", error=None, token_made=None)
        return {"ok": False, "error": f"Groww did not accept these: {exc}"[:300]}


async def run_forever(symbols_fn) -> None:
    """Every 5 s in market hours: last traded price for every name in play (results, search, watchlist)."""
    from . import yahoo
    await asyncio.sleep(20)
    while True:
        wait = 5 if yahoo.market_open() else 120
        cfg = settings()
        if not (cfg.get("api_key") or cfg.get("access_token")):
            status.update(state="not set up")
            await asyncio.sleep(30)
            continue
        try:
            syms = symbols_fn()
            if syms:
                got = await asyncio.to_thread(_fetch, syms[:400])
                now = time.time()
                for s, p in got.items():
                    _ltp[s] = (p, now)
                status.update(state="live", last=now, symbols=len(got), error=None, detail="")
        except LookupError:
            status.update(state="not set up")
        except PermissionError as exc:
            status.update(state="token expired", error=str(exc))
            wait = 60
        except Exception as exc:
            status.update(state="error", error=f"{type(exc).__name__}: {exc}"[:200])
            _client.update(api=None, made=0)
            wait = 30
        await asyncio.sleep(wait)
