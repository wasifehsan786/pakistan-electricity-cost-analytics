"""NEPRA State of Industry: DISCO losses vs allowed, and billing recovery.

Each report carries a five-year window, so several reports overlap. Every
value keeps the report year it came from; the newest report wins later.
"""
from __future__ import annotations

import difflib
import re
import subprocess
from pathlib import Path

DISCOS = ["PESCO", "TESCO", "IESCO", "GEPCO", "LESCO", "FESCO", "MEPCO", "HESCO",
          "SEPCO", "QESCO", "KE", "Total"]
FY = re.compile(r"(?:FY\s*)?(20\d\d)\s*-\s*(\d{2})\b")
NUM = re.compile(r"\(?-?\d[\d,]*(?:\s?\.\s?\d+)?\)?|--")


def _n(t: str) -> float | None:
    if t == "--":
        return None
    neg = t.startswith("(") or t.startswith("-")
    t = t.strip("()-").replace(",", "").replace(" ", "")
    try:
        v = float(t)
    except ValueError:
        return None
    return -v if neg else v


def _disco(text: str) -> str | None:
    for w in re.findall(r"[!|A-Z][A-Za-z!|]{1,5}", text):
        w = w.replace("!", "I").replace("|", "I").upper()
        if w in ("KE", "TOTAL"):
            return "KE" if w == "KE" else "Total"
        m = difflib.get_close_matches(w, DISCOS[:10], n=1, cutoff=0.8)
        if m and len(w) == 5:
            return m[0]
    return None


def text_of(pdf: Path) -> str:
    return subprocess.run(["pdftotext", "-layout", str(pdf), "-"], capture_output=True,
                          timeout=600).stdout.decode("utf8", "ignore")


def losses(text: str, report: str) -> list[dict]:
    lines = text.splitlines()
    out = []
    for i, l in enumerate(lines):
        if not (re.search(r"\bDISCO\b", l) and re.search(r"description", l, re.I)):
            continue
        fys = [f"{a}-{b}" for a, b in FY.findall(l)]
        if len(fys) < 3:
            continue
        block, j = None, i + 1
        blocks = []
        while j < len(lines) and j < i + 140:
            s = re.sub(r"(\d)\s+([,.]\s?\d)", r"\1\2", lines[j])      # "63 ,939" -> "63,939"
            if re.search(r"\bDISCO\b.*description", s, re.I) and j > i + 1:
                break
            if re.search(r"source\s*:", s, re.I):
                break
            nums = [_n(t) for t in NUM.findall(s.split(")", 1)[-1] if "(%)" in s else s)]
            if re.search(r"actual\s*\(\s*%", s, re.I):
                block = dict(actual=nums[-len(fys):], allowed=None, impact=None, disco=_disco(s))
                blocks.append(block)
            elif block and re.search(r"allowed\s*\(\s*%", s, re.I):
                block["allowed"] = nums[-len(fys):]
                block["disco"] = block["disco"] or _disco(s)
            elif block:
                d = _disco(s) if not re.search(r"impact|target|units|lost", s, re.I) else None
                if d and not block["disco"]:
                    block["disco"] = d
                if block["allowed"] is not None and block["impact"] is None and len(nums) >= len(fys) - 1 \
                        and not re.search(r"[a-z]{4}", s.replace("lost beyond target", ""), re.I):
                    # impacts are whole Rs million: "52.409" is 52,409 with a dot for the comma
                    toks = [t for t in NUM.findall(s)][-len(fys):]
                    vals = [(_n(t.replace(".", "")) if re.fullmatch(r"\(?-?\d{1,3}\.\d{3}\)?", t) else _n(t)) for t in toks]
                    block["impact"] = [None] * (len(fys) - len(vals)) + vals
            j += 1
        for b in blocks:
            if not b["disco"] or not b["actual"] or len(b["actual"]) != len(fys):
                continue
            for k, fy in enumerate(fys):
                out.append(dict(report=report, disco=b["disco"], fiscal_year=fy,
                                loss_actual_pct=b["actual"][k],
                                loss_allowed_pct=(b["allowed"] or [None] * len(fys))[k]
                                if b["allowed"] and len(b["allowed"]) == len(fys) else None,
                                excess_loss_cost_mln_rs=(b["impact"][k] if b["impact"] else None)))
    return out


def recovery(text: str, report: str) -> list[dict]:
    """Billing and collection table: FY, billed (govt, private, total), collected (same), %."""
    lines = text.splitlines()
    out = []
    for i, l in enumerate(lines):
        if not re.search(r"billing,\s*collection.*recovery", l, re.I) or re.search(r"\.{4}|\s\d{2,3}\s*$", l):
            continue
        rows, j = [], i + 1
        while j < len(lines) and j < i + 120:
            s = lines[j]
            if re.search(r"source\s*:|state of the industry", s, re.I) and rows:
                break
            m = FY.search(s)
            if m:
                tail = s[m.end():]
                nums = [_n(t) for t in NUM.findall(tail)]
                nums = [v for v in nums if v is not None]
                if len(nums) >= 9:
                    rows.append((f"{m.group(1)}-{m.group(2)}", nums[-9:], _disco(s[:m.start()]), j))
            j += 1
        # group into DISCO blocks: the fiscal-year sequence restarts at each block
        blocks, cur = [], []
        for r in rows:
            if cur and r[0] <= cur[-1][0]:
                blocks.append(cur)
                cur = []
            cur.append(r)
        if cur:
            blocks.append(cur)
        for b in blocks:
            names = [r[2] for r in b if r[2]]
            if not names:
                continue
            for fy, v, _, _ in b:
                out.append(dict(report=report, disco=names[0], fiscal_year=fy,
                                billed_govt_mln=v[0], billed_private_mln=v[1], billed_total_mln=v[2],
                                collected_govt_mln=v[3], collected_private_mln=v[4],
                                collected_total_mln=v[5], recovery_pct=v[8]))
    return out


