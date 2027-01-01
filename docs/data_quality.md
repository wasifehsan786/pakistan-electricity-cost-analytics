# Data quality

## Coverage

| Table | Period | Notes |
|---|---|---|
| Source-wise generation and fuel cost | Oct 2011 – Sep 2026, 159 months | NEPRA decisions to Jun 2024 (133 months), CPPA-G workbooks after (26) |
| FCA, Rs/kWh | 139 months | Missing where the Net Total row is unreadable |
| Fuel cost drivers | 74 months | Only months whose fuel costs add up in both columns |
| Hourly marginal price | 1 Jul 2024 – 30 Nov 2026 | 21,192 hours, none missing |
| ISMO monthly profiles | Sep 2023 – Nov 2026 | June and July 2026 files are broken links on ISMO's server |
| Plants | Jul 2024 – Sep 2026 | 93–100% of each month's total |
| Capacity and energy payments | FY 2017-18 – 2024-25 | |
| DISCO losses | FY 2005-07, FY 2016-17 – 2024-25 | FY 2007-16 not in a readable table |
| Bill recovery | FY 2019-20 – 2024-25 | |

## Months without a source-wise table (since 2013)

2013-01, 2014-03, 2014-06, 2015-12, 2017-05, 2018-02, 2019-07, 2019-09, 2019-12, 2020-01, 2020-02, 2020-03, 2020-05, 2020-06, 2020-07, 2020-10, 2020-11, 2021-01, 2022-02.

For these months, either no file was found, the file has only the decision letter without Annex-II, or the table is too damaged to add up within 2%. A test pins this list, so any change to it shows up.

## Files that could not be fetched

- **NEPRA:** 15 links return 404 on NEPRA's own site, including the August and December 2014 FCA decisions and the PER for DISCOs 2023-24.
- **ISMO:** 14 links to June and July 2026 workbooks return 404 on both of ISMO's storage hosts. The hourly price file still covers those months.
- **NTDC Power System Statistics:** no longer published online since NTDC became NationalGrid.

## Repairs

12 of 4,313 generation rows were repaired, each backed by an independent number on the same row and flagged in `quality_flag` (see [methods](methods.md)). Nothing is filled in by interpolation.

## Limits

- CPPA-G workbooks are provisional filings. NEPRA's later decision for the same month can differ.
- The figures cover the CPPA-G system, which buys for the ex-WAPDA distribution companies. K-Electric's own generation is outside it.
- The fuel-cost drivers explain the fuel-cost part of the FCA, not transmission losses or prior-period adjustments.
- Marginal price is the price of the last unit dispatched, not the average price paid.
