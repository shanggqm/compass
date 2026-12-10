-- Read through the finance role in the frozen synthetic teaching database.
WITH entries AS (
    SELECT tenant_id, region_id, order_unit_id, recognized_at, entry_type::text,
           '收入'::text AS ledger, amount_cent::numeric / 100 AS net_revenue_yuan,
           0::numeric AS sales_cost_yuan
    FROM core.revenue_entry
    UNION ALL
    SELECT tenant_id, region_id, order_unit_id, recognized_at, entry_type::text,
           '成本', 0::numeric, amount_cent::numeric / 100
    FROM core.cost_entry
)
SELECT e.tenant_id, e.region_id, e.recognized_at,
       date_trunc('month', e.recognized_at AT TIME ZONE 'Asia/Shanghai')::date AS financial_month,
       g.geo_name AS region_name, c.channel_name, e.ledger, e.entry_type,
       e.net_revenue_yuan, e.sales_cost_yuan
FROM entries e
JOIN core.geo_area g ON g.tenant_id = e.tenant_id AND g.geo_id = e.region_id
JOIN core.order_unit u ON u.tenant_id = e.tenant_id AND u.order_unit_id = e.order_unit_id
JOIN core.order_header h ON h.tenant_id = u.tenant_id AND h.order_id = u.order_id
JOIN core.channel c ON c.tenant_id = h.tenant_id AND c.channel_id = h.channel_id;
