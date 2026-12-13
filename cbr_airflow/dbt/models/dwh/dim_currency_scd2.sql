{{ config(materialized='table') }}

/*
  SCD2-справочник валют. Бизнес-ключ: char_code. Отслеживаемые атрибуты: num_code, nominal, name.

  Граница истории — бизнес-дата date_req (дата курсов ЦБ), а не время загрузки.
  Интервал полуоткрытый: [valid_from, valid_to). Актуальная версия: valid_to = 9999-12-31, is_current = true.

  Как строится: для каждой валюты наблюдения упорядочиваются по date_req, смена набора атрибутов
  относительно предыдущего наблюдения начинает новую версию (gaps-and-islands).
  Модель пересобирается целиком и детерминирована, поэтому:
    - повторный запуск на тех же данных даёт тот же результат, лишних версий не появляется;
    - опоздавшая дата или пересмотр прошлых курсов автоматически встают на своё место в истории.
  Удаления: исчезновение валюты из выдачи за дату версий не закрывает (см. README), last_seen_date показывает,
  когда валюта наблюдалась в последний раз.
*/
with observations as (

    select char_code, date_req, num_code, nominal, name
    from {{ ref('stg_valute_course') }}

),

flagged as (

    select
        *,
        case
            when lag(date_req) over w is null then 1
            when (lag(num_code) over w, lag(nominal) over w, lag(name) over w)
                 is distinct from (num_code, nominal, name) then 1
            else 0
        end as is_change
    from observations
    window w as (partition by char_code order by date_req)

),

numbered as (

    select *, sum(is_change) over (partition by char_code order by date_req) as version_no
    from flagged

),

versions as (

    select
        char_code,
        version_no,
        num_code,
        nominal,
        name,
        min(date_req)  as valid_from,
        max(date_req)  as last_seen_date,
        count(*)       as observed_days
    from numbered
    group by char_code, version_no, num_code, nominal, name

)

select
    md5(char_code || '|' || valid_from::text)                                        as currency_key,   -- стабильный суррогатный ключ
    char_code,
    num_code,
    nominal,
    name,
    version_no,
    valid_from,
    coalesce(lead(valid_from) over (partition by char_code order by valid_from),
             date '9999-12-31')                                                       as valid_to,
    lead(valid_from) over (partition by char_code order by valid_from) is null        as is_current,
    last_seen_date,
    observed_days
from versions
