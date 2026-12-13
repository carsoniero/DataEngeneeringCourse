-- У каждой валюты ровно одна актуальная версия. Возвращённые строки = нарушения.
select char_code, count(*) filter (where is_current) as current_versions
from {{ ref('dim_currency_scd2') }}
group by char_code
having count(*) filter (where is_current) <> 1
