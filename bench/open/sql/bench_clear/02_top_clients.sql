-- Топ клиентов за год. Группирую по названию, так короче.
select c.name, sum(o.total_amount) as revenue
from customers c
join orders o on o.customer_id = c.customer_id
where o.status <> 'cancelled'
  and o.order_date >= date '2023-01-01' and o.order_date < date '2024-01-01'
group by c.name
order by revenue desc
limit 10;
-- TODO: у двух клиентов одинаковое название, надо бы разобраться
