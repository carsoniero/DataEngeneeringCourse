{{ config(
    materialized='incremental',
    unique_key='rate_key',
    incremental_strategy='delete+insert',
    post_hook="delete from {{ this }} f where not exists (select 1 from {{ ref('stg_valute_course') }} s where s.date_req = f.date_req and s.char_code = f.char_code)"
) }}

/*
  Факт: курс валюты за дату. Инкремент идёт по моменту изменения строки в CLEAN (source_changed_at):
  подхватываются и новые даты, и опоздавшие, и пересмотренные. delete+insert по rate_key заменяет
  строки без дублей. Строки, удалённые из CLEAN (валюта пропала из пересмотренной даты), убирает post_hook.
  Оператор >= (а не >) безопасен: повторная обработка граничных строк даёт тот же результат.
*/
select
    md5(date_req::text || '|' || char_code) as rate_key,
    date_req,
    char_code,
    nominal,
    value,
    rate_per_unit,
    source_changed_at
from {{ ref('stg_valute_course') }}

{% if is_incremental() %}
where source_changed_at >= (select coalesce(max(source_changed_at), timestamptz '1900-01-01') from {{ this }})
{% endif %}
