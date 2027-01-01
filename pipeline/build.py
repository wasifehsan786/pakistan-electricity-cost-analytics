"""Build the staged tables from the official files.

    python -m pipeline.build --raw <folder with the downloaded files> [--ocr]

Writes data/staged/*.csv. Each row keeps the file (and page, for PDFs) it
came from. The raw files themselves are listed in data/source_register.csv
with their public URL and SHA-256, and are not stored in the repository.
"""
from __future__ import annotations

import argparse
import glob
import re
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pandas as pd

from pipeline.extract import fca, ismo, plants, soi

ROOT = Path(__file__).resolve().parents[1]
STAGED = ROOT / "data" / "staged"

FUEL_GROUP = {
    "hydel": "Hydel", "coal": "Coal", "coal_local": "Coal", "coal_imported": "Coal",
    "gas": "Gas & RLNG", "rlng": "Gas & RLNG", "gas_rlng": "Gas & RLNG",
    "rfo": "Oil", "hsd": "Oil", "nuclear": "Nuclear",
    "wind": "Wind & solar", "solar": "Wind & solar", "bagasse": "Bagasse",
    "import_iran": "Import & mixed", "mixed": "Import & mixed",
}
SOURCE_KEYS = list(FUEL_GROUP)
FCA_FOLDERS = ["nepra/xwdiscos", "nepra/cppag", "cppag/fuel-adjustment-notifications"]
# Scanned decisions whose Annex-II tables are images. OCR is slow, so only these run.
OCR_FILES = ["5 - 12. November 19 to June 20.PDF"]


def _fca_file(args):
    path, ocr_dir = args
    p = Path(path)
    try:
        if ocr_dir and p.name in OCR_FILES:
            text, starts = fca.ocr_text(p, Path(ocr_dir))
            page_of = lambda line: max(i for i, s in enumerate(starts) if s <= line) + 1
            rows = fca.as_dicts(fca.parse_text(text, p.name, "ocr", page_of))
        else:
            rows = fca.as_dicts(fca.extract(p))
    except Exception:
        rows = []
    return [dict(r, folder=p.parent.name) for r in rows]


def fca_candidates(raw: Path, ocr: bool) -> pd.DataFrame:
    files = [f for d in FCA_FOLDERS for f in glob.glob(str(raw / "raw" / d / "*"))
             if f.lower().endswith(".pdf")]
    ocr_dir = str(raw / "ocr_work" / "forced") if ocr else None
    with ProcessPoolExecutor(8) as ex:
        rows = [r for rs in ex.map(_fca_file, [(f, ocr_dir) for f in files], chunksize=4) for r in rs]
    return pd.DataFrame(rows)


