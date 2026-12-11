import sqlite3
import pandas as pd

DB_PATH = "cot.db"

# Спільний аналітичний CTE-блок: і скринер, і графіки, і таблиця 8 тижнів беруть дані звідси
BASE_ANALYTICS_SQL = """
WITH base AS (
    SELECT
        c.asset,
        c.report_date,
        c.trader_group,
        c.open_interest,
        c.long_pos,
        c.short_pos,
        p.close_price,
        -- Інверсія для USD/JPY: у CFTC ф'ючерс на JPY/USD,
        -- тому лонг єни = шорт пари USD/JPY
        CASE
            WHEN c.asset = 'USD/JPY' THEN c.short_pos - c.long_pos
            ELSE c.long_pos - c.short_pos
        END AS net_pos
    FROM cot_reports c
    LEFT JOIN weekly_prices p
        ON p.asset = c.asset
        AND p.price_date BETWEEN date(c.report_date, '-6 days') AND c.report_date
),
windowed AS (
    SELECT
        asset,
        report_date,
        trader_group,
        close_price,
        open_interest,
        long_pos,
        short_pos,
        net_pos,
        open_interest - LAG(open_interest) OVER (
            PARTITION BY asset
            ORDER BY report_date
        ) AS oi_change_1w,
        net_pos - LAG(net_pos) OVER (
            PARTITION BY asset
            ORDER BY report_date
        ) AS net_change_1w,
        ROUND(100.0 * net_pos / NULLIF(open_interest, 0), 2) AS pct_oi,
        MIN(net_pos) OVER (
            PARTITION BY asset
            ORDER BY report_date
            ROWS BETWEEN 155 PRECEDING AND CURRENT ROW
        ) AS min_156w,
        MAX(net_pos) OVER (
            PARTITION BY asset
            ORDER BY report_date
            ROWS BETWEEN 155 PRECEDING AND CURRENT ROW
        ) AS max_156w,
        COUNT(*) OVER (
            PARTITION BY asset
            ORDER BY report_date
            ROWS BETWEEN 155 PRECEDING AND CURRENT ROW
        ) AS window_weeks
    FROM base
),
metrics AS (
    SELECT
        asset,
        report_date,
        trader_group,
        close_price,
        open_interest,
        oi_change_1w,
        long_pos,
        short_pos,
        net_pos,
        net_change_1w,
        pct_oi,
        CASE
            WHEN window_weeks = 156
            THEN ROUND(
                100.0 * (net_pos - min_156w) / NULLIF(max_156w - min_156w, 0),
                1
            )
            ELSE NULL
        END AS cot_index_3y
    FROM windowed
),
final_metrics AS (
    SELECT
        *,
        -- Тижнева зміна 3Y COT Index (рахуємо в окремому CTE, бо віконні функції не можна вкладати)
        ROUND(
            cot_index_3y - LAG(cot_index_3y) OVER (
                PARTITION BY asset
                ORDER BY report_date
            ),
            1
        ) AS cot_index_change_1w
    FROM metrics
)
"""


def get_available_dates(db_path: str = DB_PATH) -> list[str]:
    """Повертає список усіх дат із валідним 3Y COT Index (від найсвіжішої до старіших)."""
    sql = (
        BASE_ANALYTICS_SQL
        + """
        SELECT DISTINCT report_date
        FROM final_metrics
        WHERE cot_index_3y IS NOT NULL
        ORDER BY report_date DESC;
        """
    )
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute(sql).fetchall()
    return [r[0] for r in rows]


def get_screener_snapshot(
    report_date: str | None = None,
    db_path: str = DB_PATH,
) -> pd.DataFrame:
    """Повертає зріз скринера на вибрану дату (або на найсвіжіший звіт, якщо дата не задана)."""
    if report_date:
        sql = (
            BASE_ANALYTICS_SQL
            + """
            SELECT
                asset,
                report_date,
                trader_group,
                close_price,
                open_interest,
                oi_change_1w,
                net_pos,
                net_change_1w,
                pct_oi,
                cot_index_3y,
                cot_index_change_1w
            FROM final_metrics
            WHERE report_date = ?
            ORDER BY asset;
            """
        )
        with sqlite3.connect(db_path) as conn:
            return pd.read_sql_query(sql, conn, params=(report_date,))

    sql = (
        BASE_ANALYTICS_SQL
        + """
        , ranked AS (
            SELECT
                *,
                ROW_NUMBER() OVER (
                    PARTITION BY asset
                    ORDER BY report_date DESC
                ) AS rn
            FROM final_metrics
        )
        SELECT
            asset,
            report_date,
            trader_group,
            close_price,
            open_interest,
            oi_change_1w,
            net_pos,
            net_change_1w,
            pct_oi,
            cot_index_3y,
            cot_index_change_1w
        FROM ranked
        WHERE rn = 1
        ORDER BY asset;
        """
    )
    with sqlite3.connect(db_path) as conn:
        return pd.read_sql_query(sql, conn)


def get_asset_history(
    asset: str,
    only_valid_index: bool = True,
    db_path: str = DB_PATH,
) -> pd.DataFrame:
    """Повертає історичний ряд по одному активу для графіків і таблиці останніх тижнів."""
    extra_filter = "AND cot_index_3y IS NOT NULL" if only_valid_index else ""
    sql = (
        BASE_ANALYTICS_SQL
        + f"""
        SELECT
            report_date,
            close_price,
            open_interest,
            oi_change_1w,
            long_pos,
            short_pos,
            net_pos,
            net_change_1w,
            pct_oi,
            cot_index_3y,
            cot_index_change_1w
        FROM final_metrics
        WHERE asset = ?
        {extra_filter}
        ORDER BY report_date ASC;
        """
    )
    with sqlite3.connect(db_path) as conn:
        return pd.read_sql_query(sql, conn, params=(asset,))