-- Версии идут встык: valid_to закрытой версии равен valid_from следующей (нет дыр в истории).
select char_code, valid_from, valid_to, next_from
from (
    select char_code, valid_from, valid_to,
           lead(valid_from) over (partition by char_code order by valid_from) as next_from
    from {{ ref('dim_currency_scd2') }}
) t
where valid_to <> date '9999-12-31' and valid_to is distinct from next_from
