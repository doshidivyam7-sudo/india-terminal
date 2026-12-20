"""Fast mode: your AI questions answered by a free online model (Groq or Google Gemini) in a second or two.

Only the passages chosen for your question and the question itself are sent (public filings and transcripts).
Background work (results, guidance, monthly updates) stays on your local model. If the online model fails for any
reason (no internet, limit reached, key revoked), the question is answered by the local model instead.
Keys are stored encrypted with your Windows account (DPAPI)."""
import json
import time

import httpx

from . import nse, secret

SETTINGS = nse.DATA_DIR / "fast_ai.json"
PROVIDERS = {
    "groq": {"label": "Groq", "base": "https://api.groq.com/openai/v1", "keys_page": "https://console.groq.com/keys",
             "prefer": ["llama-3.3-70b", "gpt-oss-120b", "qwen3-32b", "llama-4", "gpt-oss-20b", "llama-3.1-8b"]},
    "gemini": {"label": "Google Gemini", "base": "https://generativelanguage.googleapis.com/v1beta", "keys_page": "https://aistudio.google.com/apikey",
               "prefer": ["flash-lite", "flash"]},
}
status = {"last_error": None, "last_used": None, "answered": 0, "fallbacks": 0}


def settings() -> dict:
    try:
        cfg = json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"enabled": False}
    try:
        cfg["key"] = secret.reveal(cfg.get("key") or "")
    except OSError:
        cfg["key"] = ""
    return cfg


def save(cfg: dict) -> None:
    SETTINGS.write_text(json.dumps({**cfg, "key": secret.protect(cfg.get("key") or "")}, indent=2), encoding="utf-8")


def public() -> dict:
    cfg = settings()
    return {"enabled": bool(cfg.get("enabled") and cfg.get("key")), "provider": cfg.get("provider"), "model": cfg.get("model"),
            "has_key": bool(cfg.get("key")), "providers": {k: {"label": v["label"], "keys_page": v["keys_page"]} for k, v in PROVIDERS.items()},
            **status}


def ready() -> bool:
    cfg = settings()
    return bool(cfg.get("enabled") and cfg.get("key") and cfg.get("provider") in PROVIDERS and cfg.get("model"))


async def _models(provider: str, key: str) -> list[str]:
    p = PROVIDERS[provider]
    async with httpx.AsyncClient(timeout=20) as c:
        if provider == "groq":
            r = await c.get(p["base"] + "/models", headers={"Authorization": f"Bearer {key}"})
            r.raise_for_status()
            return [m["id"] for m in r.json().get("data", []) if m.get("active", True)]
        r = await c.get(p["base"] + "/models", params={"key": key, "pageSize": 200})
        r.raise_for_status()
        return [m["name"].split("/", 1)[-1] for m in r.json().get("models", [])
                if "generateContent" in (m.get("supportedGenerationMethods") or [])]


def _pick(provider: str, models: list[str]) -> str | None:
    """The best model on offer for reading documents: the provider's large fast models first."""
    ms = [m for m in models if not any(x in m.lower() for x in ("whisper", "tts", "guard", "embed", "image", "vision", "audio", "live", "preview-tts"))]
    if provider == "gemini":
        flash = sorted([m for m in ms if "flash" in m and "lite" not in m and "thinking" not in m], reverse=True)
        lite = sorted([m for m in ms if "flash-lite" in m], reverse=True)
        return (flash or lite or ms or [None])[0]
    for want in PROVIDERS[provider]["prefer"]:
        hit = sorted([m for m in ms if want in m.lower()], reverse=True)
        if hit:
            return hit[0]
    return ms[0] if ms else None


def _candidates(provider: str, models: list[str]) -> list[str]:
    """Models to try, best first. Free tiers often give the newest and 'pro' models no allowance, so the order is:
    stable fast models, then their lighter versions, then previews; 'pro' and experimental last."""
    ms = [m for m in models if not any(x in m.lower() for x in ("whisper", "tts", "guard", "embed", "image", "vision", "audio", "live", "aqa", "learnlm", "gemma",
                                                                    "orpheus", "allam", "playai", "compound", "safeguard"))]
    if provider == "gemini":
        def rank(m):
            low = m.lower()
            preview = any(x in low for x in ("preview", "exp", "-latest"))
            kind = 0 if ("flash" in low and "lite" not in low) else 1 if "flash-lite" in low else 3 if "pro" in low else 2
            ver = [int(x) for x in __import__("re").findall(r"\d+", low)[:2]] or [0]
            return (preview, kind, [-v for v in ver])
        return sorted(ms, key=rank)
    out = []
    for want in PROVIDERS[provider]["prefer"]:
        out += [m for m in sorted(ms, reverse=True) if want in m.lower() and m not in out]
    return out + [m for m in ms if m not in out]


