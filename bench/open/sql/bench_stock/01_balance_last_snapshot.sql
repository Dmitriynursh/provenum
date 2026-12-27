-- Остаток по складам на последнюю дату снимка. Снимки лежат на конец каждого месяца,
-- поэтому берём одну дату, а не сумму по всем.
select w.name, sum(b.qty) as qty
from stock_balance b
join warehouses w on w.wh_id = b.wh_id
where b.as_of = (select max(as_of) from stock_balance)
group by w.name
order by w.name;