def repair_and_score(doc: pd.DataFrame) -> tuple[pd.DataFrame, float]:
    """One document-month. OCR values that contradict their own share are rebuilt
    from share x total and flagged. Returns rows and the gap between the sum of
    sources and the stated total (as a fraction)."""
    doc = doc.copy()
    doc["quality_flag"] = ""
    act = doc[doc.basis == "actual"].drop_duplicates("source").set_index("source")
    # a month on Pakistan's grid is 3,000 to 20,000 GWh; anything else is a misread total
    if "total" not in act.index or not 3000 <= (act.loc["total", "gwh"] or 0) <= 20000:
        return doc, 1.0
    total = float(act.loc["total", "gwh"])
    is_src = doc.source.isin(SOURCE_KEYS) & (doc.basis == "actual")
    if doc.method.str.startswith("ocr").any():
        implied = doc.share_pct / 100 * total
        bad = is_src & doc.share_pct.notna() & (
            doc.gwh.isna() | ((doc.gwh - implied).abs() > 0.02 * implied.abs() + 1))
        doc.loc[bad, "gwh"] = implied[bad].round(2)
        doc.loc[bad, "quality_flag"] = "ocr_value_from_share"
    s = doc.loc[is_src, "gwh"].fillna(0).sum()
    gap = abs(s - total) / total
    if gap > 0.02:
        # a value that contradicts its own printed share: try the share instead,
        # and keep the change only if the month then adds up better
        implied = doc.share_pct / 100 * total
        for i in doc.index[is_src & doc.share_pct.notna()]:
            g0 = doc.at[i, "gwh"]
            if pd.notna(g0) and abs(g0 - implied[i]) <= 0.02 * abs(implied[i]) + 1:
                continue
            s_new = s - (g0 if pd.notna(g0) else 0) + implied[i]
            if abs(s_new - total) / total < gap:
                doc.at[i, "gwh"] = round(implied[i], 2)
                doc.at[i, "quality_flag"] = "value_from_printed_share"
                s, gap = s_new, abs(s_new - total) / total
    others = doc.loc[is_src & doc.share_pct.notna()]
    if gap > 0.02 and not (doc.loc[is_src, "source"] == "hydel").any() and len(others) >= 5:
        # the Hydel label is the one most often garbled ("Hyde!", "Ilydel"); rebuild it
        # only if residual GWh and residual share (100 - printed shares) agree
        resid = total - s
        resid_pct = 100 - doc.loc[is_src, "share_pct"].fillna(0).sum()
        if resid > 0 and abs(100 * resid / total - resid_pct) <= 0.5:
            extra = doc[doc.source == "total"].iloc[[0]].copy()
            extra[["source", "gwh", "share_pct", "cost_mln_rs", "rate_rs_kwh", "quality_flag"]] = \
                ["hydel", round(resid, 2), round(resid_pct, 2), None, None, "hydel_row_rebuilt"]
            doc = pd.concat([doc, extra])
            gap = 0.0
            is_src = doc.source.isin(SOURCE_KEYS) & (doc.basis == "actual")
    if gap > 0.02:
        # one bad row: rebuild it as the residual, but only if the residual agrees
        # with the share printed on that same row (an independent number)
        best = None
        for i in doc.index[is_src]:
            pct = doc.at[i, "share_pct"]
            if pd.isna(pct):
                continue
            resid = total - (s - (doc.at[i, "gwh"] if pd.notna(doc.at[i, "gwh"]) else 0))
            diff = abs(100 * resid / total - pct)
            if resid >= 0 and diff <= 1.0 and (best is None or diff < best[1]):
                best = (i, diff, resid)
        if best:
            doc.at[best[0], "gwh"] = round(best[2], 2)
            doc.at[best[0], "quality_flag"] = "residual_matches_printed_share"
            gap = 0.0
    return doc, gap


def select_fca(cands: pd.DataFrame) -> pd.DataFrame:
    out = []
    for period, g in cands.groupby("period"):
        best = None
        for (file, method), doc in g.groupby(["file", "method"]):
            doc, gap = repair_and_score(doc)
            rank = (round(gap, 3), 0 if method.startswith("text") else 1,
                    0 if not method.endswith("bkwh") else 1,
                    0 if doc.folder.iloc[0] == "xwdiscos" else 1)
            if best is None or rank < best[0]:
                best = (rank, doc, gap)
        if best and best[2] <= 0.02:
            d = best[1].assign(sum_gap_pct=round(100 * best[2], 3))
            out.append(d)
    sel = pd.concat(out, ignore_index=True)
    sel["source_type"] = "nepra_decision"
    return sel


