"""Checks on the staged tables. Each one guards a specific way the
official files can be misread (OCR slips, shifted columns, stale sheets)."""
from pathlib import Path

import pandas as pd
import pytest

S = Path(__file__).resolve().parents[1] / "data" / "staged"
SOURCES = ["hydel", "coal", "coal_local", "coal_imported", "gas", "rlng", "gas_rlng", "rfo", "hsd",
           "nuclear", "wind", "solar", "bagasse", "import_iran", "mixed"]


@pytest.fixture(scope="module")
def src():
    return pd.read_csv(S / "fca_source_month.csv")


@pytest.fixture(scope="module")
def month():
    return pd.read_csv(S / "fca_month.csv")


def test_sources_add_up_to_total(src):
    a = src[src.basis == "actual"]
    parts = a[a.source.isin(SOURCES)].groupby("period").gwh.sum()
    total = a[a.source == "total"].set_index("period").gwh
    gap = ((parts - total).abs() / total).dropna()
    assert len(gap) > 150
    assert gap.max() <= 0.02, gap.sort_values().tail()


def test_shares_add_to_100(src):
    a = src[(src.basis == "actual") & src.source.isin(SOURCES)]
    s = a.groupby("period").share_pct.sum()
    assert ((s - 100).abs() <= 2).all(), s[(s - 100).abs() > 2]


def test_cost_matches_rate(src):
    # Rs/kWh = million Rs / GWh: a misread column breaks this identity
    t = src[src.method.eq("text") & src.cost_mln_rs.gt(0) & src.gwh.gt(0) & src.rate_rs_kwh.gt(0)]
    t = t[t.source.isin(SOURCES)]
    err = (t.cost_mln_rs / t.gwh - t.rate_rs_kwh).abs() / t.rate_rs_kwh
    assert len(t) > 500
    assert (err <= 0.05).mean() > 0.99


def test_one_row_per_month(month):
    assert month.period.is_unique
    assert month.period.min() <= "2011-12" and month.period.max() >= "2026-09"


# Months with no readable source-wise table in any official file found
# (see docs/data_quality.md). Pinned here so a change is noticed.
KNOWN_GAPS_SINCE_2013 = {"2013-01", "2014-03", "2014-06", "2015-12", "2017-05", "2018-02", "2019-07",
                         "2019-09", "2019-12", "2020-01", "2020-02", "2020-03", "2020-05", "2020-06",
                         "2020-07", "2020-10", "2020-11", "2021-01", "2022-02"}


def test_gaps_are_the_known_ones(month):
    want = {f"{y}-{m:02d}" for y in range(2013, 2027) for m in range(1, 13) if f"{y}-{m:02d}" <= "2026-09"}
    missing = want - set(month.period)
    assert missing == KNOWN_GAPS_SINCE_2013, sorted(missing ^ KNOWN_GAPS_SINCE_2013)


def test_recent_years_complete(month):
    want = {f"{y}-{m:02d}" for y in range(2023, 2027) for m in range(1, 13) if f"{y}-{m:02d}" <= "2026-09"}
    assert want <= set(month.period)


def test_fca_within_bounds(month):
    f = month.fca_rs_kwh.dropna()
    assert len(f) > 120
    assert f.abs().max() <= 15


def test_known_decision_value(month):
    # NEPRA, FCA for September 2016: actual 3.6718 less reference 6.4326 Rs/kWh
    v = month.set_index("period").fca_rs_kwh["2016-09"]
    assert v == pytest.approx(-2.7608, abs=1e-3)


def test_repairs_are_flagged_and_rare(src):
    flagged = src.quality_flag.fillna("").ne("")
    assert flagged.mean() < 0.03
    assert set(src.quality_flag.dropna()) <= {"value_from_printed_share", "hydel_row_rebuilt",
                                              "ocr_value_from_share", "residual_matches_printed_share"}


def test_hourly_price_complete():
    h = pd.read_csv(S / "ismo_hourly_price.csv")
    assert not h.duplicated(["date", "hour"]).any()
    per_day = h.groupby("date").hour.nunique()
    assert (per_day == 24).all()
    days = pd.to_datetime(h.date.unique())
    assert (days.max() - days.min()).days + 1 == len(days)      # no missing days
    assert h.marginal_price_rs_kwh.between(0, 200).all()


def test_stale_ismo_sheets_not_used():
    p = pd.read_csv(S / "ismo_profile.csv")
    g = p[p.family == "generation_by_type_b"]
    sig = g.groupby("month").apply(lambda d: tuple(d.sort_values(["entity", "hour"]).value.round(3)),
                                   include_groups=False)
    assert sig.is_unique, "two months carry identical generation profiles"
    log = pd.read_csv(S / "ismo_sheet_log.csv")
    assert not log[log.used & log.shared_with.notna()].shape[0]


def test_plants_cover_cppag_totals(src):
    pl = pd.read_csv(S / "plant_month.csv")
    t = src[(src.source == "total") & (src.source_type == "cppag_filing")].set_index("period").gwh
    cover = (pl.groupby("month").energy_kwh.sum() / 1e6).reindex(t.index) / t
    assert cover.min() >= 0.93, cover.sort_values().head()


def test_disco_losses_plausible():
    d = pd.read_csv(S / "disco_losses.csv")
    assert d.loss_pct.between(1, 60).all()
    # where both sources exist, recomputed units and NEPRA's printed loss agree
    both = d.dropna(subset=["loss_actual_pct", "units_lost_gwh"])
    assert len(both) >= 20
    diff = (100 * both.units_lost_gwh / both.units_purchased_gwh - both.loss_actual_pct).abs()
    assert (diff <= 1.0).mean() >= 0.9


def test_recovery_identity():
    r = pd.read_csv(S / "disco_recovery.csv")
    calc = 100 * r.collected_total_mln / r.billed_total_mln
    assert ((calc - r.recovery_pct).abs() <= 1.0).mean() >= 0.95


def test_capacity_rows_add_to_total():
    c = pd.read_csv(S / "capacity_energy_fy.csv")
    tot = c[c.fuel_type == "Total"].set_index("fiscal_year")
    parts = c[c.fuel_type != "Total"].groupby("fiscal_year")[["capacity_mln_rs", "energy_mln_rs"]].sum()
    ratio = parts / tot[["capacity_mln_rs", "energy_mln_rs"]]
    assert ratio.min().min() >= 0.98 and ratio.max().max() <= 1.005
    assert {"2017-18", "2024-25"} <= set(tot.index)


def test_excess_loss_cost_adds_to_nepra_total():
    d = pd.read_csv(S / "disco_losses.csv").dropna(subset=["excess_loss_cost_mln_rs"])
    tot = d[d.disco == "Total"].set_index("fiscal_year").excess_loss_cost_mln_rs
    parts = d[~d.disco.isin(["Total", "KE"])].groupby("fiscal_year").excess_loss_cost_mln_rs.sum()
    both = pd.concat([parts, tot], axis=1, keys=["parts", "total"]).dropna()
    assert len(both) >= 5
    assert ((both.parts - both.total).abs() <= 0.01 * both.total.abs() + 5).all(), both


def test_no_month_is_a_single_fuel():
    src = pd.read_csv(S / "fca_source_month.csv")
    a = src[(src.basis == "actual") & src.source.isin(SOURCES) & src.gwh.gt(0)]
    assert (a.groupby("period").source.nunique() >= 5).all()
