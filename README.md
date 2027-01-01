# Pakistan Electricity Cost Analytics

Why does a unit of electricity in Pakistan keep getting dearer? This project rebuilds the answer from the regulator's and the market operator's own files: 1,179 official documents from NEPRA, CPPA-G, ISMO, NationalGrid and the Ministry of Finance. They are read into tables, every figure is checked against the totals the documents print, and the results go through a ClickHouse warehouse into a Power BI report.

![CI](https://github.com/wasifehsan786/pakistan-electricity-cost-analytics/actions/workflows/warehouse.yml/badge.svg)

## Findings

| | |
|---|---|
| **Capacity payments now outweigh fuel.** | Capacity payments were 61% of what the grid paid generators in FY 2024-25, up from 36% in FY 2017-18. Per unit bought, that is Rs 14.21/kWh for capacity against Rs 9.04/kWh for fuel and running costs. Our figure divides NEPRA's payment table by CPPA-G's units and matches the per-unit prices NEPRA states, to the second decimal. |
| **The fuel mix has left oil.** | Oil supplied 35% of the energy bought in FY 2014-15 and 0.4% in FY 2024-25. Coal (19%) and nuclear (18%) took its place. |
| **Gas and RLNG are what push the FCA up.** | Across 74 months where the fuel costs reconcile with the totals, gas and RLNG raised the fuel cost above the reference by Rs 1.03/kWh a month on average, while oil and coal pulled it down. The largest FCA in the record is +Rs 9.90/kWh, for June 2022. |
| **The dearest hours are now late evening, not midday.** | Since July 2024 ISMO's hourly marginal price averages about Rs 15/kWh at 12:00 and Rs 28/kWh at 23:00. 18% of hours price under Rs 10. |
| **A few distribution companies carry the losses.** | In FY 2024-25 PESCO, QESCO and SEPCO lost 37–39% of the units they bought, against NEPRA allowances of 14–19%. Losses beyond the allowance cost Rs 265 bn across the ten ex-WAPDA companies. QESCO collected 39% of what it billed. |
| **Much of the fleet sits idle.** | From Jul 2024 to Sep 2026, oil plants ran at about 5% of capacity (3.6% when weighted by plant size) and gas/RLNG plants at 35%, against 74% for nuclear. |

These are descriptive figures from official filings, not forecasts.

## Dashboard

Power BI, six pages in the *Thermal Spectrum* theme: every fuel is coloured by how costly it is to burn, from cool hydel to hot oil, and the same key runs down the rail on every page.

![Overview](docs/images/1_overview.jpg)

| | |
|---|---|
| ![Fuel cost and FCA](docs/images/2_fuel_cost_fca.jpg) | ![Generation mix](docs/images/3_generation_mix.jpg) |
| **Fuel cost & FCA** · monthly FCA, a year-by-month calendar, and what moved the fuel cost fuel by fuel | **Generation mix** · energy bought by fuel each month, rank by share, share against fuel cost |
| ![Market hours](docs/images/4_market_hours.jpg) | ![Capacity and plants](docs/images/5_capacity_plants.jpg) |
| **Market hours** · hourly marginal price by month and hour, the average day, price duration | **Capacity & plants** · capacity payments by plant type, share of capacity used, every plant |
| ![Distribution](docs/images/6_distribution.jpg) | |
| **Distribution** · losses against NEPRA's allowance, their cost, and bills collected | |

Open `powerbi/Pakistan_Electricity_Cost.pbip` in Power BI Desktop and refresh; it reads the Parquet marts from this repository.

## How it works

```mermaid
flowchart LR
    A[NEPRA · CPPA-G · ISMO<br/>NationalGrid · MoF<br/>1,179 files] --> B[pipeline/extract<br/>pdftotext · OCR · openpyxl]
    B --> C[pipeline/build<br/>pick, repair, flag]
    C --> D[data/staged<br/>CSV, one row per figure]
    D --> E[(ClickHouse<br/>raw → core → marts)]
    E --> F[data/marts<br/>Parquet]
    F --> G[Power BI<br/>Thermal Spectrum]
    D -. pytest .-> T{{26 checks}}
    F -. pytest .-> T
```

1. **Extract.** NEPRA's monthly fuel charges adjustment decisions hold a source-wise table of generation and fuel cost (Annex-II). These are scanned PDFs from 2011 onward with an OCR text layer, and their layout changes several times. The parsers pair each percentage with its value even where cells are blank, tolerate OCR damage ("Hyde!", "MARCII 2020", "5.736.21"), and check every row's cost against GWh × Rs/kWh. CPPA-G's plant-level workbooks, ISMO's market workbooks and NEPRA's State of Industry reports have their own readers.
2. **Build.** For each month the build scores every candidate document by how well its fuel rows add up to its printed total, and keeps the best. A value is only repaired when an independent number on the same row agrees (its printed share), and every repair is flagged.
3. **Warehouse.** ClickHouse keeps the layers apart: `raw` as loaded, `core` filled by materialized views while raw is inserted (SummingMergeTree for generation, AggregatingMergeTree states for hourly prices), and `marts` for the report. The same SQL runs on embedded ClickHouse (chDB) locally and on the ClickHouse server in GitHub Actions.
4. **Report.** Power BI imports the Parquet marts. ClickHouse has no native Windows build, so the report reads the marts the warehouse exports.

## Data

| Source | Files | What it gives |
|---|---|---|
| NEPRA | 756 | Monthly FCA decisions (2011–2026), State of Industry 2004–2025, annual and performance reports |
| CPPA-G | 211 | Energy purchase data by plant (Jul 2024–Sep 2026), fuel adjustment requests, quarterly adjustments |
| ISMO | 195 | Hourly marginal price, Jul 2024–Nov 2026 (21,192 hours); monthly demand and generation profiles |
| NationalGrid | 11 | Economic merit order, capacity expansion plan |
| Ministry of Finance | 6 | Economic Survey energy chapters, FY 2020-21 to 2025-26 |

Every file is listed in [`data/source_register.csv`](data/source_register.csv) with its public URL, size and SHA-256. The raw files themselves are not stored here. Gaps and repairs are in [`docs/data_quality.md`](docs/data_quality.md).

## Run it

```bash
pip install -r requirements.txt
python -m pytest tests/test_staged.py       # checks on the committed staged tables
python -m warehouse.run                     # build ClickHouse (chDB), export marts
python -m pytest tests/test_warehouse.py    # marts against pandas and NEPRA's own figures
```

To rebuild the staged tables from the official files, download them into one folder using the URLs in the source register, then run `python -m pipeline.build --raw <folder> --ocr`.

## Repository

```
pipeline/extract   readers for each publisher
pipeline/build.py  selection, checked repairs, staged tables
warehouse/sql      ClickHouse DDL: raw, core (materialized views), marts
warehouse/run.py   applies the SQL on chDB or a server, exports Parquet
tests/             26 checks on staged data and marts
data/staged        extracted tables (CSV)
data/marts         warehouse output (Parquet), read by the report
powerbi/           Power BI project (PBIP)
docs/              methods, data quality, ten-question test
```

Wasif Ehsan · [LinkedIn](https://www.linkedin.com/in/wasif-ehsan/)
