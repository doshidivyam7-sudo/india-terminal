"""AI reading assistant on your own computer, through Ollama (free, nothing leaves this PC).

A small local model cannot read a whole DRHP at once, so the document's text is extracted
(and kept), split into passages, and only the passages that best match the question are
given to the model, each labelled with its page. Settings: data/ai_settings.json.
"""
import asyncio
import io
import json
import math
import re
import time
from collections import Counter

import httpx

from . import pdftext, concalls, drhp, nse

SETTINGS = nse.DATA_DIR / "ai_settings.json"
DEFAULTS = {"url": "http://127.0.0.1:11434", "model": "qwen3:4b-instruct", "num_ctx": 8192, "context_chars": 5000, "keep_alive": "30m"}
MAX_PDF = 120 * 1024 * 1024
SYSTEM = ("You are a research assistant to an Indian equity analyst. Answer ONLY from the document passages provided. "
          "Each passage starts with its page, like [p12]. Quote figures exactly with units and periods, cite the page in brackets "
          "after each point, and if the passages do not contain the answer, say so plainly instead of guessing. Be concise. "
          "This is research support, not investment advice.")
STOP = set("the a an and or of to in on for with by is are was were be been at as from that this these those it its what which who how "
           "did does do any all about into than then their there they them our we you your has have had will would can could should "
           "company limited ltd please tell me give explain".split())

nse.db.executescript("""
    CREATE TABLE IF NOT EXISTS doc_text (src TEXT PRIMARY KEY, title TEXT, pages INTEGER, text TEXT, added REAL);
    CREATE TABLE IF NOT EXISTS ai_answers (
        id TEXT PRIMARY KEY, src TEXT, question TEXT, answer TEXT, title TEXT, model TEXT, pages TEXT, seconds REAL, ts REAL);
""")
nse.db.commit()


def settings() -> dict:
    try:
        return {**DEFAULTS, **json.loads(SETTINGS.read_text(encoding="utf-8"))}
    except (OSError, ValueError):
        return dict(DEFAULTS)


def save(cfg: dict) -> None:
    SETTINGS.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


async def status() -> dict:
    cfg = settings()
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            tags = (await c.get(cfg["url"] + "/api/tags")).json().get("models", [])
        models = [m["name"] for m in tags]
        ok = True
    except Exception:
        models, ok = [], False
    return {"enabled": ok and bool(models), "reachable": ok, "models": models, "model": cfg["model"],
            "model_present": cfg["model"] in models, "url": cfg["url"], "provider": "Ollama (on this computer)"}


def set_model(name: str) -> None:
    cfg = settings()
    cfg["model"] = name
    save(cfg)


# ---------------------------------------------------------------- document text
_POOL = None


def _pool():
    """One worker process for PDF parsing (pypdf holds the GIL for seconds on big files)."""
    global _POOL
    if _POOL is None:
        from concurrent.futures import ProcessPoolExecutor
        _POOL = ProcessPoolExecutor(max_workers=1, initializer=pdftext.watch_parent)
    return _POOL


def _pdf_pages(data: bytes, progress=None) -> list[str]:
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    out = []
    n = min(len(reader.pages), 900)
    for k, page in enumerate(reader.pages[:900]):
        if progress and k % 20 == 0:
            progress(f"Reading the document: page {k + 1} of {n}")
        try:
            out.append(re.sub(r"[ \t]+", " ", page.extract_text() or ""))
        except Exception:
            out.append("")
    return out


