"""Monthly fuel charges adjustment (FCA): source-wise generation and fuel cost.

Reads the Annex-II tables of NEPRA's monthly FCA decisions for the
ex-WAPDA distribution companies. One row per (document, month, source,
basis) where basis is 'actual' or 'reference'.
"""
from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, asdict
from pathlib import Path

MONTHS = ["january", "february", "march", "april", "may", "june", "july",
          "august", "september", "october", "november", "december"]
MON3 = {m[:3]: i + 1 for i, m in enumerate(MONTHS)}

# Row label -> canonical source. Order matters: first match wins.
SOURCES = [
    (r"^hyd[eo]l", "hydel"),
    (r"^coal\s*-?\s*local", "coal_local"),
    (r"^coal\s*-?\s*imp", "coal_imported"),
    (r"^coal", "coal"),
    (r"^(hsd|high speed)", "hsd"),
    (r"^(rfo|f\.?\s*o\.?|furnace)", "rfo"),
    (r"^gas\s*/\s*r\s*[li1]\s*n\s*g", "gas_rlng"),
    (r"^gas\b", "gas"),
    (r"^(r\s*[li1]\s*n\s*g|ring)\b", "rlng"),
    (r"^nucl", "nuclear"),
    (r"^imp\w*\s*(from\s*)?iran", "import_iran"),
    (r"^mix", "mixed"),
    (r"^wind", "wind"),
    (r"^bag+as+e", "bagasse"),
    (r"^solar", "solar"),
    (r"^total", "total"),
    (r"^transmission\s*loss", "transmission_losses"),
    (r"^sale\s*to\s*ipp", "sale_to_ipps"),
    (r"^net\s*deliver", "net_delivered"),
    (r"^net\s*total", "net_total"),
    (r"^grand\s*total", "grand_total"),
]
NUM = re.compile(r"\(?-?[\d][\d,]*\.?\d*\)?%?|(?<!\w)-(?!\w)")


@dataclass
class Row:
    file: str
    page: int
    period: str          # YYYY-MM
    source: str
    basis: str           # actual | reference
    gwh: float | None
    share_pct: float | None
    cost_mln_rs: float | None
    rate_rs_kwh: float | None
    method: str          # text | ocr


def _num(tok: str) -> float | None:
    if tok == "-":
        return 0.0
    neg = tok.startswith("(") or tok.startswith("-")
    t = tok.strip("()%-").replace(",", "")
    if not t or t == ".":
        return None
    try:
        v = float(t)
    except ValueError:
        return None
    return -v if neg else v


def _clean(line: str) -> str:
    # common OCR confusions inside numbers; 5.736.21 is 5,736.21
    line = re.sub(r"(\d)\.(\d{3})\.(\d{1,2})\b", r"\1,\2.\3", line)
    return re.sub(r"(?<=[\d.])[Ss](?=\d)", "5", re.sub(r"(?<=[\d.])[Oo](?=\d)", "0", line))


def _label(line: str) -> tuple[str | None, str]:
    s = re.sub(r"(?i)\bhyde[!|1I]", "Hydel", line)
    s = re.sub(r"(?i)\bgas\s*[!|/]\s*", "Gas/", s)
    s = re.sub(r"[|{}\[\]_;:!—–~$£]", " ", s).strip()
    if re.match(r"[A-Za-z]", s) and not re.search(r"[A-Za-z]{2,}\s{2,}", s):
        m0 = re.match(r"([A-Za-z][A-Za-z.\s/\-]*?)\s+(?=[\d(\-])", s)
        if m0:
            s = m0.group(1) + "   " + s[m0.end():]
    m = re.match(r"([A-Za-z][A-Za-z.\s/\-]*?)\s{2,}|([A-Za-z][A-Za-z.\s/\-]*)$", s)
    lab = (m.group(1) or m.group(2) or "") if m else ""
    rest = s[len(lab):] if m else s
    low = lab.lower().strip()
    import difflib
    first = low.split()[0] if low.split() else ""
    if difflib.get_close_matches(first, ["hydel", "hydro"], n=1, cutoff=0.6) and not first.startswith("hyb"):
        low = "hydel" + low[len(first):]
    for pat, key in SOURCES:
        if re.match(pat, low):
            return key, rest
    return None, rest


def _pairs_pct(rest: str) -> list[tuple[float | None, float | None]]:
    """Pair each percentage with the value just before it."""
    toks = NUM.findall(_clean(rest))
    out, pending = [], None
    for t in toks:
        if t.endswith("%"):
            out.append((pending, _num(t)))
            pending = None
        else:
            pending = _num(t)
    if pending is not None:
        out.append((pending, None))      # trailing value whose % was lost
    return out


