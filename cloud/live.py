"""Your full India Terminal, live for a few hours on GitHub, opened from any browser through a private link.

    python cloud/live.py run 3        # start the terminal for 3 hours; the link and password go to your Telegram
    python cloud/live.py wipe         # after a session: take your private rows out of the database before it is cached
    python cloud/live.py merge        # after a session: fold your changes (watchlist, holdings, alerts...) into private.enc

The terminal is the laptop's own (backend.app), unchanged. Around it:
  - your private data (cloud/private.enc) is loaded into its database at the start and saved back at the end;
  - every page asks for a password, made fresh for each session and sent only to your Telegram;
  - Telegram sending and the phone bot stay off inside the session (the GitHub alerts job keeps doing those);
  - AI answers go to Groq (GROQ_API_KEY) first, as the terminal's "fast mode"; Ollama with qwen3:4b-instruct
    (started by the workflow, ready a minute or two in) answers when Groq fails and for local-model features;
  - the link is a Cloudflare quick tunnel (free, no account), which ends with the session.
Market data the terminal gathered is kept between sessions (without your private data), so it opens faster each time."""
import base64
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "cloud"))
import core  # noqa: E402

PORT = 8787
STARTED = time.time()
EXPORT = ROOT / "data" / "live_export.json"
PRIVATE_TABLES = {"watchlist": ("symbol", "pos"), "holdings": ("symbol", "qty", "cost"),
                  "alerts": ("id", "symbol", "op", "level", "created", "hit_ts", "hit_px"),
                  "breakers": ("id", "symbol", "metric", "op", "value", "note", "created", "state", "last_value", "last_asof", "checked"),
                  "funnel": ("symbol", "stage", "sub_industry", "weight", "conviction", "thesis_line", "key_variable", "exit_trigger", "added", "updated")}
WIPE_AFTER = list(PRIVATE_TABLES) + ["notes", "thesis"]          # never kept in the shared market-data cache


def _db():
    from backend import nse
    return nse.db


