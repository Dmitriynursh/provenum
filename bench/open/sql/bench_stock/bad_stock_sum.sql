-- Общий остаток за год. Не сходится с отчётом склада!!
select sum(qty) from stock_balance where as_of >= date '2024-01-01' and as_of < date '2025-01-01';
