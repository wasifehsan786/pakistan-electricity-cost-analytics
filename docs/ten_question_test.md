# Ten-question test

| # | Question | Answer |
|---|---|---|
| 1 | What problem does it solve? | It explains, from official filings, why the cost of a unit of electricity in Pakistan keeps rising: capacity payments, the fuel mix, losses and unpaid bills. |
| 2 | Who would use it? | Analysts at NEPRA, CPPA-G, the Power Division and DISCOs; energy and banking researchers; journalists covering tariffs. |
| 3 | Is the data real and traceable? | Yes. 1,179 public files from five official publishers, each with URL and SHA-256 in the source register; every staged row names its file and page. |
| 4 | What is hard about it? | The core monthly tables exist only as scanned PDFs whose layout changes across 15 years. The extractors handle OCR damage, and every value is checked against totals printed in the same document. |
| 5 | How do you know it is right? | 26 automated checks: fuels add up to totals, cost = GWh × rate, company rows add up to NEPRA's totals, and the warehouse reproduces NEPRA's own FY 2024-25 capacity and energy prices (Rs 14.21 and 9.04/kWh). |
| 6 | What is the engineering? | Python extractors → staged CSVs → ClickHouse with raw, core (materialized views, aggregate states) and marts, run on chDB locally and on ClickHouse server in GitHub Actions on every push → Parquet → Power BI. |
| 7 | What did you find? | Capacity payments are 61% of what generators are paid; oil fell from 35% to 0.4% of the mix; gas and RLNG drive the FCA up; evening hours now cost about twice midday; three DISCOs lose 37–39% of their power. |
| 8 | What are the limits? | Gaps in 19 months since 2013; CPPA-G months are provisional; the scope is the CPPA-G system, not K-Electric's own plants (see [data quality](data_quality.md)). |
| 9 | Can someone else run it? | Yes: `pip install -r requirements.txt`, `python -m warehouse.run`, `pytest`. The staged tables are committed; the raw files can be re-downloaded from the register. |
| 10 | What would come next? | A tariff build-up per DISCO (capacity + fuel + losses + margins) and a scenario page for retiring or renegotiating capacity contracts. |