def cppag_months(raw: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    fuels, rates = [], []
    for f in sorted(glob.glob(str(raw / "raw/cppag/xwdiscos-energy-purchase-data/*.xlsx"))):
        a, b = plants.read_summary(Path(f))
        fuels += a
        rates += b
    F = pd.DataFrame(fuels).drop_duplicates(["month", "fuel"], keep="last")
    R = pd.DataFrame(rates).drop_duplicates("month", keep="last")
    return F, R


def fca_tables(raw: Path, ocr: bool) -> tuple[pd.DataFrame, pd.DataFrame]:
    F, R = cppag_months(raw)
    cands = fca_candidates(raw, ocr)
    # CPPA-G's workbooks are exact to the kWh; the newer decisions round to 0.01 bkWh
    cands = cands[~(cands.method.str.endswith("bkwh") & cands.period.isin(set(F.month)))]
    sel = select_fca(cands)
    # NEPRA decisions where we have them; CPPA-G filings fill the newer months
    cppag_periods = sorted(set(F.month) - set(sel[(sel.source == "total") & (sel.basis == "actual")].period))
    rows = []
    for _, r in F[F.month.isin(cppag_periods)].iterrows():
        gwh = r.energy_kwh / 1e6 if pd.notna(r.energy_kwh) else None
        cost = r.fuel_rs / 1e6 if pd.notna(r.fuel_rs) else None
        rows.append(dict(period=r.month, source=r.fuel, basis="actual", gwh=gwh, share_pct=None,
                         cost_mln_rs=cost, rate_rs_kwh=(cost / gwh if gwh and cost else None),
                         file=r.source_file, page=None, method="xlsx", folder="cppag",
                         quality_flag="", sum_gap_pct=0.0, source_type="cppag_filing"))
    c = pd.DataFrame(rows)
    if len(c):
        tot = c.groupby("period").gwh.sum()
        c["share_pct"] = 100 * c.gwh / c.period.map(tot)
        tots = tot.reset_index().assign(source="total", basis="actual", method="xlsx",
                                        source_type="cppag_filing", folder="cppag", quality_flag="",
                                        sum_gap_pct=0.0, share_pct=100.0)
        tots["file"] = tots.period.map(c.groupby("period").file.first())
        c = pd.concat([c, tots], ignore_index=True)
    src = pd.concat([sel, c], ignore_index=True)
    src["fuel_group"] = src.source.map(FUEL_GROUP)
    # shares recomputed from GWh: printed percentages carry typos (21,11%)
    tot = src[src.source == "total"].set_index(["period", "basis"]).gwh
    key = list(zip(src.period, src.basis))
    src["share_pct"] = [100 * g / tot.get(k) if pd.notna(g) and tot.get(k) else None
                        for g, k in zip(src.gwh, key)]
    keep = ["period", "source", "fuel_group", "basis", "gwh", "share_pct", "cost_mln_rs",
            "rate_rs_kwh", "source_type", "file", "page", "method", "quality_flag", "sum_gap_pct"]
    src = src[keep].sort_values(["period", "basis", "source"]).reset_index(drop=True)

    # month level: totals, net rates, FCA
    m = []
    for period, g in src.groupby("period"):
        t = g[(g.source == "total")].set_index("basis")
        n = g[(g.source == "net_total")].set_index("basis")
        fuel = g[g.source.isin(SOURCE_KEYS)]
        checks = {}
        for b in ("actual", "reference"):
            tc = t.cost_mln_rs.get(b)
            fc = fuel[fuel.basis == b].cost_mln_rs.fillna(0).sum()
            checks[b] = bool(tc and tc > 0 and abs(fc - tc) <= 0.02 * tc)
        row = dict(period=period, source_type=g.source_type.iloc[0], file=g.file.iloc[0],
                   cost_split_complete=checks["actual"] and checks["reference"],
                   actual_gwh=t.gwh.get("actual"), reference_gwh=t.gwh.get("reference"),
                   actual_fuel_rate=n.rate_rs_kwh.get("actual"),
                   reference_fuel_rate=n.rate_rs_kwh.get("reference"))
        if row["actual_fuel_rate"] is not None and row["reference_fuel_rate"] is not None:
            row["fca_rs_kwh"] = row["actual_fuel_rate"] - row["reference_fuel_rate"]
        m.append(row)
    M = pd.DataFrame(m)
    if len(R):
        R2 = R.set_index("month")
        for i, r in M.iterrows():
            if r.source_type == "cppag_filing" and r.period in R2.index:
                M.loc[i, "reference_fuel_rate"] = R2.loc[r.period, "reference_fuel_rate_rs_kwh"]
                M.loc[i, "fca_rs_kwh"] = R2.loc[r.period, "fca_rs_kwh"]
                M.loc[i, "actual_fuel_rate"] = (R2.loc[r.period, "reference_fuel_rate_rs_kwh"]
                                                + R2.loc[r.period, "fca_rs_kwh"])
    # an FCA outside +-15 Rs/kWh is a column slip, not a decision
    bad = M.fca_rs_kwh.abs() > 15
    M.loc[bad, ["actual_fuel_rate", "reference_fuel_rate", "fca_rs_kwh"]] = None
    src = src[src.source != "net_total"]
    return src, M


def disco_tables(raw: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    L, U, R = [], [], []
    for f in sorted(glob.glob(str(raw / "raw/nepra/state_of_industry/*Report 20*.pdf"))):
        yr = re.search(r"Report (20\d\d)", f).group(1)
        t = soi.text_of(Path(f))
        L += soi.losses(t, yr)
        U += soi.units(t, yr)
        R += soi.recovery(t, yr)
    L, U, R = pd.DataFrame(L), pd.DataFrame(U), pd.DataFrame(R)
    # newest report wins for each DISCO and year
    L = L.sort_values("report").drop_duplicates(["disco", "fiscal_year"], keep="last")
    U = U.sort_values("report").drop_duplicates(["disco", "fiscal_year"], keep="last")
    losses = U.merge(L, on=["disco", "fiscal_year"], how="outer", suffixes=("_units", "_table"))
    losses["loss_pct"] = losses.loss_actual_pct.fillna(losses.loss_pct)
    losses["loss_source"] = losses.loss_actual_pct.notna().map(
        {True: "SoI loss table", False: "SoI units (recomputed)"})
    R = R.sort_values("report").drop_duplicates(["disco", "fiscal_year"], keep="last")
    return losses.sort_values(["disco", "fiscal_year"]), R.sort_values(["disco", "fiscal_year"])


def capacity_table(raw: Path) -> pd.DataFrame:
    rows = []
    for f in sorted(glob.glob(str(raw / "raw/nepra/state_of_industry/*Report 20*.pdf"))):
        yr = re.search(r"Report (20\d\d)", f).group(1)
        rows += soi.capacity_energy(Path(f), yr)
    d = pd.DataFrame(rows).sort_values("report").drop_duplicates(["fiscal_year", "fuel_type"], keep="last")
    return d.sort_values(["fiscal_year", "fuel_type"])


def plant_table(raw: Path) -> pd.DataFrame:
    rows = [r for f in sorted(glob.glob(str(raw / "raw/cppag/xwdiscos-energy-purchase-data/*.xlsx")))
            for r in plants.read_workbook(Path(f))]
    d = pd.DataFrame(rows).drop_duplicates(["month", "plant", "fuel"], keep="last")
    return d.sort_values(["month", "fuel", "plant"])


def source_register(raw: Path) -> pd.DataFrame:
    frames = []
    for man in sorted(raw.glob("manifest_*.csv")):
        m = pd.read_csv(man)
        m["publisher"] = man.stem.replace("manifest_", "")
        frames.append(m)
    reg = pd.concat(frames, ignore_index=True)
    reg["file"] = reg.local_path.fillna("").map(lambda p: Path(p).name if p else "")
    cols = ["publisher", "category", "title", "url", "file", "status", "bytes", "sha256"]
    return reg[[c for c in cols if c in reg.columns]]


INT_COLS = {"hour", "page", "report", "report_units", "report_table", "line"}


def write(df: pd.DataFrame, path: Path) -> None:
    """CSV with whole-number columns kept as integers (pandas turns them into 1.0 when blank)."""
    df = df.copy()
    for c in df.columns:
        if c in INT_COLS:
            df[c] = pd.to_numeric(df[c], errors="coerce").round().astype("Int64")
    df.to_csv(path, index=False)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", required=True, type=Path)
    ap.add_argument("--ocr", action="store_true", help="OCR scanned decisions (slow)")
    a = ap.parse_args()
    STAGED.mkdir(parents=True, exist_ok=True)
    src, month = fca_tables(a.raw, a.ocr)
    write(src, STAGED / "fca_source_month.csv")
    write(month, STAGED / "fca_month.csv")
    hourly, prof, log = ismo.build(a.raw / "manifest_ismo.csv")
    write(pd.DataFrame(hourly), STAGED / "ismo_hourly_price.csv")
    write(pd.DataFrame(prof), STAGED / "ismo_profile.csv")
    write(pd.DataFrame(log), STAGED / "ismo_sheet_log.csv")
    write(plant_table(a.raw), STAGED / "plant_month.csv")
    write(capacity_table(a.raw), STAGED / "capacity_energy_fy.csv")
    losses, rec = disco_tables(a.raw)
    write(losses, STAGED / "disco_losses.csv")
    write(rec, STAGED / "disco_recovery.csv")
    source_register(a.raw).to_csv(ROOT / "data" / "source_register.csv", index=False)
    print("staged:", ", ".join(sorted(p.name for p in STAGED.glob("*.csv"))))


if __name__ == "__main__":
    main()
