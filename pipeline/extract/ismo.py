"""ISMO market data: hourly marginal price and monthly hour-of-day profiles.

Inputs are the public workbooks listed on ismo.gov.pk/dashboard. A
manifest (category, title, url, local_path, sha256) maps each file to its
dashboard tab and title; the title names the month.
"""
from __future__ import annotations

import csv
import hashlib
import re
from collections import defaultdict
from pathlib import Path

import openpyxl

MON = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}

# sheet title (lower) -> (metric family, value unit)
SHEETS = {
    "marginal cost - demand": "system_demand_price",
    "percentage share of generation": "generation_by_type_a",
    "generation mix": "generation_by_type_b",
    "hourly generation profile": "generation_by_type_b",
    "fuel mix": "generation_by_type_a",
    "ke-demand": "ke_demand",
    "discos demand": "disco_demand",
    "disco consumption": "disco_consumption",
}
FUEL = {"baggasse": "bagasse", "bagasse": "bagasse", "coal": "coal", "hydro": "hydel",
        "hydel": "hydel", "nuclear": "nuclear", "solar": "solar", "wind": "wind",
        "gas": "gas", "rlng": "rlng", "rfo": "rfo", "hsd": "hsd", "furnace oil": "rfo",
        "import": "import_iran", "iran": "import_iran", "mixed": "mixed"}


def month_of(title: str, uploaded: str) -> str | None:
    t = title.lower()
    m = re.search(r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*\.?\s*[\-']?\s*(20\d\d|\d\d)\b", t)
    if not m:
        return None
    y = int(m.group(2))
    y += 2000 if y < 100 else 0
    return f"{y}-{MON[m.group(1)]:02d}"


def _hour(v) -> int | None:
    if isinstance(v, (int, float)):
        return int(v)
    m = re.search(r"(\d+)", str(v or ""))
    return int(m.group(1)) if m else None


def read_profiles(path: Path) -> dict[str, list[tuple]]:
    """sheet family -> list of (entity, hour, metric, value)."""
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    out: dict[str, list[tuple]] = {}
    for ws in wb.worksheets:
        fam = SHEETS.get(ws.title.strip().lower())
        if not fam:
            continue
        rows = [r for r in ws.iter_rows(values_only=True) if any(c is not None for c in r)]
        if len(rows) < 2:
            continue
        head = rows[0]
        recs = []
        if fam in ("system_demand_price", "ke_demand"):
            names = [str(h or "").strip().lower() for h in head]
            for r in rows[1:]:
                h = _hour(r[0])
                if h is None or not 0 <= h <= 23:
                    continue
                for c, n in enumerate(names[1:], start=1):
                    if c < len(r) and isinstance(r[c], (int, float)) and n:
                        metric = ("demand_mw" if "demand" in n else
                                  "marginal_price_rs_kwh" if "marginal" in n or "cost" in n else n)
                        ent = "K-Electric" if fam == "ke_demand" else "NTDC system"
                        recs.append((ent, h, metric, float(r[c])))
        elif fam == "disco_consumption":
            for r in rows[1:]:
                if not r[0] or not isinstance(r[1] if len(r) > 1 else None, (int, float)):
                    continue
                ent = str(r[0]).strip()
                if ent.lower().startswith("total"):
                    continue
                recs.append((ent, None, "avg_daily_mwh", float(r[1])))
                if len(r) > 3 and isinstance(r[3], (int, float)):
                    recs.append((ent, None, "consumption_share", float(r[3])))
        else:  # wide: entity rows x hour columns
            hours = [_hour(h) for h in head]
            for r in rows[1:]:
                if not r[0]:
                    continue
                name = str(r[0]).strip()
                ent = FUEL.get(name.lower(), name) if fam.startswith("generation") else name
                if str(ent).lower().startswith("total"):
                    continue
                metric = "generation_mw" if fam.startswith("generation") else "demand_mw"
                for c in range(1, min(len(r), len(hours))):
                    h = hours[c]
                    if h is not None and 0 <= h <= 23 and isinstance(r[c], (int, float)):
                        recs.append((ent, h, metric, float(r[c])))
        if recs:
            out.setdefault(fam, []).extend(recs)
    return out


def _sig(recs: list[tuple]) -> str:
    return hashlib.sha1(repr(sorted((e, h, m, round(v, 4)) for e, h, m, v in recs)).encode()).hexdigest()


def build(manifest: Path) -> tuple[list[dict], list[dict], list[dict]]:
    """Return (hourly_price_rows, profile_rows, sheet_log)."""
    base = manifest.parent
    files = [dict(r, local_path=str(base / r["local_path"])) for r in csv.DictReader(open(manifest))
             if r.get("local_path") and r["status"] == "200"]
    # ---- hourly marginal price: newest cumulative vintage wins, older vintages cross-checked
    price_files = sorted((r for r in files if r["category"] == "ismo_hourly_marginal_price_data"),
                         key=lambda r: r["published"])
    price: dict[tuple, tuple] = {}
    for r in price_files:
        ws = openpyxl.load_workbook(r["local_path"], read_only=True, data_only=True).active
        for row in ws.iter_rows(min_row=2, values_only=True):
            d, h, p = row[0], row[1], row[2] if len(row) > 2 else None
            if d is None or h is None or not isinstance(p, (int, float)):
                continue
            price[(d.date().isoformat(), int(h))] = (float(p), Path(r["local_path"]).name, r["published"])
    hourly = [dict(date=k[0], hour=k[1], marginal_price_rs_kwh=v[0], source_file=v[1], vintage=v[2])
              for k, v in sorted(price.items())]
    # ---- monthly profiles; one workbook can sit under several tabs, so dedupe by content
    by_hash = {}
    for r in sorted(files, key=lambda r: r["published"]):
        if r["category"] == "ismo_hourly_marginal_price_data":
            continue
        mon = month_of(r["title"], r["published"])
        by_hash.setdefault(r["sha256"], dict(r, month=mon))
        if mon and not by_hash[r["sha256"]]["month"]:
            by_hash[r["sha256"]]["month"] = mon
    candidates = defaultdict(list)          # (month, family) -> [(published, file, recs)]
    for r in by_hash.values():
        if not r["month"]:
            continue
        try:
            prof = read_profiles(Path(r["local_path"]))
        except Exception:
            continue
        for fam, recs in prof.items():
            candidates[(r["month"], fam)].append((r["published"], Path(r["local_path"]).name, recs))
    # a sheet whose numbers repeat another month's exactly is a stale template copy
    sig_months = defaultdict(set)
    for (mon, fam), cs in candidates.items():
        for _, _, recs in cs:
            sig_months[(fam, _sig(recs))].add(mon)
    profile, log = [], []
    for (mon, fam), cs in sorted(candidates.items()):
        cs = sorted(cs, key=lambda c: c[0], reverse=True)    # latest upload first
        chosen = None
        for pub, name, recs in cs:
            months = sig_months[(fam, _sig(recs))]
            stale = len(months) > 1
            log.append(dict(month=mon, family=fam, file=name, published=pub,
                            shared_with=";".join(sorted(months - {mon})), used=False))
            if chosen is None and not stale:
                chosen = (name, recs)
                log[-1]["used"] = True
        if chosen:
            for ent, h, metric, v in chosen[1]:
                profile.append(dict(month=mon, family=fam, entity=ent, hour=h, metric=metric,
                                    value=v, source_file=chosen[0]))
    return hourly, profile, log
