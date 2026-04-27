"""
Sales Analytics MCP Server
Exposes narrow, safe tools for querying the sales Postgres database.
"""
import os
import json
import logging
from decimal import Decimal
from datetime import date, datetime
from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row
from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP

load_dotenv()

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("sales-mcp")

DATABASE_URL = os.environ["DATABASE_URL"]
QUERY_TIMEOUT = int(os.getenv("QUERY_TIMEOUT_SECONDS", "10"))
MAX_ROWS = int(os.getenv("MAX_RESULT_ROWS", "10000"))

mcp = FastMCP("sales-analytics", host="127.0.0.1", port=8765)

def json_safe(obj):
    """Convert database types to JSON-serializable forms."""
    if isinstance(obj, (Decimal,)):
        return float(obj)
    if isinstance(obj, (date, datetime)):
        return obj.isoformat()
    return obj


@contextmanager
def get_conn():
    conn = psycopg.connect(DATABASE_URL, row_factory=dict_row)
    try:
        with conn.cursor() as cur:
            cur.execute(f"SET statement_timeout = {QUERY_TIMEOUT * 1000}")
        yield conn
    finally:
        conn.close()


def run_query(sql: str, params: tuple = ()):
    """Run a parameterized query and return rows as a list of dicts."""
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            rows = cur.fetchmany(MAX_ROWS)
            return [{k: json_safe(v) for k, v in r.items()} for r in rows]


# ----- TOOL DEFINITIONS -----
# Each tool is a narrow, parameterized function. Claude can only call these;
# it cannot run arbitrary SQL. Add more tools as your needs grow.

@mcp.tool()
def list_tables() -> str:
    """List all tables available in the sales database with their columns.
    Use this first to understand what data is available."""
    sql = """
        SELECT table_name, column_name, data_type
        FROM information_schema.columns
        WHERE table_schema = 'public'
        ORDER BY table_name, ordinal_position
    """
    rows = run_query(sql)
    # Group by table for readability
    tables = {}
    for r in rows:
        tables.setdefault(r["table_name"], []).append(
            f"{r['column_name']} ({r['data_type']})"
        )
    return json.dumps(tables, indent=2)


@mcp.tool()
def get_sales_summary(start_date: str, end_date: str) -> str:
    """Get total sales revenue, order count, and average order value for a date range.
    
    Args:
        start_date: ISO date string, e.g. '2025-01-01'
        end_date: ISO date string, e.g. '2025-01-31'
    """
    sql = """
        SELECT
            COUNT(*) AS order_count,
            COALESCE(SUM(net_total_gbp), 0) AS total_revenue,
            COALESCE(AVG(net_total_gbp), 0) AS avg_order_value
        FROM sales
        WHERE order_date >= %s AND order_date <= %s
    """
    rows = run_query(sql, (start_date, end_date))
    return json.dumps(rows[0] if rows else {}, indent=2)


@mcp.tool()
def get_top_products(start_date: str, end_date: str, limit: int = 10) -> str:
    """Get the top-selling products by revenue in a date range.
    
    Args:
        start_date: ISO date string
        end_date: ISO date string
        limit: how many products to return (default 10, max 50)
    """
    limit = min(max(1, limit), 50)
    sql = """
        SELECT
            item,
            SUM(qty) AS units_sold,
            SUM(net_total_gbp) AS revenue
        FROM sales
        WHERE order_date >= %s AND order_date <= %s
        GROUP BY item
        ORDER BY revenue DESC
        LIMIT %s
    """
    rows = run_query(sql, (start_date, end_date, limit))
    return json.dumps(rows, indent=2)


@mcp.tool()
def get_sales_by_region(start_date: str, end_date: str) -> str:
    """Get sales totals grouped by region for a date range.
    
    Args:
        start_date: ISO date string
        end_date: ISO date string
    """
    sql = """
        SELECT
            COALESCE(city, 'Unknown') AS region,
            COUNT(DISTINCT order_no) AS order_count,
            SUM(net_total_gbp) AS revenue
        FROM sales
        WHERE order_date >= %s AND order_date <= %s
        GROUP BY region
        ORDER BY revenue DESC
    """
    rows = run_query(sql, (start_date, end_date))
    return json.dumps(rows, indent=2)


@mcp.tool()
def get_daily_trend(start_date: str, end_date: str) -> str:
    """Get daily revenue totals for a date range, useful for trend analysis.
    
    Args:
        start_date: ISO date string
        end_date: ISO date string
    """
    sql = """
        SELECT
            order_date::date AS day,
            COUNT(*) AS orders,
            SUM(net_total_gbp) AS revenue
        FROM sales
        WHERE order_date >= %s AND order_date <= %s
        GROUP BY order_date::date
        ORDER BY day
    """
    rows = run_query(sql, (start_date, end_date))
    return json.dumps(rows, indent=2)


if __name__ == "__main__":
    log.info("Starting sales MCP server")
    mcp.run(transport="streamable-http")