def load_private(private: dict) -> None:
    db = _db()
    for table, cols in PRIVATE_TABLES.items():
        rows = private.get(table) or []
        db.execute(f"DELETE FROM {table}")
        for r in rows:
            db.execute(f"INSERT OR REPLACE INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                       tuple(r.get(c) for c in cols))
    db.commit()
    print("Loaded your data:", {t: len(private.get(t) or []) for t in PRIVATE_TABLES})


def export_private() -> None:
    db = _db()
    out = {}
    for table, cols in PRIVATE_TABLES.items():
        out[table] = [dict(zip(cols, r)) for r in db.execute(f"SELECT {', '.join(cols)} FROM {table}").fetchall()]
    EXPORT.write_text(json.dumps({**out, "started": STARTED}, default=str))


def wipe_private() -> None:
    db = _db()
    for table in WIPE_AFTER:
        try:
            db.execute(f"DELETE FROM {table}")
        except Exception:
            pass
    db.commit()


def setup_groq() -> None:
    """The terminal's fast mode, pointed at Groq with the GitHub secret (its own settings file is Windows-encrypted)."""
    import asyncio
    from backend import fastai
    key = os.environ.get("GROQ_API_KEY")
    if not key:
        print("No GROQ_API_KEY: AI questions go to the local Ollama model once it is ready.")
        return
    try:
        model = fastai._pick("groq", asyncio.run(fastai._models("groq", key)))
    except Exception as exc:
        print(f"Groq not reachable ({type(exc).__name__}): AI questions will not work this session.")
        return
    cfg = {"enabled": True, "provider": "groq", "key": key, "model": model}
    fastai.settings = lambda: dict(cfg)
    fastai.save = lambda new: cfg.update({k: v for k, v in new.items() if k != "key"})
    print(f"AI: Groq {model}")


def add_password(app, password: str) -> None:
    """Every page and API call needs the session's password (any user name), as a browser login box."""
    import hmac
    from starlette.responses import Response

    @app.middleware("http")
    async def guard(request, call_next):
        auth = request.headers.get("authorization", "")
        given = ""
        if auth.startswith("Basic "):
            try:
                given = base64.b64decode(auth[6:]).decode().partition(":")[2]
            except Exception:
                given = ""
        if hmac.compare_digest(given.encode(), password.encode()):
            return await call_next(request)
        return Response("Password needed", status_code=401, headers={"WWW-Authenticate": 'Basic realm="India Terminal"'})


def tunnel() -> tuple[subprocess.Popen, str]:
    exe = ROOT / "cloudflared"
    proc = subprocess.Popen([str(exe), "tunnel", "--no-autoupdate", "--protocol", "http2", "--url", f"http://127.0.0.1:{PORT}"],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    t0 = time.time()
    for line in proc.stdout:
        m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", line)
        if m:
            threading.Thread(target=lambda: [None for _ in proc.stdout], daemon=True).start()    # keep draining its log
            return proc, m.group(0)
        if time.time() - t0 > 90:
            break
    raise RuntimeError("the Cloudflare link did not come up")


def run(hours: float) -> int:
    import httpx
    import uvicorn
    hours = max(0.25, min(float(hours), 5.5))
    private = core.load_private()
    from backend import app as appmod
    load_private(private)
    setup_groq()
    password = secrets.token_urlsafe(9)
    add_password(appmod.app, password)
    server = uvicorn.Server(uvicorn.Config(appmod.app, host="127.0.0.1", port=PORT, log_level="warning", access_log=False))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(120):
        try:
            if httpx.get(f"http://127.0.0.1:{PORT}/", timeout=3).status_code in (200, 401):
                break
        except Exception:
            pass
        time.sleep(1)
    proc, url = tunnel()
    appmod.LOCAL_HOSTS.add(url.split("//", 1)[1])          # the terminal answers only its own address: add this session's link
    appmod.LOCAL_ORIGINS.add(url)
    ends = core.now_ist() + __import__("datetime").timedelta(hours=hours)
    print(f"Terminal live until {ends:%H:%M} IST")                     # the link and password go to Telegram only
    with httpx.Client(timeout=30) as c:
        core.telegram(c, f"<b>INDIA TERMINAL IS LIVE</b>\n{url}\n\nPassword: <code>{password}</code> (any user name)\n"
                         f"Open until {ends:%H:%M} IST. Send “stop terminal” to end it sooner, “terminal” to start a new one.\n"
                         f"<i>Screens fill in over the first few minutes after a start.</i>")
    deadline = time.time() + hours * 3600
    try:
        while time.time() < deadline and proc.poll() is None:
            time.sleep(60)
            export_private()
    finally:
        export_private()
        wipe_private()
        server.should_exit = True
        proc.terminate()
        time.sleep(3)
    if proc.poll() is not None and time.time() < deadline - 60:
        print("The Cloudflare link dropped early.")
    with httpx.Client(timeout=30) as c:
        core.telegram(c, "India Terminal session ended. Your changes are saved. Send “terminal” to open it again.")
    return 0


def merge() -> int:
    """Fold the session's private data into cloud/private.enc as it is now (the alerts job may have changed it meanwhile):
    watchlist, holdings, funnel, breakers and alerts as you left them in the terminal, plus any alert set from your phone
    during the session, and any alert the GitHub job saw hit."""
    if not EXPORT.exists() or not os.environ.get("PRIVATE_KEY"):
        print("Nothing to merge.")
        return 0
    live = json.loads(EXPORT.read_text())
    cur = core.load_private()
    out = {**cur, **{k: live.get(k) or [] for k in ("watchlist", "holdings", "funnel", "breakers")}}

    def key(a):
        return a.get("symbol"), a.get("op"), float(a.get("level") or 0)
    now = {key(a): a for a in cur.get("alerts") or []}
    alerts = []
    for a in live.get("alerts") or []:
        b = now.pop(key(a), {})
        alerts.append({**a, "hit_ts": a.get("hit_ts") or b.get("hit_ts"), "hit_px": a.get("hit_px") or b.get("hit_px")})
    alerts += [a for a in now.values() if (a.get("created") or 0) > live.get("started", 0)]     # set from the phone meanwhile
    out["alerts"] = alerts
    core.save_private(out)
    print("Saved:", {k: len(v) for k, v in out.items() if isinstance(v, list)})
    return 0


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    if cmd == "wipe":                          # before the database is cached: take your private rows out of it
        wipe_private()
        sys.exit(0)
    sys.exit(run(sys.argv[2] if len(sys.argv) > 2 else 3) if cmd == "run" else merge())
