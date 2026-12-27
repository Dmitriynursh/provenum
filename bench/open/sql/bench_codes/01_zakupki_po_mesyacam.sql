-- Закупки по месяцам. vid=1 — приход, sost=1 — проведён (черновики и удалённые не берём).
-- Деньги считаем по dt2 (дата проведения), не по dt1.
select date_trunc('month', dt2)::date as mes, sum(summa) as itogo
from dok
where vid = 1 and sost = 1
group by 1
order by 1;