async def _document(src: str, progress=None) -> tuple[str, str, int]:
    """(title, text with [pN] page markers, pages) for a PDF link, drhp:<id> or cc:<link>; cached."""
    row = nse.db.execute("SELECT title, text, pages FROM doc_text WHERE src = ?", (src,)).fetchone()
    if row:
        return row
    if src.startswith("cc:"):
        r = nse.db.execute("SELECT symbol, published, text, pages FROM transcripts WHERE link = ?", (src[3:],)).fetchone()
        if not r:
            raise ValueError("That transcript is not in the library yet")
        return f"{r[0]} concall transcript ({r[1][:10]})", r[2], r[3]
    if src.startswith("drhp:"):
        doc = drhp.get(src[5:])
        if not doc:
            raise ValueError("Unknown offer document")
        an = await drhp.analyse(src[5:])
        url = an.get("pdf")
        if not url:
            raise ValueError("No PDF is attached to this SEBI page")
        title = f"{doc['company']} — {doc['doc_type']}"
    else:
        url, title = src, src.rsplit("/", 1)[-1]
    if progress:
        progress("Downloading the document")
    async with httpx.AsyncClient(timeout=180, follow_redirects=True, headers=concalls.HEADERS) as c:
        r = await c.get(url)
    if r.status_code != 200 or r.content[:4] != b"%PDF":
        raise ValueError("The link is not a downloadable PDF")
    if len(r.content) > MAX_PDF:
        raise ValueError("The PDF is over 120 MB")
    if progress:
        progress("Reading the document")
    try:
        pages = await asyncio.get_running_loop().run_in_executor(_pool(), pdftext.pages, r.content)
    except Exception as exc:                       # worker died: start a fresh one and try once more
        if type(exc).__name__ != "BrokenProcessPool":
            raise
        global _POOL
        _POOL = None
        pages = await asyncio.get_running_loop().run_in_executor(_pool(), pdftext.pages, r.content)
    text = "\n".join(f"[p{i + 1}] {p}" for i, p in enumerate(pages))
    if len(text) < 300:
        raise ValueError("This PDF has no readable text (it is probably scanned images)")
    nse.db.execute("REPLACE INTO doc_text VALUES (?, ?, ?, ?, ?)", (src, title, len(pages), text, time.time()))
    nse.db.commit()
    return title, text, len(pages)


def _passages(text: str, size: int = 900) -> list[tuple[str, str]]:
    """Split into ~size-char passages, each tagged with the page it starts on."""
    out, page = [], "p1"
    for block in re.split(r"(?=\[p\d+\] )", text):
        m = re.match(r"\[(p\d+)\] ", block)
        if m:
            page, block = m.group(1), block[m.end():]
        for i in range(0, len(block), size):
            chunk = block[i:i + size].strip()
            if len(chunk) > 60:
                out.append((page, chunk))
    return out


def _words(s: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9][a-z0-9&.%-]*", s.lower()) if len(w) > 2 and w not in STOP]


def select(text: str, question: str, budget: int) -> tuple[str, list[str]]:
    """Pick the passages that best match the question (BM25), within a character budget."""
    ps = _passages(text)
    if not ps:
        return "", []
    q = _words(question)
    docs = [Counter(_words(p)) for _, p in ps]
    n, avg = len(docs), sum(sum(d.values()) for d in docs) / max(1, len(docs))
    df = Counter(w for d in docs for w in set(d))
    scores = []
    for i, d in enumerate(docs):
        L = sum(d.values()) or 1
        s = 0.0
        for w in set(q):
            if d.get(w):
                idf = math.log(1 + (n - df[w] + 0.5) / (df[w] + 0.5))
                s += idf * d[w] * 2.2 / (d[w] + 1.2 * (0.25 + 0.75 * L / avg))
        scores.append(s)
    order = sorted(range(n), key=lambda i: -scores[i])
    keep, used = ({0}, len(ps[0][1])) if budget >= 8000 else (set(), 0)   # the opening (often a cover letter) only when there is room
    for i in order:
        if scores[i] <= 0 or used + len(ps[i][1]) > budget:
            continue
        keep.add(i)
        used += len(ps[i][1])
    chosen = sorted(keep)
    return "\n\n".join(f"[{ps[i][0]}] {ps[i][1]}" for i in chosen), sorted({ps[i][0] for i in chosen}, key=lambda p: int(p[1:]))


