DROP SCHEMA IF EXISTS dds_fx CASCADE;
CREATE SCHEMA dds_fx;

CREATE TABLE dds_fx.dim_currency (
    currency_code text PRIMARY KEY,           -- ISO: USD, EUR...
    cbr_id        text NOT NULL,              -- R01235
    currency_name text NOT NULL,
    nominal       int  NOT NULL CHECK (nominal > 0)   -- за сколько единиц опубликован курс
);
CREATE TABLE dds_fx.fact_rate (
    rate_date     date          NOT NULL,
    currency_code text          NOT NULL REFERENCES dds_fx.dim_currency,
    value         numeric(14,4) NOT NULL,     -- руб. за nominal единиц
    loaded_at     timestamptz   NOT NULL DEFAULT now(),
    PRIMARY KEY (rate_date, currency_code)
);