def units(text: str, report: str) -> list[dict]:
    """Units purchased, sold and lost per DISCO for the report's own fiscal year.

    Rows are accepted only when lost = purchased - sold (within 0.5%), which
    rejects lookalike tables. Loss % is recomputed from the units.
    """
    fy = f"{int(report) - 1}-{report[2:]}"
    if int(report) >= 2024:      # later reports: use losses(), this table moved
        return []
    best: dict[str, dict] = {}
    for line_no, s in enumerate(text.splitlines()):
        d = _disco(s[:40])
        if not d or d in ("Total", "KE"):
            continue
        nums = [v for v in (_n(t) for t in NUM.findall(s[s.upper().find(d.upper()[:3]) + 3:])) if v is not None]
        for k in range(len(nums) - 2):
            p, so, lo = nums[k:k + 3]
            if p > 500 and 0 < so < p and 0.005 * p < lo < 0.6 * p and abs((p - so) - lo) <= 0.005 * p:
                if d not in best:
                    best[d] = dict(report=report, disco=d, fiscal_year=fy, units_purchased_gwh=p,
                                   units_sold_gwh=so, units_lost_gwh=lo,
                                   loss_pct=round(100 * lo / p, 2), line=line_no)
                break
    # a real table lists most DISCOs close together
    rows = list(best.values())
    return rows if len(rows) >= 8 else []


CAP_FUELS = {"wapda hydel": "WAPDA hydel", "wapda hvdel": "WAPDA hydel", "thermal": "GENCO thermal",
             "coal": "Coal", "nuclear": "Nuclear", "ipp hydel": "IPP hydel", "ipp hvdel": "IPP hydel",
             "rfo": "RFO", "rlng/gas/hsd": "RLNG, gas & HSD", "rlng": "RLNG, gas & HSD",
             "baggasse": "Bagasse", "bagasse": "Bagasse", "wind": "Wind", "solar": "Solar",
             "import": "Import", "total": "Total"}


def _page_rows(page, tol=3.0):
    words = page.extract_words(keep_blank_chars=False, use_text_flow=False)
    rows: list[list[dict]] = []
    for w in sorted(words, key=lambda w: (round(w["top"]), w["x0"])):
        if rows and abs(rows[-1][0]["top"] - w["top"]) <= tol:
            rows[-1].append(w)
        else:
            rows.append([w])
    return [sorted(r, key=lambda w: w["x0"]) for r in rows]


def _cap_rows_from_lines(lines, fys, report):
    out = []
    for line in lines:
        m = re.match(r"\s*(?:\d{1,2}\s+)?([A-Za-z][A-Za-z/ ]+?)(?:\s*(?:\[\d\]|\*))?\s{2,}(.*)$", line)
        if not m:
            continue
        label = re.sub(r"\s+", " ", m.group(1).lower()).strip()
        key = next((v for k, v in CAP_FUELS.items() if label.startswith(k)), None)
        toks = [re.sub(r"^(\(?-?\d{1,3})\.(\d{3})\.(\d{2}\)?)$", r"\1,\2.\3", t) for t in m.group(2).split()]
        nums = [0.0 if t == "--" else _n(t) for t in toks if re.match(r"^(--|\(?-?[\d,]+\.?\d*\)?)$", t)]
        if key and len(nums) == 2 * len(fys) and None not in nums:
            for k, fy in enumerate(fys):
                out.append(dict(report=report, fiscal_year=fy, fuel_type=key,
                                capacity_mln_rs=nums[2 * k], energy_mln_rs=nums[2 * k + 1]))
    return out


def capacity_energy(pdf: Path, report: str) -> list[dict]:
    """Table 'Capacity and Energy Invoiced by Generators' (Rs million), by fuel type.

    Read with pdftotext page by page (handles rotated pages); pages whose rows
    pdftotext splits fall back to word coordinates (pdfplumber).
    """
    import pdfplumber
    pages = subprocess.run(["pdftotext", "-layout", str(pdf), "-"], capture_output=True,
                           timeout=600).stdout.decode("utf8", "ignore").split("\f")
    hits = [i for i, p in enumerate(pages) if re.search(r"capacity\s*and\s*energy\s*invoiced", p, re.I)
            and len(re.findall(r"\btable\s+\d+", p, re.I)) < 5]
    for pi in hits:
        text = pages[pi]
        fys = [f"{a}-{b}" for a, b in FY.findall(text)][:6]
        fys = list(dict.fromkeys(fys))
        if not 3 <= len(fys) <= 6:
            fys = [f"{int(report) - k - 1}-{str(int(report) - k)[2:]}" for k in range(5)][::-1]
        out = _cap_rows_from_lines(text.splitlines(), fys, report)
        if len({r["fuel_type"] for r in out}) >= 8:
            return out
        with pdfplumber.open(str(pdf)) as doc:
            lines = []
            for r in _page_rows(doc.pages[pi]):
                lab = [w["text"] for w in r if re.match(r"^[A-Za-z][A-Za-z/]*$", w["text"])]
                num = [w["text"] for w in r if re.match(r"^[\d,.\-()]+$", w["text"])]
                lines.append(" ".join(lab[:3]) + "   " + " ".join(num))
            out = _cap_rows_from_lines(lines, fys, report)
            if len({r["fuel_type"] for r in out}) >= 8:
                return out
    return []