def _period(text: str) -> str | None:
    head = text[:6000]
    m = re.search(r"month\s+of\s+(%s)[,\s]*(20\d\d)" % "|".join(MONTHS), head, re.I)
    if not m:
        m = re.search(r"\b(%s)[\s,\-]*(20\d\d)\b" % "|".join(MONTHS), head, re.I)
    if not m:
        return None
    return f"{m.group(2)}-{MONTHS.index(m.group(1).lower()) + 1:02d}"


def _fuzzy_period(hdr: str) -> str | None:
    """Last 'MONTH YYYY' in a heading, tolerating OCR damage (MARCII 2020)."""
    import difflib
    found = None
    for w, y in re.findall(r"([A-Za-z][A-Za-z ]{2,10}?)\s*[,.]?\s*(20[0-3]\d)", hdr):
        w = w.replace(" ", "").lower()
        m = difflib.get_close_matches(w, MONTHS, n=1, cutoff=0.6)
        if m:
            found = f"{y}-{MONTHS.index(m[0]) + 1:02d}"
    return found


def parse_text(text: str, file: str, method: str, page_of=None) -> list[Row]:
    lines = text.splitlines()
    rows: list[Row] = []
    gen_at = [i for i, l in enumerate(lines) if re.search(r"source\s*wise\s*gen\w*", l, re.I)]
    for g in gen_at:
        hdr = " ".join(lines[g:g + 4])
        m = re.search(r"(%s)[\s,\-]*(20\d\d)" % "|".join(MONTHS), hdr, re.I)
        # the actual month is the last month named in the header
        ms = re.findall(r"(%s)[\s,\-]*(20\d\d)" % "|".join(MONTHS), hdr, re.I)
        period = (f"{ms[-1][1]}-{MONTHS.index(ms[-1][0].lower()) + 1:02d}" if ms
                  else (_fuzzy_period(hdr) if method == "ocr" else None) or _period(text))
        if not period:
            continue
        gen: dict[str, tuple] = {}
        j = g + 1
        while j < len(lines) and j < g + 45:
            if re.search(r"source\s*wise\s*fuel", lines[j], re.I):
                break                      # the cost table starts: generation block is over
            key, rest = _label(lines[j])
            if key:
                p = _pairs_pct(rest)
                if p and key not in gen:
                    gen[key] = (p[-1], p[-2] if len(p) >= 2 else (None, None))
                if key == "net_delivered":
                    break
            j += 1
        if "total" not in gen:
            continue
        # cost block follows
        cost: dict[str, list[float]] = {}
        c0 = next((k for k in range(j, min(j + 30, len(lines)))
                   if re.search(r"source\s*wise\s*fuel\s*\w*", lines[k], re.I)), None)
        if c0 is not None:
            for k in range(c0 + 1, min(c0 + 40, len(lines))):
                key, rest = _label(lines[k])
                if key and key not in cost:
                    vals = [_num(t) for t in NUM.findall(_clean(rest)) if not t.endswith("%")]
                    cost[key] = [v for v in vals if v is not None]
                if key == "net_total":
                    break
        page = page_of(g) if page_of else 0
        net = cost.get("net_total", [])
        if len(net) >= 4:
            # ... [reference cost, reference rate, actual cost, actual rate]
            rows.append(Row(file, page, period, "net_total", "actual", None, None, net[-2], net[-1], method))
            rows.append(Row(file, page, period, "net_total", "reference", None, None, net[-4], net[-3], method))
        for key, (act, ref) in gen.items():
            for basis, (gwh, pct) in (("actual", act), ("reference", ref)):
                cm = rt = None
                vals = cost.get(key, [])
                pos = {"actual": (-2, -1), "reference": (-4, -3)}[basis]
                if len(vals) >= -pos[0]:
                    cm, rt = vals[pos[0]], vals[pos[1]]
                    # accept only if the pair is internally consistent
                    if not (gwh and cm and rt) or abs(cm / gwh - rt) > max(0.05, 0.03 * abs(rt)):
                        cm = rt = None
                rows.append(Row(file, page, period, key, basis, gwh, pct, cm, rt, method))
    return rows


MIX_LABELS = r"(Hyd[eo]l|Coal\s*-?\s*Local|Coal\s*-?\s*Imported|HSD|F\.?\s*O\.?|RFO|Gas|R\s*[LI1]\s*NG|RING|Nuclear|Import\s*from\s*Iran|Wind\s*Power|Wind|Solar|Bagasse|Baggasse|Mixed|Total)"


