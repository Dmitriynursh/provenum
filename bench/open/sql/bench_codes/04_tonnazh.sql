-- Тоннаж закупок по группе материалов. Единицы в spr_mat.ed: 1 шт, 2 кг, 3 т.
-- Тут я все привёл к тоннам, но для штучных позиций получается ерунда, смотреть только grp = 1.
select m.grp,
       sum(case m.ed when 2 then s.kol / 1000.0 else s.kol end) as tonn
from dok d
join dok_str s on s.dok = d.id
join spr_mat m on m.id = s.mat
where d.vid = 1 and d.sost = 1
group by m.grp;
