-- "postings" is the authorized ledger result in the same read-only snapshot.
, totals AS (
    SELECT tenant_id, region_id, financial_month, region_name, channel_name,
           sum(net_revenue_yuan) AS net_revenue_yuan,
           sum(sales_cost_yuan) AS sales_cost_yuan
    FROM postings
    GROUP BY tenant_id, region_id, financial_month, region_name, channel_name
), regional AS (
    SELECT *, net_revenue_yuan - sales_cost_yuan AS gross_profit_yuan,
           sum(net_revenue_yuan) OVER region_month AS region_net_revenue_yuan,
           sum(net_revenue_yuan - sales_cost_yuan) OVER region_month AS region_gross_profit_yuan
    FROM totals
    WINDOW region_month AS (PARTITION BY tenant_id, region_id, financial_month)
)
SELECT tenant_id, region_id, financial_month, region_name, channel_name,
       net_revenue_yuan, sales_cost_yuan, gross_profit_yuan,
       region_net_revenue_yuan, region_gross_profit_yuan,
       100 * gross_profit_yuan / nullif(region_net_revenue_yuan, 0) AS contribution_pct,
       100 * region_gross_profit_yuan / nullif(region_net_revenue_yuan, 0) AS region_margin_pct
FROM regional;
