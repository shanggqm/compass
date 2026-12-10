"""Install one authorized posting snapshot in a frozen synthetic teaching database."""

import os
from pathlib import Path

import psycopg
from psycopg import sql

IDENTITY = """
    SELECT current_database(), oid, inet_server_addr()::text, inet_server_port()
    FROM pg_database WHERE datname = current_database()
"""
CREATE_TABLE = """
    CREATE TABLE course_finance_sample.postings (
        tenant_id smallint NOT NULL, region_id bigint NOT NULL,
        recognized_at timestamptz NOT NULL, financial_month date NOT NULL,
        region_name text NOT NULL, channel_name text NOT NULL,
        ledger text NOT NULL, entry_type text NOT NULL,
        net_revenue_yuan numeric NOT NULL, sales_cost_yuan numeric NOT NULL
    )
"""
MONTHLY_TABLE = """
    CREATE TABLE course_finance_sample.channel_monthly (
        tenant_id smallint NOT NULL, region_id bigint NOT NULL, financial_month date NOT NULL,
        region_name text NOT NULL, channel_name text NOT NULL,
        net_revenue_yuan numeric NOT NULL, sales_cost_yuan numeric NOT NULL,
        gross_profit_yuan numeric NOT NULL, region_net_revenue_yuan numeric NOT NULL,
        region_gross_profit_yuan numeric NOT NULL, contribution_pct numeric,
        region_margin_pct numeric
    )
"""
POLICY = """
    CREATE POLICY scoped_finance ON {} FOR SELECT
    USING (sec.allowed(tenant_id, region_id)
        AND has_column_privilege(current_user, 'core.cost_entry', 'amount_cent', 'SELECT')
        AND has_column_privilege(current_user, 'core.revenue_entry', 'amount_cent', 'SELECT'))
"""


def connect(variable: str) -> psycopg.Connection:
    url = os.environ[variable].replace("postgresql+psycopg://", "postgresql://", 1)
    return psycopg.connect(url)


def populate(source, target, name, query, finance_role, description) -> int:
    table = sql.Identifier("course_finance_sample", name)
    target.execute(sql.SQL("REVOKE ALL ON {} FROM PUBLIC").format(table))
    with (
        source.cursor().copy(f"COPY ({query}) TO STDOUT") as reader,
        target.cursor().copy(sql.SQL("COPY {} FROM STDIN").format(table)) as writer,
    ):
        for block in reader:
            writer.write(block)
    count = target.execute(sql.SQL("SELECT count(*) FROM {}").format(table)).fetchone()[0]
    if not count:
        raise ValueError(f"The finance role returned no data for {name}.")
    target.execute(sql.SQL("ALTER TABLE {} ENABLE ROW LEVEL SECURITY").format(table))
    target.execute(sql.SQL("ALTER TABLE {} FORCE ROW LEVEL SECURITY").format(table))
    target.execute(sql.SQL(POLICY).format(table))
    target.execute(sql.SQL("COMMENT ON TABLE {} IS {}").format(table, sql.Literal(description)))
    target.execute(sql.SQL("GRANT SELECT ON {} TO {}").format(table, finance_role))
    target.execute(sql.SQL("ANALYZE {}").format(table))
    return count


def read_sql(name: str) -> str:
    return Path(__file__).with_name(name).read_text().strip().removesuffix(";")


def install_monthly(source, target, finance_role) -> int:
    target.execute(MONTHLY_TABLE)
    query = f"WITH postings AS ({read_sql('ledger.sql')}) {read_sql('monthly.sql')}"
    return populate(
        source,
        target,
        "channel_monthly",
        query,
        finance_role,
        "授权合成财务月报。每行一个地区的一个渠道、本月已确认净收入与销售成本以元计。"
        "contribution_pct 是该渠道对本月地区毛利率的贡献占比，"
        "region_margin_pct 是本月地区净毛利率。",
    )


def main() -> None:
    with (
        connect("RETAIL_TEACHING_FINANCE_URL") as source,
        connect("RETAIL_TEACHING_OWNER_URL") as target,
    ):
        source.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        if source.execute(IDENTITY).fetchone() != target.execute(IDENTITY).fetchone():
            raise ValueError("Both connections must use the same synthetic teaching database.")
        reader_role, can_bypass = source.execute(
            "SELECT rolname, rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = session_user"
        ).fetchone()
        if can_bypass or reader_role == target.execute("SELECT session_user").fetchone()[0]:
            raise ValueError("Use a separate finance reader subject to row-level security.")
        finance_role = sql.Identifier(reader_role)
        target.execute("CREATE SCHEMA course_finance_sample")
        target.execute("REVOKE ALL ON SCHEMA course_finance_sample FROM PUBLIC")
        target.execute(CREATE_TABLE)
        count = populate(
            source,
            target,
            "postings",
            read_sql("ledger.sql"),
            finance_role,
            "按上海财务确认月记录的授权合成分录，每行一笔收入或成本。金额单位为元，冲回为负。",
        )
        monthly_count = install_monthly(source, target, finance_role)
        target.execute(
            sql.SQL("GRANT USAGE ON SCHEMA course_finance_sample TO {}").format(finance_role)
        )
    print(f"Installed {count} authorized postings and {monthly_count} monthly channel rows.")


if __name__ == "__main__":
    main()
