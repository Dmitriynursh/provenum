-- СТАРЫЙ ОТЧЁТ, цифры завышены, не знаю почему (Ирина)
select to_char(o.order_date, 'YYYY-MM') as month,
       sum(o.total_amount)               as revenue
from orders o
join order_items i on i.order_id = o.order_id
group by 1
order by 1;
