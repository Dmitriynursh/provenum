-- Сколько дней от оформления до отгрузки (отгруженные заказы).
select date_trunc('month', order_date)::date as month,
       round(avg(ship_date - order_date), 1) as avg_days
from orders
where ship_date is not null
group by 1
order by 1;
