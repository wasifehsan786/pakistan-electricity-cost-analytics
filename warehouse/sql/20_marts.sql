-- Marts: one table per dashboard question. Pakistan's fiscal year runs July to June.

CREATE TABLE marts.dim_month ENGINE = MergeTree ORDER BY period AS
WITH toDate(concat(period, '-01')) AS d
SELECT period,
       d AS month_start,
       toYear(d) AS year,
       toMonth(d) AS month_no,
       formatDateTime(d, '%b') AS month_name,
       if(toMonth(d) >= 7, concat(toString(toYear(d)), '-', substring(toString(toYear(d) + 1), 3, 2)),
                           concat(toString(toYear(d) - 1), '-', substring(toString(toYear(d)), 3, 2))) AS fiscal_year,
       multiIf(toMonth(d) IN (5, 6, 7, 8, 9), 'Summer', toMonth(d) IN (12, 1, 2), 'Winter', 'Shoulder') AS season
FROM (SELECT DISTINCT period FROM raw.fca_month
      UNION DISTINCT SELECT DISTINCT formatDateTime(date, '%Y-%m') FROM raw.ismo_hourly_price
      UNION DISTINCT SELECT DISTINCT month FROM raw.plant_month
      UNION DISTINCT SELECT DISTINCT month FROM raw.ismo_profile);

-- Generation and fuel cost by fuel group, actual and reference
CREATE TABLE marts.fact_generation_month ENGINE = MergeTree ORDER BY (period, basis, fuel_group) AS
SELECT g.period, g.basis, g.fuel_group,
       g.gwh, g.cost_mln_rs,
       g.gwh / sum(g.gwh) OVER (PARTITION BY g.period, g.basis) AS share,
       if(g.gwh > 0 AND g.cost_mln_rs > 0, g.cost_mln_rs / g.gwh, NULL) AS fuel_rs_kwh,
       m.source_type
FROM (SELECT period, basis, fuel_group, sum(gwh) AS gwh, sum(cost_mln_rs) AS cost_mln_rs
      FROM core.generation_month GROUP BY period, basis, fuel_group) AS g
LEFT JOIN raw.fca_month AS m ON m.period = g.period
WHERE g.gwh > 0;

-- Month: total generation, fuel rates and the fuel charges adjustment
CREATE TABLE marts.fact_fca_month ENGINE = MergeTree ORDER BY period AS
SELECT m.period, d.fiscal_year, m.source_type, m.file AS source_document,
       m.actual_gwh, m.reference_gwh,
       m.actual_gwh - m.reference_gwh AS demand_gap_gwh,
       m.actual_fuel_rate, m.reference_fuel_rate, m.fca_rs_kwh,
       m.fca_rs_kwh * m.actual_gwh AS fca_impact_mln_rs
FROM raw.fca_month AS m
LEFT JOIN marts.dim_month AS d USING (period);

-- What moved the fuel cost per unit away from the reference, fuel by fuel.
-- A fuel's contribution is its cost per unit of the whole month's energy,
-- actual minus reference; the contributions add up to the change in the
-- average fuel cost per unit (before transmission losses and adjustments).
CREATE TABLE marts.fact_fuel_cost_driver ENGINE = MergeTree ORDER BY (period, fuel_group) AS
-- denominators are the printed month totals, so a fuel row missing from one
-- column (Hydel, which has no fuel cost) cannot shrink the other fuels' rates
SELECT g.period AS period, g.fuel_group AS fuel_group,
       sumIf(g.cost_mln_rs, g.basis = 'actual') / any(m.actual_gwh)       AS actual_rs_kwh,
       sumIf(g.cost_mln_rs, g.basis = 'reference') / any(m.reference_gwh) AS reference_rs_kwh,
       actual_rs_kwh - reference_rs_kwh                                    AS contribution_rs_kwh,
       sumIf(g.gwh, g.basis = 'actual') / any(m.actual_gwh)
         - sumIf(g.gwh, g.basis = 'reference') / any(m.reference_gwh)     AS share_shift
