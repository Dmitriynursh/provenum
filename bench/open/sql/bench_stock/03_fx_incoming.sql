-- Приходы в тенге. Суммы в movements лежат в разных валютах (колонка currency),
-- курс берём на первое число месяца движения.
select date_trunc('month', m.mv_date)::date as mes,
       sum(m.amount * r.rate_to_kzt)          as kzt
from movements m
join fx_rates r on r.currency = m.currency and r.rate_date = date_trunc('month', m.mv_date)::date
where m.mv_type = 'in'
group by 1
order by 1;
