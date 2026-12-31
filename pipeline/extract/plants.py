"""CPPA-G energy purchase data: one row per plant per month.

The workbooks change layout between years, so columns are found by
their header text rather than by position.
"""
from __future__ import annotations

import re
from pathlib import Path

import openpyxl

from pipeline.extract.ismo import MON

FUELS = {"hydel": "hydel", "coal-local": "coal_local", "coal local": "coal_local",
         "coal-imported": "coal_imported", "coal imported": "coal_imported", "coal": "coal",
         "gas": "gas", "rlng": "rlng", "rfo": "rfo", "hsd": "hsd", "nuclear": "nuclear",
         "nucl.": "nuclear", "import": "import_iran", "wind": "wind", "solar": "solar",
         "bagasse": "bagasse", "mixed": "mixed", "rlng / hsd": "rlng", "rlng/hsd": "rlng",
         "gas/rlng": "rlng", "mixed fuel / miscellenous": "mixed", "f.o.": "rfo", "fo": "rfo",
         "wind power": "wind", "import from iran": "import_iran", "import iran": "import_iran"}

COLS = {
    "capacity_mw": r"capacity",
    "energy_kwh": r"energy\s*(units\s*)?\(?\s*kwh",
    "fuel_rs": r"^\s*fuel\s*charges",
    "vom_rs": r"^\s*vo\s*&\s*m\s*charges",
    "plant_factor": r"plant\s*factor",
    "heat_rate": r"heat\s*rate",
}


def _month(ws) -> str | None:
    for row in ws.iter_rows(min_row=1, max_row=8, values_only=True):
        for c in row:
            m = re.search(r"month\s+of\s+([a-z]+)\s+(20\d\d)", str(c or ""), re.I)
            if m and m.group(1)[:3].lower() in MON:
                return f"{m.group(2)}-{MON[m.group(1)[:3].lower()]:02d}"
    m = re.search(r"([a-z]{3})\w*[\s\-]*(\d{2,4})", ws.title, re.I)
    if m and m.group(1).lower() in MON:
        y = int(m.group(2)); y += 2000 if y < 100 else 0
        return f"{y}-{MON[m.group(1).lower()]:02d}"
    return None


def read_workbook(path: Path) -> list[dict]:
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    out = []
    for ws in wb.worksheets:
        month = _month(ws)
        if not month:
            continue
        rows = list(ws.iter_rows(values_only=True))
        hdr_i = next((i for i, r in enumerate(rows[:15])
                      if any(re.search(COLS["energy_kwh"], str(c or ""), re.I) for c in r)), None)
        if hdr_i is None:
            continue
        hdr = [re.sub(r"\s+", " ", str(c or "")).strip() for c in rows[hdr_i]]
        col = {}
        for k, pat in COLS.items():
            col[k] = next((j for j, h in enumerate(hdr) if re.search(pat, h, re.I)), None)
        fuel_j = next((j for j, h in enumerate(hdr) if re.match(r"fuel(\s*type)?$", h, re.I)), None)
        name_j = next((j for j, h in enumerate(hdr) if re.search(r"power\s*producer", h, re.I)), None)
        site_j = next((j for j, h in enumerate(hdr) if h.lower() == "site"), None)
        if None in (fuel_j, name_j, col["energy_kwh"], col["capacity_mw"]):
            continue
        last_name = ""
        for r in rows[hdr_i + 1:]:
            if len(r) <= max(fuel_j, col["energy_kwh"]):
                continue
            fuel = re.sub(r"\s*-\s*", "-", str(r[fuel_j] or "").strip().lower())
            cap = r[col["capacity_mw"]]
            if site_j is not None:      # newer layout: producer + site
                name = " ".join(str(r[j]).strip() for j in (name_j, site_j)
                                if r[j] not in (None, "", " "))
            else:                       # older layout: the name sits between serial and fuel
                cells = [str(c).strip() for c in r[name_j:fuel_j] if isinstance(c, str)]
                cells = [c for c in cells if not re.fullmatch(r"[ivxlcdm]+\.?|\d+\.?", c, re.I)]
                name = max(cells, key=len) if cells else ""
            if "total" in name.lower():
                last_name = ""
                continue
            if fuel not in FUELS:
                continue
            if not isinstance(cap, (int, float)):
                # extra fuel line of the plant above: its capacity is already counted
                if not last_name or name:
                    continue
                name, cap = last_name, None
            last_name = name
            if not name:
                continue
            rec = dict(month=month, plant=re.sub(r"\s+", " ", name), fuel=FUELS[fuel],
                       source_file=path.name, sheet=ws.title)
            for k, j in col.items():
                v = r[j] if j is not None and j < len(r) else None
                rec[k] = float(v) if isinstance(v, (int, float)) else None
            out.append(rec)
    return out


