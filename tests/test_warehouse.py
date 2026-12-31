"""The ClickHouse marts, checked against pandas on the staged files and against
figures NEPRA prints in its own reports. Run after `python -m warehouse.run`."""
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
M = ROOT / "data" / "marts"
S = ROOT / "data" / "staged"


def mart(name):
    p = M / f"{name}.parquet"
    if not p.exists():
        pytest.skip("marts not built: run python -m warehouse.run")
    return pd.read_parquet(p)


def test_generation_matches_staged():
    g = mart("fact_generation_month")
    s = pd.read_csv(S / "fca_source_month.csv")
    s = s[s.fuel_group.notna()].groupby(["period", "basis", "fuel_group"]).gwh.sum()
    w = g.set_index(["period", "basis", "fuel_group"]).gwh
    both = pd.concat([w, s], axis=1, keys=["w", "s"]).dropna()
    assert len(both) > 2000
    assert (both.w - both.s).abs().max() < 1e-6


def test_shares_sum_to_one():
    g = mart("fact_generation_month")
    assert g.groupby(["period", "basis"]).share.sum().sub(1).abs().max() < 1e-9


def test_fuel_drivers_add_up_to_reported_change():
    d = mart("fact_fuel_cost_driver")
    s = pd.read_csv(S / "fca_source_month.csv")
    t = s[s.source == "total"].pivot_table(index="period", columns="basis", values=["cost_mln_rs", "gwh"])
    reported = (t[("cost_mln_rs", "actual")] / t[("gwh", "actual")]
                - t[("cost_mln_rs", "reference")] / t[("gwh", "reference")])
    diff = (d.groupby("period").contribution_rs_kwh.sum() - reported).dropna()
    assert len(diff) >= 60
    assert diff.abs().max() <= 0.15


def test_aggregate_states_match_pandas():
    p = mart("fact_price_month_hour")
    h = pd.read_csv(S / "ismo_hourly_price.csv")
    h["period"] = h.date.str[:7]
    want = h.groupby(["period", "hour"]).marginal_price_rs_kwh.agg(["mean", "max", "size"])
    got = p.set_index(["period", "hour"])
    assert (got.avg_price - want["mean"]).abs().max() < 1e-9
    assert (got.max_price - want["max"]).abs().max() < 1e-9
    assert (got.hours == want["size"]).all()


def test_price_rows_and_duration_rank():
    p = mart("fact_price_hour")
    assert len(p) == len(pd.read_csv(S / "ismo_hourly_price.csv"))
    assert p.duration_rank.between(0, 1).all()


def test_capacity_factor_bounds():
    p = mart("fact_plant_month")
    cf = p.capacity_factor.dropna()
    assert cf.between(0, 1.10).mean() > 0.99      # a few plants run slightly above rated capacity


def test_capacity_price_matches_nepra():
    # NEPRA State of Industry 2025: CPPA-G system FY 2024-25 average CPP Rs 14.21/kWh,
    # EPP Rs 9.04/kWh. Ours divides NEPRA's payment table by CPPA-G's units bought.
    c = mart("fact_capacity_fy").set_index(["fiscal_year", "fuel_type"])
    row = c.loc[("2024-25", "Total")]
    assert row.cpp_rs_kwh == pytest.approx(14.21, abs=0.05)
    assert row.epp_rs_kwh == pytest.approx(9.04, abs=0.05)


def test_disco_table_has_all_companies():
    d = mart("fact_disco_fy")
    latest = d[d.fiscal_year == "2024-25"]
    assert {"PESCO", "LESCO", "QESCO", "SEPCO", "IESCO"} <= set(latest.disco)
    assert latest.loss_pct.notna().all()


def test_kpi_present():
    k = mart("kpi")
    assert len(k) == 5