FROM marts.fact_generation_month AS g
INNER JOIN raw.fca_month AS m ON m.period = g.period
WHERE m.cost_split_complete AND m.actual_gwh > 0 AND m.reference_gwh > 0
GROUP BY g.period, g.fuel_group;

-- Hourly market price
CREATE TABLE marts.fact_price_hour ENGINE = MergeTree ORDER BY (date, hour) AS
SELECT date, hour, marginal_price_rs_kwh AS price,
       formatDateTime(date, '%Y-%m') AS period,
       toDayOfWeek(date) AS weekday,
       toDayOfWeek(date) >= 6 AS is_weekend,
       hour BETWEEN 17 AND 22 AS is_evening_peak,
       percent_rank() OVER (ORDER BY marginal_price_rs_kwh DESC) AS duration_rank
FROM raw.ismo_hourly_price;

CREATE TABLE marts.fact_price_month_hour ENGINE = MergeTree ORDER BY (period, hour) AS
SELECT period, hour, avgMerge(avg_p) AS avg_price, quantileMerge(0.1)(p10) AS p10_price,
       quantileMerge(0.9)(p90) AS p90_price, maxMerge(max_p) AS max_price, countMerge(n) AS hours
FROM core.price_month_hour GROUP BY period, hour;

-- Price duration curve: the price exceeded in a given share of hours, per fiscal year
CREATE TABLE marts.fact_price_duration ENGINE = MergeTree ORDER BY (fiscal_year, pct_of_hours) AS
SELECT fiscal_year, toUInt8(round(pr * 100)) AS pct_of_hours, min(price) AS price, count() AS hours
FROM
(
    SELECT d.fiscal_year AS fiscal_year, p.price AS price,
           percent_rank() OVER (PARTITION BY d.fiscal_year ORDER BY p.price DESC) AS pr
    FROM marts.fact_price_hour AS p
    INNER JOIN marts.dim_month AS d ON d.period = p.period
)
GROUP BY fiscal_year, pct_of_hours;

-- Average day in each month: demand, marginal price, generation by type (ISMO)
CREATE TABLE marts.fact_market_profile ENGINE = MergeTree ORDER BY (period, hour, series) AS
SELECT month AS period, assumeNotNull(hour) AS hour,
       multiIf(family = 'system_demand_price' AND metric = 'demand_mw', 'System demand',
               family = 'system_demand_price', 'Marginal price',
               family = 'ke_demand', 'K-Electric demand',
               family = 'disco_demand', concat('DISCO ', entity),
               concat('Generation ', entity)) AS series,
       multiIf(family LIKE 'generation%', 'generation', family = 'disco_demand', 'disco_demand',
               metric = 'marginal_price_rs_kwh', 'price', 'demand') AS kind,
       avg(value) AS value
FROM raw.ismo_profile
WHERE hour IS NOT NULL AND family != 'generation_by_type_a'
GROUP BY period, hour, series, kind;

-- Plants: how much of their capacity they used, and their fuel cost
CREATE TABLE marts.fact_plant_month ENGINE = MergeTree ORDER BY (month, fuel, plant) AS
SELECT month, plant, fuel,
       multiIf(fuel IN ('coal', 'coal_local', 'coal_imported'), 'Coal', fuel IN ('gas', 'rlng'), 'Gas & RLNG',
               fuel IN ('rfo', 'hsd'), 'Oil', fuel = 'hydel', 'Hydel', fuel = 'nuclear', 'Nuclear',
               fuel IN ('wind', 'solar'), 'Wind & solar', fuel = 'bagasse', 'Bagasse', 'Import & mixed') AS fuel_group,
       capacity_mw, energy_gwh, fuel_cost_mln_rs, capacity_factor, fuel_rs_kwh
FROM core.plant_month;