RATE_ROWS = {
    r"energy\s*sold": "energy_sold_kwh",
    r"avg\.?\s*rate": "avg_rate_rs_kwh",
    r"reference\.?\s*rate": "reference_fuel_rate_rs_kwh",
    r"fca\s*rate": "fca_rs_kwh",
    r"cost\s*not\s*charg": "cost_not_chargeable_rs",
    r"epp\s*\(?\s*charg": "epp_chargeable_rs",
}


def read_summary(path: Path) -> tuple[list[dict], list[dict]]:
    """Per-fuel monthly totals and the sheet's rate rows (CPPA-G's own summary)."""
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    fuels_out, rates_out = [], []
    for ws in wb.worksheets:
        month = _month(ws)
        if not month:
            continue
        rows = list(ws.iter_rows(values_only=True))
        hdr_i = next((i for i, r in enumerate(rows[:15])
                      if any(re.search(COLS["energy_kwh"], str(c or ""), re.I) for c in r)), None)
        if hdr_i is None:
            continue
        hdr = [re.sub(r"\s+", " ", str(c or "")).strip() for c in rows[hdr_i]]
        e_j = next(j for j, h in enumerate(hdr) if re.search(COLS["energy_kwh"], h, re.I))
        f_j = next((j for j, h in enumerate(hdr) if re.search(COLS["fuel_rs"], h, re.I)), e_j + 1)
        v_j = next((j for j, h in enumerate(hdr) if re.search(COLS["vom_rs"], h, re.I)), f_j + 1)
        tf_j = next((j for j, h in enumerate(hdr) if re.search(r"total\s*fuel\s*cost", h, re.I)), None)
        gt = next((i for i in range(len(rows) - 1, hdr_i, -1)
                   if any(re.search(r"(grand\s*)?totals?\s*for\s*the\s*month", str(c or ""), re.I) for c in rows[i])), None)
        if gt is None:
            continue
        i = gt - 1
        block = []
        while i > hdr_i:
            r = rows[i]
            labels = [re.sub(r"\s*-\s*", "-", str(c).strip().lower()) for c in r[:7] if isinstance(c, str) and c.strip()]
            if not labels and not block:
                i -= 1
                continue
            fuel = next((FUELS[l] for l in labels if l in FUELS), None)
            if fuel is None or any("total" in l for l in labels):
                break
            num = lambda j: float(r[j]) if j is not None and j < len(r) and isinstance(r[j], (int, float)) else None
            block.append(dict(month=month, fuel=fuel, energy_kwh=num(e_j), fuel_rs=num(f_j), vom_rs=num(v_j),
                              total_fuel_rs=num(tf_j), source_file=path.name, sheet=ws.title))
            i -= 1
        fuels_out.extend(reversed(block))
        rate = dict(month=month, source_file=path.name, sheet=ws.title)
        for r in rows[gt:gt + 25]:
            lab = " ".join(str(c) for c in r[:7] if isinstance(c, str))
            for pat, key in RATE_ROWS.items():
                if re.search(pat, lab, re.I) and key not in rate:
                    nums = [c for c in r if isinstance(c, (int, float))]
                    if nums:
                        rate[key] = float(nums[-1] if key in ("avg_rate_rs_kwh", "epp_chargeable_rs", "cost_not_chargeable_rs") else nums[0])
        grand = rows[gt]
        g = [c for c in grand if isinstance(c, (int, float))]
        rate["grand_total_kwh"] = float(g[0]) if g else None
        rates_out.append(rate)
    return fuels_out, rates_out
