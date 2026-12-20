"""Company copilot: questions about a whole company, concall preparation, and what changed between concalls.

Each one gathers what the terminal already holds on the company (official results, guidance record, red flags,
ownership changes, order wins, insider trades, fund raising, monthly updates, valuation band, recent filings and the
most relevant concall passages) into one short brief, and asks the fast online model (local model as the backup).
Every fact in the brief is labelled with its source so answers can cite it."""
import asyncio
import json
import re
import time

import httpx

from . import ai, nse

SYSTEM = ("You are a research assistant to an Indian equity analyst. Use ONLY the material provided; each block is labelled "
          "with its source in square brackets, like [RESULTS] or [CONCALL 2026-11-07]. Cite the label after each point. "
          "Quote figures exactly with units and periods. If the material does not answer the question, say so plainly. "
          "Be concise and specific. Research support, not investment advice.")
PREP_TASK = ("Write 15 to 20 sharp questions this analyst should ask management on the next earnings call. Base every question on a "
             "specific item in the material: a guidance number missed or met, a margin or growth change, a red flag, a change in "
             "ownership or pledges, an order win, a fund raise, a monthly trend, or something management said last time. Group them "
             "under short headings (Growth and guidance, Margins and costs, Balance sheet and cash, Governance and ownership, "
             "Strategy). After each question add the reason in brackets with its source label. No generic questions.")
DIFF_TASK = ("Compare the two concalls. List, with source labels: (1) guidance that was raised, cut, reiterated or dropped, with "
             "the old and new numbers; (2) new topics management raised this time; (3) topics from last time that were not "
             "mentioned now; (4) changes in tone or confidence on demand, margins, capex and risks, quoting short phrases. "
             "Finish with the three changes that matter most for the investment case.")


def _fmt(v, d=1):
    return "-" if v is None else (f"{v:,.{d}f}" if isinstance(v, (int, float)) else str(v))


