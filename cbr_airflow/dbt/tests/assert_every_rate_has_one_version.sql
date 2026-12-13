-- Point-in-time join не теряет и не размножает курсы: строк в rate_enriched ровно столько, сколько в факте.
select 1
where (select count(*) from {{ ref('rate_enriched') }}) <> (select count(*) from {{ ref('fct_currency_rate_daily') }})
