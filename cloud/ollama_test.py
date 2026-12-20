"""One-off speed test: Qwen3 4B (the terminal's local model) on a GitHub Actions server, no GPU.
Times two jobs like the terminal's: reading a results PDF into figures, and a short question.
Writes cloud/ollama_test_result.txt. Uses no keys."""
import io, json, os, platform, time, datetime, httpx
from pypdf import PdfReader

MODEL, OLLAMA = "qwen3:4b-instruct", "http://127.0.0.1:11434"
H = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
     "Accept": "application/json, text/plain, */*", "Referer": "https://www.nseindia.com/"}
out = [f"Run at {datetime.datetime.utcnow():%Y-%m-%d %H:%M} UTC on GitHub Actions: {os.cpu_count()} CPU cores, "
       f"{os.sysconf('SC_PAGE_SIZE') * os.sysconf('SC_PHYS_PAGES') / 2**30:.0f} GB RAM, {platform.processor() or platform.machine()}",
       f"Model: {MODEL}, num_ctx 8192 (the terminal's settings)", f"Model download + setup: {os.environ.get('PULL_SECONDS', '?')} s", ""]

# a real results PDF from the last few days
pdf_link, company = None, None
with httpx.Client(headers=H, timeout=40, follow_redirects=True) as c:
    for back in range(0, 6):
        d = (datetime.date.today() - datetime.timedelta(days=back)).strftime("%d-%m-%Y")
        rows = c.get("https://www.nseindia.com/api/corporate-announcements", params={"index": "equities", "from_date": d, "to_date": d}).json()
        for x in rows:
            if "financial result" in (x.get("desc") or "").lower() and str(x.get("attchmntFile", "")).endswith(".pdf"):
                pdf_link, company = x["attchmntFile"], x.get("sm_name"); break
        if pdf_link: break
    pdf = c.get(pdf_link).content
text = "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(pdf)).pages[:6])[:12000]
out.append(f"Test PDF: {company} ({len(text)} characters of text read)")

def ask(prompt, label):
    t = time.time()
    r = httpx.post(f"{OLLAMA}/api/generate", timeout=1800, json={"model": MODEL, "prompt": prompt, "stream": False,
                   "options": {"num_ctx": 8192, "temperature": 0}, "keep_alive": "30m"}).json()
    wall = time.time() - t
    pe, pd = r.get("prompt_eval_count", 0), r.get("prompt_eval_duration", 1) / 1e9
    ec, ed = r.get("eval_count", 0), r.get("eval_duration", 1) / 1e9
    out.append(f"{label}: {wall:.0f} s total | reading {pe} tokens at {pe / pd:.0f} tok/s | writing {ec} tokens at {ec / ed:.1f} tok/s"
               + (f" | model load {r.get('load_duration', 0) / 1e9:.0f} s" if r.get("load_duration", 0) > 2e9 else ""))
    return r.get("response", "")

ask("Say OK.", "Warm-up (loads the model into memory)")
ans = ask("From this quarterly results filing, give revenue from operations, EBITDA, profit after tax and EPS for the latest quarter, "
          "as JSON with keys revenue, ebitda, pat, eps (crore / rupees). Filing text:\n\n" + text, "Results PDF to figures (like RSUM)")
out.append("  answer: " + " ".join(ans.split())[:300])
ask("In two sentences, what does this filing say about the company's quarter?\n\n" + text[:5000], "Short question on 5,000 characters (like ASK / CHAT)")
open("cloud/ollama_test_result.txt", "w").write("\n".join(out) + "\n")
print("\n".join(out))
