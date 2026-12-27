-- Дубли в справочнике контрагентов: один ИНН, несколько записей.
select inn, count(*) as n, string_agg(naim, ' | ') as names
from spr_ktr
where tip = 1
group by inn
having count(*) > 1
order by n desc;