async def connect(provider: str, key: str) -> dict:
    """Check the key by listing the provider's models, pick one, and run a one-line test before saving."""
    provider, key = (provider or "").lower().strip(), (key or "").strip()
    if provider not in PROVIDERS:
        return {"ok": False, "error": "Choose Groq or Gemini."}
    try:
        models = await _models(provider, key)
    except httpx.HTTPStatusError as exc:
        return {"ok": False, "error": f"{PROVIDERS[provider]['label']} did not accept that key ({exc.response.status_code}). Copy it again from {PROVIDERS[provider]['keys_page']}"}
    except Exception as exc:
        return {"ok": False, "error": f"Could not reach {PROVIDERS[provider]['label']}: {type(exc).__name__}"}
    candidates = _candidates(provider, models)
    if not candidates:
        return {"ok": False, "error": "That account has no text models available."}
    tried = []
    for model in candidates[:8]:
        t0 = time.time()
        try:
            text = "".join([p async for p in stream(provider, key, model, "You answer in one short line.", "Reply with the word ready.")])
        except Exception as exc:
            msg = str(exc)
            tried.append(f"{model} ({msg.split(':')[0]})")
            if any(code in msg for code in ("429", "403", "404", "400")):
                continue                    # no free allowance on this model, or not available to this key: try the next one
            return {"ok": False, "error": f"The test question failed: {msg}"[:300]}
        save({"provider": provider, "key": key, "model": model, "enabled": True, "models": models[:60]})
        return {"ok": True, "provider": PROVIDERS[provider]["label"], "model": model, "seconds": round(time.time() - t0, 2),
                "reply": text.strip()[:60], "skipped": tried}
    return {"ok": False, "error": ("None of the models on this key has free allowance left today. Tried: " + ", ".join(tried)
                                   + (". Groq usually has more free room: try a Groq key." if provider == "gemini" else ""))[:400]}


def models_to_try(cfg: dict) -> list[str]:
    """The chosen model first, then the others on the key that can read documents: each has its own
    per-minute allowance, so a question that hits one model's limit can go to the next."""
    rest = [m for m in _candidates(cfg.get("provider", ""), cfg.get("models") or []) if m != cfg.get("model")]
    return [cfg["model"]] + rest[:3]


def wait_hint(msg: str) -> float | None:
    """Seconds until the limit resets, from Groq's 'Please try again in 6.5s' (or 1m2s) message."""
    import re
    m = re.search(r"try again in (?:(\d+)m)?([\d.]+)s", msg or "")
    if not m:
        return None
    return float(m.group(1) or 0) * 60 + float(m.group(2))


def set_enabled(on: bool) -> dict:
    cfg = settings()
    if cfg.get("key"):
        cfg["enabled"] = bool(on)
        save(cfg)
    return public()


def forget() -> dict:
    save({"enabled": False})
    return public()


async def stream(provider: str, key: str, model: str, system: str, user: str):
    """Yield the answer as it is written (server-sent events from either provider)."""
    async with httpx.AsyncClient(timeout=httpx.Timeout(90, connect=10)) as c:
        if provider == "groq":
            body = {"model": model, "stream": True, "temperature": 0.2, "max_tokens": 1200,
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
            async with c.stream("POST", PROVIDERS["groq"]["base"] + "/chat/completions", json=body,
                                headers={"Authorization": f"Bearer {key}"}) as r:
                if r.status_code != 200:
                    raise RuntimeError(f"Groq {r.status_code}: {(await r.aread()).decode('utf-8', 'ignore')[:200]}")
                async for line in r.aiter_lines():
                    if not line.startswith("data:") or line.strip() == "data: [DONE]":
                        continue
                    piece = ((json.loads(line[5:]).get("choices") or [{}])[0].get("delta") or {}).get("content")
                    if piece:
                        yield piece
            return
        body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": [{"role": "user", "parts": [{"text": user}]}],
                "generationConfig": {"temperature": 0.2, "maxOutputTokens": 1200}}
        url = f"{PROVIDERS['gemini']['base']}/models/{model}:streamGenerateContent"
        async with c.stream("POST", url, params={"alt": "sse", "key": key}, json=body) as r:
            if r.status_code != 200:
                raise RuntimeError(f"Gemini {r.status_code}: {(await r.aread()).decode('utf-8', 'ignore')[:200]}")
            async for line in r.aiter_lines():
                if not line.startswith("data:"):
                    continue
                for cand in json.loads(line[5:]).get("candidates") or []:
                    for part in (cand.get("content") or {}).get("parts") or []:
                        if part.get("text"):
                            yield part["text"]
