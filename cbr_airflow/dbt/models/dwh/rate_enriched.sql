{{ config(materialized='view') }}

-- Point-in-time join: каждому курсу сопоставляется версия справочника, действовавшая на дату курса.
-- Вид, а не таблица: всегда согласован с историей и не устаревает, если история переписана задним числом.
select
    f.date_req,
    f.char_code,
    d.currency_key,
    d.name,
    d.version_no,
    f.nominal,
    f.value,
    f.rate_per_unit
from {{ ref('fct_currency_rate_daily') }} f
join {{ ref('dim_currency_scd2') }} d
  on d.char_code = f.char_code
 and f.date_req >= d.valid_from
 and f.date_req <  d.valid_to
