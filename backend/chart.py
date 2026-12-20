"""Price charts as pictures, for Telegram: close with 50- and 200-day averages, volume underneath, the 52-week high and
low marked. Drawn with Pillow, so nothing extra to install."""
import io
from datetime import datetime

from PIL import Image, ImageDraw, ImageFont

W, H = 1200, 720
BG, GRID, TXT, DIM = (11, 13, 17), (38, 42, 50), (230, 232, 236), (140, 146, 158)
UP, DN, ORANGE, BLUE, PURPLE = (38, 166, 91), (220, 64, 64), (245, 166, 35), (90, 160, 255), (190, 120, 255)


def _font(size: int, bold: bool = False):
    for name in (("consolab.ttf", "arialbd.ttf") if bold else ("consola.ttf", "arial.ttf")):
        try:
            return ImageFont.truetype(f"C:/Windows/Fonts/{name}", size)
        except Exception:
            continue
    return ImageFont.load_default()


def _num(v: float) -> str:
    return f"{v:,.0f}" if v >= 1000 else f"{v:,.1f}" if v >= 100 else f"{v:,.2f}"


def draw(symbol: str, name: str, hist: dict, rng: str) -> bytes:
    bars = hist["bars"]
    closes = [b["close"] for b in bars]
    vols = [b.get("volume") or 0 for b in bars]
    s50 = {p["time"]: p["value"] for p in hist.get("sma50", [])}
    s200 = {p["time"]: p["value"] for p in hist.get("sma200", [])}
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    L, R, T, B = 20, W - 110, 92, H - 170            # price panel
    VT, VB = H - 150, H - 46                         # volume panel
    lo = min(closes + [v for v in s50.values()] + [v for v in s200.values()] or closes)
    hi = max(closes + [v for v in s50.values()] + [v for v in s200.values()] or closes)
    pad = (hi - lo) * 0.06 or hi * 0.02
    lo, hi = lo - pad, hi + pad
    n = len(bars)
    x = lambda i: L + (R - L) * (i / max(1, n - 1))
    y = lambda v: B - (B - T) * ((v - lo) / (hi - lo))
    # grid and price axis
    for k in range(6):
        v = lo + (hi - lo) * k / 5
        d.line([(L, y(v)), (R, y(v))], fill=GRID)
        d.text((R + 8, y(v) - 9), _num(v), font=_font(16), fill=DIM)
    # month / year ticks
    last_lab = None
    for i, b in enumerate(bars):
        t = str(b["time"])[:10]
        lab = t[:7] if n > 260 * 2 else t[:7]
        key = t[:4] if n > 260 * 2 else t[:7]
        if key != last_lab and (i == 0 or i - (getattr(draw, "_li", -99)) > n / 9):
            draw._li = i
            d.line([(x(i), T), (x(i), VB)], fill=GRID)
            try:
                txt = datetime.strptime(t, "%Y-%m-%d").strftime("%Y" if n > 520 else "%b %y")
            except ValueError:
                txt = lab
            d.text((x(i) + 4, VB + 6), txt, font=_font(15), fill=DIM)
        last_lab = key
    draw._li = -99
    # averages, then price on top
    for series, col in ((s200, PURPLE), (s50, BLUE)):
        pts = [(x(i), y(series[b["time"]])) for i, b in enumerate(bars) if b["time"] in series]
        if len(pts) > 1:
            d.line(pts, fill=col, width=2)
    first, last = closes[0], closes[-1]
    col = UP if last >= first else DN
    d.line([(x(i), y(c)) for i, c in enumerate(closes)], fill=col, width=3)
    # 52-week high and low over the last 250 sessions
    tail = closes[-250:]
    for v, lab, c in ((max(tail), "52W high", UP), (min(tail), "52W low", DN)):
        for xx in range(L, R, 14):
            d.line([(xx, y(v)), (xx + 7, y(v))], fill=c, width=1)
        d.text((L + 6, y(v) - (20 if lab.endswith("high") else -4)), f"{lab} {_num(v)}", font=_font(15), fill=c)
    # last price tag
    d.rectangle([R + 2, y(last) - 13, W - 4, y(last) + 13], fill=col)
    d.text((R + 8, y(last) - 10), _num(last), font=_font(17, True), fill=(255, 255, 255))
    # volume
    vmax = max(vols) or 1
    bw = max(1.0, (R - L) / max(1, n) - 1)
    for i, v in enumerate(vols):
        if v:
            c = UP if i == 0 or closes[i] >= closes[i - 1] else DN
            d.rectangle([x(i) - bw / 2, VB - (VB - VT) * v / vmax, x(i) + bw / 2, VB], fill=tuple(int(cc * 0.55) for cc in c))
    d.text((L, VT - 2), "Volume", font=_font(14), fill=DIM)
    # header
    chg = (last / first - 1) * 100
    d.text((L, 16), f"{symbol}", font=_font(30, True), fill=ORANGE)
    d.text((L + 18 * len(symbol) + 30, 24), name[:60], font=_font(18), fill=TXT)
    d.text((L, 56), f"Rs {_num(last)}   {'+' if chg >= 0 else ''}{chg:.1f}% over {rng}", font=_font(19, True), fill=col)
    d.text((R - 330, 60), "price", font=_font(16), fill=col)
    d.text((R - 270, 60), "50-day avg", font=_font(16), fill=BLUE)
    d.text((R - 150, 60), "200-day avg", font=_font(16), fill=PURPLE)
    d.text((W - 300, H - 24), f"India Terminal · {datetime.now():%d %b %Y %H:%M}", font=_font(13), fill=DIM)
    out = io.BytesIO()
    im.save(out, "PNG", optimize=True)
    return out.getvalue()


async def png(symbol: str, rng: str = "1Y") -> tuple[bytes, str]:
    from . import universe, yahoo
    rng = rng.upper() if rng.upper() in ("3M", "6M", "1Y", "2Y", "3Y", "5Y", "YTD") else "1Y"
    hist = await yahoo.history(symbol.upper(), rng)
    name = dict(universe.master).get(symbol.upper(), symbol.upper())
    import asyncio
    data = await asyncio.to_thread(draw, symbol.upper(), name, hist, rng)
    closes = [b["close"] for b in hist["bars"]]
    cap = f"{symbol.upper()} {rng}: Rs {_num(closes[-1])} ({(closes[-1] / closes[0] - 1) * 100:+.1f}%)"
    if hist.get("sma200"):
        cap += f", {'above' if closes[-1] > hist['sma200'][-1]['value'] else 'below'} its 200-day average"
    return data, cap
