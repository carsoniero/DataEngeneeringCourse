-- Интервалы версий одной валюты не пересекаются.
select a.char_code, a.valid_from, a.valid_to, b.valid_from as other_from, b.valid_to as other_to
from {{ ref('dim_currency_scd2') }} a
join {{ ref('dim_currency_scd2') }} b
  on a.char_code = b.char_code
 and a.currency_key <> b.currency_key
 and a.valid_from < b.valid_to
 and b.valid_from < a.valid_to
