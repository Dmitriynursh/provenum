-- Оборот по покупателям. Не сходится с бухгалтерией на 20-30 процентов.
select k.naim, sum(d.summa)
from dok d
join dok_str s on s.dok = d.id
join spr_ktr k on k.id = d.ktr
where d.vid = 2
group by k.naim;