def parse_mix(text: str, file: str, method: str, page_of=None) -> list[Row]:
    """Newer layout (2024 onward): reference | actual side by side, bkWh + % + Rs/kWh."""
    lines = text.splitlines()
    starts = [i for i, l in enumerate(lines) if re.search(r"energy\s*\(?\s*[bh]\s*kwh", l, re.I)]
    rows: list[Row] = []
    for s in starts:
        period = _period(text)
        hdr = " ".join(lines[max(0, s - 8):s])
        m = re.search(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*[\s\-]*'?(\d{2,4})\b", hdr, re.I)
        if m:
            yr = int(m.group(2)) + (2000 if len(m.group(2)) == 2 else 0)
            period = f"{yr}-{MON3[m.group(1).lower()[:3]]:02d}"
        if not period:
            continue
        got = 0
        for j in range(s + 1, min(s + 40, len(lines))):
            l = _clean(lines[j])
            hits = list(re.finditer(MIX_LABELS, l, re.I))
            if len(hits) < 2:
                if got and re.match(r"\s*total", l, re.I) is None and not l.strip():
                    continue
                continue
            halves = [l[hits[0].start():hits[1].start()], l[hits[1].start():]]
            for basis, half in zip(("reference", "actual"), halves):
                key, rest = _label(half)
                if key is None:
                    lab = re.match(MIX_LABELS, half.strip(), re.I).group(0).lower()
                    key = ("wind" if lab.startswith("wind") else "rfo" if lab.startswith("f") else
                           "import_iran" if lab.startswith("import") else None)
                    rest = half.strip()[len(lab):]
                if key is None:
                    continue
                toks = NUM.findall(rest)
                vals, pct, rate = [], None, None
                for t in toks:
                    if t.endswith("%"):
                        pct = _num(t)
                    elif pct is None:
                        vals.append(_num(t))
                    else:
                        rate = _num(t)
                bkwh = vals[0] if vals else (0.0 if pct == 0 else None)
                gwh = None if bkwh is None else round(bkwh * 1000, 3)
                cost = None if (gwh is None or rate is None) else round(gwh * rate, 3)
                rows.append(Row(file, page_of(j) if page_of else 0, period, key, basis,
                                gwh, pct, cost, rate, method + "_bkwh"))
            got += 1
            if re.match(r"\s*total", l.strip(), re.I):
                break
        if got >= 8:
            return rows
        rows = []
    return rows


def pdf_text(path: Path) -> tuple[str, list[int]]:
    """Layout text plus the line number where each page starts."""
    out = subprocess.run(["pdftotext", "-layout", str(path), "-"],
                         capture_output=True, timeout=300).stdout.decode("utf8", "ignore")
    pages, starts, n = out.split("\f"), [], 0
    for p in pages:
        starts.append(n)
        n += p.count("\n")
    return out.replace("\f", "\n"), starts


def ocr_text(path: Path, workdir: Path) -> tuple[str, list[int]]:
    import hashlib, json
    cache = workdir.parent / "_text" / (hashlib.sha1(str(path).encode()).hexdigest() + ".json")
    if cache.exists():
        t, st = json.load(open(cache))
        return t, st
    workdir.mkdir(parents=True, exist_ok=True)
    for f in workdir.glob("*"):
        f.unlink()
    subprocess.run(["pdftoppm", "-r", "300", "-gray", "-png", str(path), str(workdir / "p")],
                   check=True, timeout=900)
    text, starts, n = [], [], 0
    for img in sorted(workdir.glob("p-*.png")):
        t = subprocess.run(["tesseract", str(img), "-", "--psm", "6"],
                           capture_output=True, timeout=300).stdout.decode("utf8", "ignore")
        starts.append(n)
        n += t.count("\n") + 1
        text.append(t)
    cache.parent.mkdir(parents=True, exist_ok=True)
    json.dump(["\n".join(text), starts], open(cache, "w"))
    return "\n".join(text), starts


def extract(path: Path, ocr_dir: Path | None = None) -> list[Row]:
    text, starts = pdf_text(path)
    page_of = lambda line: max(i for i, s in enumerate(starts) if s <= line) + 1
    rows = parse_text(text, path.name, "text", page_of) or parse_mix(text, path.name, "text", page_of)
    if not rows and ocr_dir is not None:
        text, starts = ocr_text(path, ocr_dir)
        page_of = lambda line: max(i for i, s in enumerate(starts) if s <= line) + 1
        rows = parse_text(text, path.name, "ocr", page_of) or parse_mix(text, path.name, "ocr", page_of)
    return rows


def as_dicts(rows: list[Row]) -> list[dict]:
    return [asdict(r) for r in rows]