# ---------------------------------------------------------------- asking
async def ask(src: str, question: str) -> dict:
    cfg = settings()
    st = await status()
    if not st["reachable"]:
        return {"ok": False, "error": "Ollama is not running. Start the Ollama app on this computer and try again."}
    if not st["model_present"]:
        return {"ok": False, "error": f"The model {cfg['model']} is not installed in Ollama. Pick one of: {', '.join(st['models']) or 'none installed'}."}
    try:
        title, text, pages = await _document(src)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    context, used = select(text, question, cfg["context_chars"])
    t0 = time.time()
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(600, connect=10)) as c:
            r = await c.post(cfg["url"] + "/api/chat", json={
                "model": cfg["model"], "stream": False, "think": False,
                "options": {"num_ctx": cfg["num_ctx"], "temperature": 0.2},
                "messages": [{"role": "system", "content": SYSTEM},
                             {"role": "user", "content": f"Document: {title} ({pages} pages)\n\nPassages:\n{context}\n\nQuestion: {question[:2000]}"}]})
        if r.status_code == 400 and "think" in r.text:      # models without a thinking switch
            async with httpx.AsyncClient(timeout=httpx.Timeout(600, connect=10)) as c:
                r = await c.post(cfg["url"] + "/api/chat", json={
                    "model": cfg["model"], "stream": False, "options": {"num_ctx": cfg["num_ctx"], "temperature": 0.2},
                    "messages": [{"role": "system", "content": SYSTEM},
                                 {"role": "user", "content": f"Document: {title} ({pages} pages)\n\nPassages:\n{context}\n\nQuestion: {question[:2000]}"}]})
        r.raise_for_status()
        body = r.json()
    except httpx.TimeoutException:
        return {"ok": False, "error": "The local model took more than 10 minutes. Try a shorter question or a smaller model."}
    except Exception as exc:
        return {"ok": False, "error": f"Ollama error: {exc}"}
    answer = re.sub(r"<think>.*?</think>", "", body.get("message", {}).get("content", ""), flags=re.S).strip()
    return {"ok": True, "title": title, "answer": answer, "model": cfg["model"], "pages_used": used,
            "seconds": round(time.time() - t0, 1), "tokens": {"in": body.get("prompt_eval_count"), "out": body.get("eval_count")}}


# ---------------------------------------------------------------- background jobs (stream as the model writes)
JOBS: dict[str, dict] = {}


def start(src: str, question: str) -> str:
    jid = f"{int(time.time() * 1000):x}"
    JOBS[jid] = {"id": jid, "src": src, "question": question[:2000], "state": "running", "stage": "Starting",
                 "answer": "", "started": time.time()}
    asyncio.create_task(_run(JOBS[jid]))
    for old in [k for k, v in JOBS.items() if time.time() - v["started"] > 6 * 3600]:
        JOBS.pop(old, None)
    return jid


USER = {"active": 0, "last": 0.0}


def user_busy() -> bool:
    """True while you are asking something, and for 90 seconds after (room for follow-up questions)."""
    return USER["active"] > 0 or time.time() - USER["last"] < 90


async def _run(job: dict) -> None:
    from . import fastai
    local = not fastai.ready()
    if local:                                          # only a local question needs the local model to itself
        USER["active"] += 1
    try:
        await _run_inner(job)
    finally:
        if local:
            USER["active"] -= 1
            USER["last"] = time.time()
        elif not job.get("fast"):                      # it fell back to the local model
            USER["last"] = time.time()


FAST_CONTEXT_CHARS = 8000       # about 2,000 tokens: four questions a minute fit Groq's free per-minute allowance