def brief(sym: str) -> str:
    """Everything structured the terminal knows about the company, compact and labelled."""
    from . import filings, funding, guidance, holdings, insider, monthly, orders, redflags, results, valuation
    sym = sym.upper()
    out = []
    try:
        basis, rows = results._rows(sym, None)
        if rows:
            from .notify import fq
            lines = [f"{fq(r['qe'])} (quarter to {r['qe']}): revenue {_fmt(r.get('nii') if r.get('bank') else r.get('revenue'), 0)} cr "
                     f"({_fmt(r.get('nii_yoy') if r.get('bank') else r.get('revenue_yoy'))}% YoY), "
                     + (f"EBITDA margin {_fmt(r.get('ebitda_m'))}%, " if not r.get("bank") else f"provisions {_fmt(r.get('provisions'), 0)} cr, ")
                     + f"PAT {_fmt(r.get('pat'), 0)} cr ({_fmt(r.get('pat_yoy'))}% YoY), EPS {_fmt(r.get('eps'), 2)}" for r in rows[-6:]]
            out.append(f"[RESULTS] official quarterly results filed with NSE, {basis}, Rs crore. Indian fiscal year: FY27 runs April 2026 "
                       f"to March 2027 (Q1 April-June, Q2 July-September, Q3 October-December, Q4 January-March):\n" + "\n".join(lines))
    except Exception:
        pass
    try:
        g = guidance.company(sym)
        if g["items"]:
            rec = g["record"]
            lines = [f"{i['call_date'][:10]} call: {i['metric_label']} {i['low']}{'-' + str(i['high']) if i['high'] != i['low'] else ''}{i['unit']} "
                     f"for {i['period']} -> {i['verdict']}" + (f" (delivered {i['actual']})" if i.get("actual") is not None else "") for i in g["items"][:12]]
            out.append(f"[GUIDANCE] promises from past concalls and how they turned out (credibility {rec.get('credibility')}%):\n" + "\n".join(lines))
    except Exception:
        pass
    try:
        fl = redflags.query(sym, 3650)["items"][:10]
        if fl:
            out.append("[RED FLAGS] governance events filed:\n" + "\n".join(f"{f['published'][:10]} {f['severity']}: {f['label']} - {f['detail'][:120]}" for f in fl))
    except Exception:
        pass
    try:
        ch = holdings.change(sym)
        if ch:
            s = (f"quarter to {ch['qe']}: promoters {_fmt(ch.get('promoter'), 2)}% ({_fmt(ch.get('promoter_chg'), 2)}pp), FPIs {_fmt(ch.get('fpi'), 2)}% "
                 f"({_fmt(ch.get('fpi_chg'), 2)}pp), DIIs {_fmt(ch.get('dii'), 2)}% ({_fmt(ch.get('dii_chg'), 2)}pp), MFs {_fmt(ch.get('mf'), 2)}% ({_fmt(ch.get('mf_chg'), 2)}pp)")
            if ch.get("new_holders"):
                s += "; new 1%+ holders: " + ", ".join(f"{x['name']} {x['pct']}%" for x in ch["new_holders"][:4])
            p = holdings.pledges(sym)
            if p and p[0].get("pledged_pct_of_promoter"):
                s += f"; promoter shares pledged {p[0]['pledged_pct_of_promoter']}% ({p[0]['asof']})"
            out.append("[OWNERSHIP] " + s)
    except Exception:
        pass
    try:
        od = [o for o in orders.company(sym) if o.get("value_cr")][:6]
        if od:
            out.append("[ORDERS] order wins and MoUs, last 60 days:\n" + "\n".join(
                f"{o['filed'][:10]} {o.get('kind') or 'ORDER'} Rs {_fmt(o['value_cr'], 0)} cr" + (f" ({o['ratio']}% of annual revenue)" if o.get("ratio") else "") for o in od))
    except Exception:
        pass
    try:
        ins = [i for i in insider.company(sym) if i.get("value_cr")][:6]
        if ins:
            out.append("[INSIDER] insider trades disclosed:\n" + "\n".join(
                f"{i['disclosed'][:10]} {i['person'][:40]} ({i['category']}) {i['dir']} Rs {_fmt(i['value_cr'], 2)} cr" for i in ins))
    except Exception:
        pass
    try:
        fu = funding.company(sym)[:5]
        if fu:
            out.append("[FUNDING] fund raising filed:\n" + "\n".join(
                f"{f['filed'][:10]} {f['kind']} {f['stage']}" + (f" Rs {_fmt(f['amount_cr'], 0)} cr" if f.get("amount_cr") else "")
                + (f", {f['dilution_pct']}% dilution" if f.get("dilution_pct") else "") for f in fu))
    except Exception:
        pass
    try:
        mb = monthly.company(sym)["series"][:6]
        if mb:
            out.append("[MONTHLY] monthly business updates:\n" + "\n".join(
                f"{s['metric']}: " + ", ".join(f"{p['month']} {_fmt(p['value'], 0)} {p['unit']}" + (f" ({p['yoy']}% YoY)" if p.get("yoy") is not None else "")
                                               for p in s["points"][:3]) for s in mb))
    except Exception:
        pass
    try:
        b = valuation._memo.get(sym, (0, {}))[1]
        if b.get("ok"):
            out.append(f"[VALUATION] P/E {b['pe']}x on trailing EPS, {b['percentile']}th percentile of its {b['years']}-year range "
                       f"(median {b['median']}x, range {b['min']}-{b['max']}x)")
    except Exception:
        pass
    try:
        fs = filings.query([sym], None, 15)["items"]
        if fs:
            out.append("[FILINGS] latest exchange filings:\n" + "\n".join(
                f"{f['published'][:10]} {re.sub(r'^.*?has informed the Exchange (about|regarding)\\s*', '', f['summary'] or '')[:110]}" for f in fs[:12]))
    except Exception:
        pass
    return "\n\n".join(out)


def _transcripts(sym: str, n: int = 2) -> list[tuple[str, str]]:
    return nse.db.execute("SELECT published, text FROM transcripts WHERE symbol = ? AND length(text) > 3000 ORDER BY published DESC LIMIT ?",
                          (sym.upper(), n)).fetchall()


def _concall_passages(sym: str, question: str, budget: int) -> str:
    rows = _transcripts(sym, 1)
    if not rows:
        return ""
    date, text = rows[0]
    ctx, _ = ai.select(text, question, budget)
    return f"[CONCALL {date[:10]}] passages from the latest concall transcript:\n{ctx}"


