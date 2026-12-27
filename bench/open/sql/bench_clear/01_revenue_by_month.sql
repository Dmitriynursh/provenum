-- Выручка по месяцам (Марат, для планёрки). Отменённые заказы не берём.
select date_trunc('month', o.order_date)::date as month,
       sum(i.line_amount)                       as revenue
from orders o
join order_items i on i.order_id = o.order_id
where o.status <> 'cancelled'
group by 1
order by 1;
