-- Остаток по местам хранения. Место — это пара (wh_id, loc_id): номера мест повторяются на разных складах.
select w.name as sklad, l.loc_name, sum(b.qty) as qty
from stock_balance b
join locations l on l.wh_id = b.wh_id and l.loc_id = b.loc_id
join warehouses w on w.wh_id = b.wh_id
where b.as_of = date '2025-06-30'
group by w.name, l.loc_name
order by qty desc;