async def _ask(job: dict, system: str, user: str) -> None:
    """Stream an answer into the job: the fast online model (rotating models on limits), else the local model."""
    from . import fastai
    t0 = time.time()
    if fastai.ready():
        fc = fastai.settings()
        label_p = fastai.PROVIDERS[fc["provider"]]["label"]
        for model in fastai.models_to_try(fc):
            job.update(model=f"{label_p} {model}", stage=f"{label_p} {model} is reading", answer="")
            try:
                async for piece in fastai.stream(fc["provider"], fc["key"], model, system, user):
                    if not job["answer"]:
                        job["stage"] = f"{label_p} {model} is writing"
                    job["answer"] += piece
                if job["answer"].strip():
                    fastai.status.update(last_error=None, last_used=time.time(), answered=fastai.status["answered"] + 1)
                    job.update(seconds=round(time.time() - t0, 1))
                    return
            except Exception as exc:
                fastai.status["last_error"] = str(exc)[:200]
                if "429" not in str(exc) and job["answer"]:
                    break
                if "429" not in str(exc):
                    break
        fastai.status["fallbacks"] += 1
    # the local model
    cfg = ai.settings()
    st = await ai.status()
    if not (st["reachable"] and st["model_present"]):
        raise ValueError("Fast mode is unavailable and Ollama is not running.")
    user = user[:9000]                       # keep the local model quick
    job.update(model=cfg["model"], stage=f"{cfg['model']} (local) is reading", answer="")
    body = {"model": cfg["model"], "stream": True, "keep_alive": cfg["keep_alive"], "options": {"num_ctx": cfg["num_ctx"], "temperature": 0.2},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    ai.USER["active"] += 1
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(900, connect=10)) as c:
            async with c.stream("POST", cfg["url"] + "/api/chat", json=body) as r:
                r.raise_for_status()
                async for line in r.aiter_lines():
                    if line:
                        piece = (json.loads(line).get("message") or {}).get("content") or ""
                        if piece and not job["answer"]:
                            job["stage"] = f"{cfg['model']} (local) is writing"
                        job["answer"] += piece
    finally:
        ai.USER["active"] -= 1
        ai.USER["last"] = time.time()
    job.update(seconds=round(time.time() - t0, 1))


async def _run(job: dict) -> None:
    sym, kind, q = job["symbol"], job["kind"], job["question"]
    try:
        job["stage"] = "Gathering what the terminal holds on " + sym
        facts = await asyncio.to_thread(brief, sym)
        if kind == "CHAT":
            calls = await asyncio.to_thread(_concall_passages, sym, q, 3500)
            material = (facts[:5500] + ("\n\n" + calls if calls else ""))
            if not material.strip():
                raise ValueError(f"The terminal holds nothing on {sym} yet.")
            await _ask(job, SYSTEM, f"Company: {sym}\n\nMaterial:\n{material}\n\nQuestion: {q}")
        elif kind == "PREP":
            calls = await asyncio.to_thread(_concall_passages, sym, "guidance outlook expect margin growth demand capex order pipeline risk", 3000)
            material = facts[:6000] + ("\n\n" + calls if calls else "")
            if not material.strip():
                raise ValueError(f"The terminal holds nothing on {sym} yet.")
            await _ask(job, SYSTEM, f"Company: {sym}\n\nMaterial:\n{material}\n\nTask: {PREP_TASK}")
        elif kind == "DIFF":
            rows = await asyncio.to_thread(_transcripts, sym, 2)
            if len(rows) < 2:
                raise ValueError(f"Two concall transcripts are needed; the library has {len(rows)} for {sym}.")
            qry = "guidance outlook expect target margin growth demand capex order pipeline risk headwind tailwind confident"
            parts = []
            for date, text in rows:
                ctx, _ = await asyncio.to_thread(ai.select, text, qry, 3600)
                parts.append(f"[CONCALL {date[:10]}]\n{ctx}")
            await _ask(job, SYSTEM, f"Company: {sym}\nThe newer call is {rows[0][0][:10]}, the earlier one {rows[1][0][:10]}.\n\n"
                                    f"{parts[1]}\n\n{parts[0]}\n\nTask: {DIFF_TASK}")
        job["answer"] = re.sub(r"<think>.*?</think>", "", job["answer"], flags=re.S).strip()
        job.update(state="done", stage="Done")
        nse.db.execute("REPLACE INTO ai_answers VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (job["id"], job["src"], q, job["answer"], f"{sym} {kind}", job.get("model", ""), "", job.get("seconds") or 0, time.time()))
        nse.db.commit()
    except Exception as exc:
        job.update(state="error", error=str(exc) or type(exc).__name__)


LABELS = {"CHAT": "Question", "PREP": "Concall preparation", "DIFF": "What changed between the last two concalls"}


def start(kind: str, sym: str, question: str = "") -> str:
    kind = kind.upper()
    jid = f"{int(time.time() * 1000):x}{kind[:1]}"
    ai.JOBS[jid] = {"id": jid, "src": f"co:{sym.upper()}:{kind}", "symbol": sym.upper(), "kind": kind,
                    "question": (question or LABELS.get(kind, kind))[:1500], "state": "running", "stage": "Starting", "answer": "",
                    "started": time.time()}
    asyncio.create_task(_run(ai.JOBS[jid]))
    return jid


async def ask_now(sym: str, question: str, timeout: float = 120) -> dict:
    """Run a company question to the end (for Telegram)."""
    jid = start("CHAT", sym, question)
    t0 = time.time()
    while ai.JOBS[jid]["state"] == "running" and time.time() - t0 < timeout:
        await asyncio.sleep(0.5)
    return ai.JOBS[jid]