CREATE TABLE marts.fact_fleet_utilisation ENGINE = MergeTree ORDER BY (month, fuel_group) AS
SELECT p.month AS month, p.fuel_group AS fuel_group,
       sum(p.capacity_mw) AS fleet_capacity_mw,
       sum(p.energy_gwh) AS fleet_energy_gwh,
       sum(p.energy_gwh) / nullIf(sum(p.capacity_mw) * any(c.hours) / 1000, 0) AS fleet_capacity_factor,
       countIf(p.capacity_factor < 0.05) AS plants_near_idle,
       count() AS plants
FROM marts.fact_plant_month AS p
INNER JOIN (SELECT DISTINCT month, hours FROM core.plant_month) AS c ON c.month = p.month
WHERE p.capacity_mw > 0
GROUP BY p.month, p.fuel_group;

-- Capacity versus energy payments by fiscal year (NEPRA State of Industry)
CREATE TABLE marts.fact_capacity_fy ENGINE = MergeTree ORDER BY (fiscal_year, fuel_type) AS
WITH units AS (SELECT fiscal_year, sum(actual_gwh) AS gwh, count() AS months
               FROM marts.fact_fca_month GROUP BY fiscal_year)
SELECT c.fiscal_year, c.fuel_type, c.capacity_mln_rs, c.energy_mln_rs,
       c.capacity_mln_rs / nullIf(c.capacity_mln_rs + c.energy_mln_rs, 0) AS capacity_share,
       if(c.fuel_type = 'Total' AND u.months = 12, c.capacity_mln_rs / u.gwh, NULL) AS cpp_rs_kwh,
       if(c.fuel_type = 'Total' AND u.months = 12, c.energy_mln_rs / u.gwh, NULL) AS epp_rs_kwh,
       c.fiscal_year < '2019-20' AND c.fuel_type IN ('Wind', 'Solar') AS energy_booked_as_energy,
       c.report AS source_report
FROM raw.capacity_energy_fy AS c
LEFT JOIN units AS u ON u.fiscal_year = c.fiscal_year;

-- Distribution companies: losses against NEPRA's allowance, and bill recovery
CREATE TABLE marts.fact_disco_fy ENGINE = MergeTree ORDER BY (disco, fiscal_year) AS
SELECT assumeNotNull(coalesce(l.disco, r.disco)) AS disco, assumeNotNull(coalesce(l.fiscal_year, r.fiscal_year)) AS fiscal_year,
       l.loss_pct, l.loss_allowed_pct, l.loss_pct - l.loss_allowed_pct AS loss_over_allowed_pp,
       l.excess_loss_cost_mln_rs, l.units_purchased_gwh, l.loss_source,
       r.billed_total_mln, r.collected_total_mln, r.recovery_pct,
       r.billed_total_mln - r.collected_total_mln AS unpaid_mln
FROM (SELECT * FROM raw.disco_losses WHERE disco NOT IN ('Total')) AS l
FULL OUTER JOIN (SELECT * FROM raw.disco_recovery WHERE disco NOT IN ('Total')) AS r
    ON l.disco = r.disco AND l.fiscal_year = r.fiscal_year
SETTINGS join_use_nulls = 1;

-- Headline figures for the cover page
CREATE TABLE marts.kpi ENGINE = MergeTree ORDER BY metric AS
SELECT 'Latest month' AS metric, toString(max(period)) AS label, NULL::Nullable(Float64) AS value FROM marts.fact_fca_month
UNION ALL SELECT 'Latest FCA (Rs/kWh)', argMax(period, period), argMax(fca_rs_kwh, period)
    FROM marts.fact_fca_month WHERE fca_rs_kwh IS NOT NULL
UNION ALL SELECT 'Capacity share of power purchase', max(fiscal_year), argMax(capacity_share, fiscal_year)
    FROM marts.fact_capacity_fy WHERE fuel_type = 'Total'
UNION ALL SELECT 'Hourly prices covered (hours)', toString(max(date)), toFloat64(count()) FROM marts.fact_price_hour
UNION ALL SELECT 'Months of source-wise generation', toString(min(period)), toFloat64(count())
    FROM marts.fact_fca_month;
