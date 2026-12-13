-- STG: типизированная обёртка над CLEAN. Добавляет курс за 1 единицу и момент последнего изменения строки.
select
    date_req,
    char_code,
    num_code,
    nominal,
    name,
    value,
    -- Value задан за nominal единиц (например, за 100 JPY), поэтому для сравнения валют считаем курс за единицу
    round(value / nominal, 6)               as rate_per_unit,
    greatest(loaded_at, updated_at)         as source_changed_at
from {{ source('cbr', 'valute_course') }}
