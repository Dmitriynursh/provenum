-- Сверка платежей с заказами. Выписку банка иногда загружают дважды: тогда одинаковый payment_ref
-- встречается в двух строках. Считаем такие строки один раз.
select o.order_id,
       o.total_amount,
       (select sum(amount)
          from (select distinct payment_ref, amount from payments p where p.order_id = o.order_id) d) as paid
from orders o
where o.status = 'shipped'
  and o.order_date >= date '2023-06-01' and o.order_date < date '2023-07-01';
