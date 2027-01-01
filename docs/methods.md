# Methods

## 1. Monthly source-wise generation and fuel cost

**Source.** NEPRA's monthly fuel charges adjustment (FCA) decisions for the ex-WAPDA distribution companies. Annex-II of each decision has two tables: *Source Wise Generation* (GWh and % by fuel, reference and actual) and *Source Wise Fuel Cost/Energy Purchase Price* (Rs million and Rs/kWh). From July 2024 onward the months come from CPPA-G's energy purchase workbooks instead, which give the same split to the kWh.

**Reading the tables.** The decisions are scans with an OCR text layer, read with `pdftotext -layout`:

- Each percentage is paired with the number just before it. Blank cells therefore cannot shift a value into the wrong column, and a trailing value whose % was lost is still kept.
- Row labels are matched loosely ("Hyde!", "Ilydel", "Gas! RLNG"). Numbers with a dot for a comma ("5.736.21") are repaired.
- The generation block stops where the cost table begins. Each fuel keeps the first value found, so a cost row can never overwrite a GWh row.
- A cost and rate pair is kept only if Rs million ÷ GWh equals the printed Rs/kWh within 3%.
- One file, NEPRA's combined decision for November 2019 to June 2020, has its tables only as images and is read by OCR (tesseract at 300 dpi). Its headings are matched to month names by fuzzy matching ("MARCII 2020").

**Choosing a document.** Several files can describe the same month: the decision, its notification copy, or a revision. Each is scored by how far its fuel rows are from its printed total, and the closest is kept. A month is accepted only within 2%, and its total must be between 3,000 and 20,000 GWh.

**Repairs.** A value is changed only when an independent number on the same row backs the change:

| Flag | When | Rows |
|---|---|---|
| `value_from_printed_share` | GWh contradicts the row's own printed %; share × total is used only if the month then adds up better | 5 |
| `hydel_row_rebuilt` | Hydel's label was unreadable; the residual GWh is used only if it equals 100% minus the other printed shares (at least five), within 0.5 points | 5 |
| `ocr_value_from_share` | OCR value contradicts its printed share | 2 |

That is 12 of the generation rows. Percentages are then recomputed from GWh, because the printed ones carry typos ("21,11%").

**FCA.** The FCA is the actual net fuel rate minus the reference net rate, both taken from the *Net Total* row of the cost table. For example, September 2016 gives 3.6718 − 6.4326 = −2.7608 Rs/kWh, which is the decision's figure. For CPPA-G months it is the FCA rate the workbook prints. Values outside ±15 Rs/kWh are treated as misreads and dropped.

## 2. What moved the fuel cost

For each fuel, its fuel cost is divided by the month's total units, once for actual and once for reference; the difference is that fuel's contribution. The contributions add up to the change in the average fuel cost per unit. They are shown only for months whose fuel costs add up to the printed totals in both columns (74 months), and there they reproduce the decisions' totals within Rs 0.12/kWh. This is the fuel-cost part of the FCA; transmission losses and prior adjustments are not split by fuel.

## 3. Capacity and energy payments

The table *Capacity and Energy Invoiced by Generators* in NEPRA's State of Industry reports gives five years each, and the newest report wins for a year. Each year's rows add up to the printed total within 2%. The rotated pages are read with pdftotext; on pages where pdftotext splits rows, pdfplumber's word coordinates are used instead. Per-unit capacity and energy prices divide these payments by the units CPPA-G bought in the same fiscal year, and only for years with all twelve months. For FY 2024-25 this gives Rs 14.21 and Rs 9.04/kWh, which are the figures NEPRA states. Before FY 2019-20, wind and solar energy was booked as energy, not capacity; the report notes this.

## 4. Distribution companies

There are two sources from State of Industry:

- **Recent years (FY 2018-19 on):** the actual-against-allowed loss table and the cost of losses beyond the allowance.
- **Older years:** units purchased, sold and lost, with loss % recomputed from the units. A row is accepted only if lost = purchased − sold within 0.5%.

Where both sources cover a year, they agree within one point in at least 90% of cases. Each year's company rows add up to the printed total. Bill recovery comes from *DISCOs' Billing, Collection and Percentage of Recovery*, and collected ÷ billed reproduces the printed %.

## 5. Market prices

The source is ISMO's dashboard workbooks. The hourly marginal price file is cumulative; the newest vintage is used, and every day has all 24 hours. The monthly workbooks reuse one template, and one sheet (*Percentage Share of Generation*) carries the same numbers in 24 different months. Any sheet whose numbers repeat another month's exactly is treated as a stale copy and not used: 43 sheets.

## 6. Plants

The source is CPPA-G's energy purchase workbooks, July 2024 to September 2026. Columns are found by their header text, because the layout changed in April 2026. Plant rows cover 93–100% of each month's printed grand total. Capacity factor = energy ÷ (dependable MW × hours in the month).
