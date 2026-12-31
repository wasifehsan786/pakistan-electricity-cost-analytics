-- Layers: raw (staged files as loaded), core (built by materialized views
-- while raw is inserted), marts (what the dashboard reads).
CREATE DATABASE IF NOT EXISTS raw;
CREATE DATABASE IF NOT EXISTS core;
CREATE DATABASE IF NOT EXISTS marts;

-- ---------------------------------------------------------------- raw
CREATE TABLE raw.fca_source_month
(
    period        String,
    source        LowCardinality(String),
    fuel_group    Nullable(String),
    basis         LowCardinality(String),
    gwh           Nullable(Float64),
    share_pct     Nullable(Float64),
    cost_mln_rs   Nullable(Float64),
    rate_rs_kwh   Nullable(Float64),
    source_type   LowCardinality(String),
    file          String,
    page          Nullable(Float64),
    method        LowCardinality(String),
    quality_flag  Nullable(String),
    sum_gap_pct   Nullable(Float64)
) ENGINE = MergeTree ORDER BY (period, basis, source);

CREATE TABLE raw.fca_month
(
    period               String,
    source_type          LowCardinality(String),
    file                 String,
    cost_split_complete  Bool,
    actual_gwh           Nullable(Float64),
    reference_gwh        Nullable(Float64),
    actual_fuel_rate     Nullable(Float64),
    reference_fuel_rate  Nullable(Float64),
    fca_rs_kwh           Nullable(Float64)
) ENGINE = MergeTree ORDER BY period;

CREATE TABLE raw.ismo_hourly_price
(
    date                  Date,
    hour                  UInt8,
    marginal_price_rs_kwh Float64,
    source_file           String,
    vintage               String
) ENGINE = MergeTree ORDER BY (date, hour);

CREATE TABLE raw.ismo_profile
(
    month        String,
    family       LowCardinality(String),
    entity       String,
    hour         Nullable(UInt8),
    metric       LowCardinality(String),
    value        Float64,
    source_file  String
) ENGINE = MergeTree ORDER BY (month, family, entity);

CREATE TABLE raw.plant_month
(
    month         String,
    plant         String,
    fuel          LowCardinality(String),
    source_file   String,
    sheet         String,
    capacity_mw   Nullable(Float64),
    energy_kwh    Nullable(Float64),
    fuel_rs       Nullable(Float64),
    vom_rs        Nullable(Float64),
    plant_factor  Nullable(Float64),
    heat_rate     Nullable(Float64)
) ENGINE = MergeTree ORDER BY (month, fuel, plant);

CREATE TABLE raw.capacity_energy_fy
(
    report           UInt16,
    fiscal_year      String,
    fuel_type        String,
    capacity_mln_rs  Float64,
    energy_mln_rs    Float64
) ENGINE = MergeTree ORDER BY (fiscal_year, fuel_type);

CREATE TABLE raw.disco_losses
(
    report_units             Nullable(Float64),
    disco                    String,
    fiscal_year              String,
    units_purchased_gwh      Nullable(Float64),
    units_sold_gwh           Nullable(Float64),
    units_lost_gwh           Nullable(Float64),
    loss_pct                 Nullable(Float64),
    line                     Nullable(Float64),
    report_table             Nullable(Float64),
    loss_actual_pct          Nullable(Float64),
    loss_allowed_pct         Nullable(Float64),
    excess_loss_cost_mln_rs  Nullable(Float64),
    loss_source              String
) ENGINE = MergeTree ORDER BY (disco, fiscal_year);

CREATE TABLE raw.disco_recovery
(
    report                 UInt16,
    disco                  String,
    fiscal_year            String,
    billed_govt_mln        Float64,
    billed_private_mln     Float64,
    billed_total_mln       Float64,
    collected_govt_mln     Float64,
    collected_private_mln  Float64,
    collected_total_mln    Float64,
    recovery_pct           Float64
) ENGINE = MergeTree ORDER BY (disco, fiscal_year);

-- ---------------------------------------------------------------- core
-- Generation and fuel cost by fuel group, summed as rows arrive.
CREATE TABLE core.generation_month
(
    period       String,
    basis        LowCardinality(String),
    fuel_group   LowCardinality(String),
    gwh          Float64,
    cost_mln_rs  Float64,
    rows         UInt32
) ENGINE = SummingMergeTree ORDER BY (period, basis, fuel_group);

CREATE MATERIALIZED VIEW core.mv_generation_month TO core.generation_month AS
SELECT period, basis, assumeNotNull(fuel_group) AS fuel_group,
       sum(ifNull(gwh, 0)) AS gwh, sum(ifNull(cost_mln_rs, 0)) AS cost_mln_rs, count() AS rows
FROM raw.fca_source_month
WHERE ifNull(fuel_group, '') != ''      -- totals and net rows carry no fuel group
GROUP BY period, basis, fuel_group;

-- Hourly marginal price folded into month x hour aggregate states.
CREATE TABLE core.price_month_hour
(
    period   String,
    hour     UInt8,
    avg_p    AggregateFunction(avg, Float64),
    p10      AggregateFunction(quantile(0.1), Float64),
    p90      AggregateFunction(quantile(0.9), Float64),
    max_p    AggregateFunction(max, Float64),
    n        AggregateFunction(count)
) ENGINE = AggregatingMergeTree ORDER BY (period, hour);

CREATE MATERIALIZED VIEW core.mv_price_month_hour TO core.price_month_hour AS
SELECT formatDateTime(date, '%Y-%m') AS period, hour,
       avgState(marginal_price_rs_kwh) AS avg_p,
       quantileState(0.1)(marginal_price_rs_kwh) AS p10,
       quantileState(0.9)(marginal_price_rs_kwh) AS p90,
       maxState(marginal_price_rs_kwh) AS max_p,
       countState() AS n
FROM raw.ismo_hourly_price
GROUP BY period, hour;

-- Plant month with capacity factor worked out on insert.
CREATE TABLE core.plant_month
(
    month            String,
    plant            String,
    fuel             LowCardinality(String),
    capacity_mw      Nullable(Float64),
    energy_gwh       Float64,
    fuel_cost_mln_rs Float64,
    hours            UInt16,
    capacity_factor  Nullable(Float64),
    fuel_rs_kwh      Nullable(Float64)
) ENGINE = MergeTree ORDER BY (month, fuel, plant);

CREATE MATERIALIZED VIEW core.mv_plant_month TO core.plant_month AS
SELECT month, plant, fuel, capacity_mw,
       ifNull(energy_kwh, 0) / 1e6 AS energy_gwh,
       ifNull(fuel_rs, 0) / 1e6 AS fuel_cost_mln_rs,
       toUInt16(toDayOfMonth(toLastDayOfMonth(toDate(concat(month, '-01')))) * 24) AS hours,
       if(capacity_mw > 0, ifNull(energy_kwh, 0) / (capacity_mw * 1000 * hours), NULL) AS capacity_factor,
       if(energy_kwh > 0, ifNull(fuel_rs, 0) / energy_kwh, NULL) AS fuel_rs_kwh
FROM raw.plant_month;