async def _run_fast(job: dict) -> bool:
    """Answer with the online model. False (and nothing written) if it fails, so the local model can take over."""
    from . import fastai
    fc = fastai.settings()
    job["stage"] = "Opening the document"
    title, text, pages = await _document(job["src"], lambda m: job.__setitem__("stage", m))
    context, used = await asyncio.to_thread(select, text, job["question"], FAST_CONTEXT_CHARS)
    prompt = f"Document: {title} ({pages} pages)\n\nPassages:\n{context}\n\nQuestion: {job['question']}"
    plabel = fastai.PROVIDERS[fc["provider"]]["label"]
    t0 = time.time()
    label, done, waits, last = "", False, [], ""
    for attempt in range(2):                           # once through the models; once more after a short wait
        for model in fastai.models_to_try(fc):
            label = f"{plabel} {model}"
            job.update(pages_used=used, model=label, stage=f"{label} is reading {len(used)} passages", fast=True, answer="")
            try:
                async for piece in fastai.stream(fc["provider"], fc["key"], model, SYSTEM, prompt):
                    if not job["answer"]:
                        job["stage"] = f"{label} is writing"
                    job["answer"] += piece
                done = True
                break
            except Exception as exc:
                last = str(exc)
                if "429" not in last:                  # not a rate limit (bad key, no internet): no point trying others
                    break
                w = fastai.wait_hint(last)
                if w is not None:
                    waits.append(w)
                if job["answer"]:                      # it had started writing: keep what came
                    done = True
                    break
        if done or "429" not in last or attempt == 1:
            break
        pause = min(waits) if waits else None
        if pause is None or pause > 15:                # the limit resets too late: the local model will be quicker
            break
        job["stage"] = f"Free limit reached on every {plabel} model; waiting {pause:.0f}s for it to reset"
        await asyncio.sleep(pause + 0.5)
        waits = []
    if not done:
        fastai.status.update(last_error=last[:200], fallbacks=fastai.status["fallbacks"] + 1)
        job.update(answer="", fast=False, stage=f"Fast mode failed ({last[:80]}); asking the local model instead")
        return False
    if not job["answer"].strip():
        job.update(fast=False, stage="Fast mode returned nothing; asking the local model instead")
        return False
    fastai.status.update(last_error=None, last_used=time.time(), answered=fastai.status["answered"] + 1)
    job.update(state="done", stage="Done", seconds=round(time.time() - t0, 1))
    nse.db.execute("REPLACE INTO ai_answers VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                   (job["id"], job["src"], job["question"], job["answer"].strip(), title, label, ",".join(used), job["seconds"], time.time()))
    nse.db.commit()
    return True


async def _run_inner(job: dict) -> None:
    from . import fastai
    if fastai.ready():
        try:
            if await _run_fast(job):
                return
        except Exception as exc:                       # the document could not be opened, etc.: try locally
            job["stage"] = f"Fast mode could not run ({type(exc).__name__}); asking the local model instead"
    cfg = settings()
    try:
        st = await status()
        if not st["reachable"]:
            raise ValueError("Ollama is not running. Start the Ollama app on this computer and ask again.")
        if not st["model_present"]:
            raise ValueError(f"The model {cfg['model']} is not installed in Ollama. Pick one of: {', '.join(st['models']) or 'none installed'}.")
        job["stage"] = "Opening the document"
        title, text, pages = await _document(job["src"], lambda m: job.__setitem__("stage", m))
        job.update(title=title, stage="Choosing the most relevant passages")
        context, used = await asyncio.to_thread(select, text, job["question"], cfg["context_chars"])
        job.update(pages_used=used, model=cfg["model"], stage=f"{cfg['model']} is reading {len(used)} passages")
        body = {"model": cfg["model"], "stream": True, "think": False, "keep_alive": cfg["keep_alive"],
                "options": {"num_ctx": cfg["num_ctx"], "temperature": 0.2},
                "messages": [{"role": "system", "content": SYSTEM},
                             {"role": "user", "content": f"Document: {title} ({pages} pages)\n\nPassages:\n{context}\n\nQuestion: {job['question']}"}]}
        t0 = time.time()
        async with httpx.AsyncClient(timeout=httpx.Timeout(900, connect=10)) as c:
            for attempt in (1, 2):
                async with c.stream("POST", cfg["url"] + "/api/chat", json=body) as r:
                    if r.status_code == 400 and attempt == 1:
                        body.pop("think", None)              # model without a thinking switch
                        continue
                    r.raise_for_status()
                    async for line in r.aiter_lines():
                        if not line:
                            continue
                        msg = json.loads(line)
                        piece = (msg.get("message") or {}).get("content") or ""
                        if piece:
                            if not job["answer"]:
                                job["stage"] = f"{cfg['model']} is writing"
                            job["answer"] += piece
                        if msg.get("done"):
                            job["tokens"] = {"in": msg.get("prompt_eval_count"), "out": msg.get("eval_count")}
                break
        job["answer"] = re.sub(r"<think>.*?</think>", "", job["answer"], flags=re.S).strip()
        job.update(state="done", stage="Done", seconds=round(time.time() - t0, 1))
        nse.db.execute("REPLACE INTO ai_answers VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (job["id"], job["src"], job["question"], job["answer"], title, cfg["model"], ",".join(used), job["seconds"], time.time()))
        nse.db.commit()
    except Exception as exc:
        job.update(state="error", error=str(exc) or type(exc).__name__)


def history(src: str, limit: int = 20) -> list[dict]:
    keys = ("id", "src", "question", "answer", "title", "model", "pages", "seconds", "ts")
    return [dict(zip(keys, r)) for r in nse.db.execute(
        f"SELECT {', '.join(keys)} FROM ai_answers WHERE src = ? ORDER BY ts DESC LIMIT ?", (src, limit)).fetchall()]


async def warm() -> None:
    """Load the model into memory shortly after start, so the first question does not wait for it."""
    await asyncio.sleep(20)
    cfg = settings()
    try:
        async with httpx.AsyncClient(timeout=120) as c:
            await c.post(cfg["url"] + "/api/generate", json={"model": cfg["model"], "prompt": "", "keep_alive": cfg["keep_alive"]})
    except Exception:
        pass
