"""PDF text extraction, run in a separate process so a big PDF never stalls the server.

Pages with no text layer (scanned images) are read with OCR: rendered with pdfium, recognised with
RapidOCR, sideways pages turned upright, and the boxes rebuilt into table rows ("label | n | n | n").
OCR is slow on a CPU, so it stops once the profit-and-loss pages have been found.
"""
import io
import re
import time

OCR_MAX_PAGES = 14          # never OCR more than this many pages of one document
OCR_SECONDS = 300           # nor for longer than this
OCR_SCALE = 1.4             # render resolution (72 dpi x scale)
PNL = re.compile(r"revenue\s*from\s*operations|total\s*income|interest\s*earned", re.I)
PROFIT = re.compile(r"profit|loss", re.I)
_engine = None


def _ocr():
    global _engine
    if _engine is None:
        from rapidocr_onnxruntime import RapidOCR
        _engine = RapidOCR()
    return _engine


def _rows(res) -> list[str]:
    """Group OCR boxes that sit on one line and read them left to right."""
    rows = []
    for box, text, _conf in sorted(res or [], key=lambda r: (r[0][0][1] + r[0][2][1]) / 2):
        y = (box[0][1] + box[2][1]) / 2
        h = abs(box[2][1] - box[0][1])
        if rows and abs(rows[-1][0] - y) < max(6, h * 0.6):
            rows[-1][1].append((box[0][0], text))
        else:
            rows.append([y, [(box[0][0], text)]])
    return [" | ".join(t for _, t in sorted(r[1])) for r in rows]


def _labels_on_right(rows: list[str]) -> bool:
    """In an upright table the row label comes before its numbers; upside down it comes after."""
    left = right = 0
    for r in rows:
        cells = [c.strip() for c in r.split(" | ")]
        if len(cells) < 3:
            continue
        wordy = [len(re.findall(r"[A-Za-z]{3,}", c)) >= 2 for c in cells]
        if wordy[0] and not wordy[-1]:
            left += 1
        elif wordy[-1] and not wordy[0]:
            right += 1
    return right > left * 1.5 and right >= 4


def _ocr_page(page) -> str:
    import numpy as np
    img = page.render(scale=OCR_SCALE).to_numpy()
    if img.shape[-1] == 4:
        img = img[:, :, :3]
    res, _ = _ocr()(img)
    res = res or []
    tall = sum(1 for b, t, _c in res if len(t) > 3 and abs(b[2][1] - b[0][1]) > 1.5 * abs(b[2][0] - b[0][0]))
    if res and tall > len(res) * 0.5:                    # the page was scanned sideways
        best = None
        for k in (3, 1):
            r2, _ = _ocr()(np.ascontiguousarray(np.rot90(img, k)))
            rows = _rows(r2)
            if best is None or not _labels_on_right(rows):
                best = rows
            if not _labels_on_right(rows):
                break
        return "\n".join(best or [])
    rows = _rows(res)
    if _labels_on_right(rows):                           # scanned upside down
        r2, _ = _ocr()(np.ascontiguousarray(np.rot90(img, 2)))
        rows = _rows(r2)
    return "\n".join(rows)


def pages(data: bytes, limit: int = 900, ocr: bool = True) -> list[str]:
    import logging
    from pypdf import PdfReader
    logging.getLogger("pypdf").setLevel(logging.ERROR)       # font warnings would flood the server log
    reader = PdfReader(io.BytesIO(data))
    out = []
    for page in reader.pages[:limit]:
        try:
            out.append(re.sub(r"[ \t]+", " ", page.extract_text() or ""))
        except Exception:
            out.append("")
    blank = [i for i, t in enumerate(out) if len(t.strip()) < 200]
    if not ocr or not blank or len(blank) < max(1, len(out) * 0.3):
        return out                                       # a text PDF (a stray blank page is not worth OCR)
    try:
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(data)
    except Exception:
        return out
    t0, done, found, after = time.time(), 0, 0, 0
    for i in blank:
        if done >= OCR_MAX_PAGES or time.time() - t0 > OCR_SECONDS or i >= len(pdf):
            break
        try:
            text = _ocr_page(pdf[i])
        except Exception:
            continue
        done += 1
        if len(text) > len(out[i]):
            out[i] = "(scanned page, read by OCR)\n" + text
        if PNL.search(text) and PROFIT.search(text):
            found += 1
        elif found:
            after += 1
        if found >= 2 and after >= 1 or found and after >= 4:    # results tables found, plus the notes after them
            break
    return out


def watch_parent() -> None:
    """Pool initializer: exit as soon as the server process is gone, so a stray worker never blocks a restart."""
    import multiprocessing
    import os
    import threading

    parent = multiprocessing.parent_process()

    def loop():
        while True:
            time.sleep(2)
            if parent is None or not parent.is_alive():
                os._exit(0)

    threading.Thread(target=loop, daemon=True).start()
