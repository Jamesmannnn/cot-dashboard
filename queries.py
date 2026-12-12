import math
import sqlite3
import pandas as pd

DB_PATH = "cot.db"

# Спільний аналітичний CTE-блок v2.0 (працює по всіх 5 групах кожного активу)
BASE_ANALYTICS_SQL = """
WITH base AS (
    SELECT
        c.asset,
        c.category,
        c.report_date,
        c.trader_group,
        c.open_interest,
        -- Повне вирівнювання для USD/JPY: шорт ф'ючерсу JPY = лонг пари USD/JPY
        CASE
            WHEN c.asset = 'USD/JPY' THEN c.short_pos
            ELSE c.long_pos
        END AS long_pos,
        CASE
            WHEN c.asset = 'USD/JPY' THEN c.long_pos
            ELSE c.short_pos
        END AS short_pos,
        CASE
            WHEN c.asset = 'USD/JPY' THEN c.short_pos - c.long_pos
            ELSE c.long_pos - c.short_pos
        END AS net_pos,
        p.close_price
    FROM cot_reports c
    LEFT JOIN weekly_prices p
        ON p.asset = c.asset
        AND p.price_date BETWEEN date(c.report_date, '-6 days') AND c.report_date
),
windowed AS (
    SELECT
        asset,
        category,
        report_date,
        trader_group,
        close_price,
        open_interest,
        long_pos,
        short_pos,
        net_pos,
        -- Тижневі зміни (менеджмент позицій: набір лонгів vs закриття шортів)
        open_interest - LAG(open_interest) OVER (
            PARTITION BY asset, trader_group
            ORDER BY report_date
        ) AS oi_change_1w,
        long_pos - LAG(long_pos) OVER (
            PARTITION BY asset, trader_group
            ORDER BY report_date
        ) AS long_change_1w,
        short_pos - LAG(short_pos) OVER (
            PARTITION BY asset, trader_group
            ORDER BY report_date
        ) AS short_change_1w,
        net_pos - LAG(net_pos) OVER (
            PARTITION BY asset, trader_group
            ORDER BY report_date
        ) AS net_change_1w,
        ROUND(100.0 * net_pos / NULLIF(open_interest, 0), 2) AS pct_oi,
        -- Ковзні статистики за 156 тижнів (3 роки)
        MIN(net_pos) OVER (
            PARTITION BY asset, trader_group
            ORDER BY report_date
            ROWS BETWEEN 155 PRECEDING AND CURRENT ROW
        ) AS min_156w,
        MAX(net_pos) OVER (
            PARTITION BY asset, trader_group
            ORDER BY report_date
            ROWS BETWEEN 155 PRECEDING AND CURRENT ROW
        ) AS max_156w,
        AVG(1.0 * net_pos) OVER (
            PARTITION BY asset, trader_group
            ORDER BY report_date
            ROWS BETWEEN 155 PRECEDING AND CURRENT ROW
        ) AS avg_156w,
        AVG(1.0 * net_pos * net_pos) OVER (
            PARTITION BY asset, trader_group
            ORDER BY report_date
            ROWS BETWEEN 155 PRECEDING AND CURRENT ROW
        ) AS avg_sq_156w,
        COUNT(*) OVER (
            PARTITION BY asset, trader_group
            ORDER BY report_date
            ROWS BETWEEN 155 PRECEDING AND CURRENT ROW
        ) AS window_weeks
    FROM base
),
metrics AS (
    SELECT
        asset,
        category,
        report_date,
        trader_group,
        close_price,
        open_interest,
        oi_change_1w,
        long_pos,
        long_change_1w,
        short_pos,
        short_change_1w,
        net_pos,
        net_change_1w,
        pct_oi,
        -- 3Y COT Index (0-100)
        CASE
            WHEN window_weeks = 156
            THEN ROUND(
                100.0 * (net_pos - min_156w) / NULLIF(max_156w - min_156w, 0),
                1
            )
            ELSE NULL
        END AS cot_index_3y,
        -- 3Y Z-Score: скільки стандартних відхилень від 3-річного середнього
        CASE
            WHEN window_weeks = 156
            THEN ROUND(
                (net_pos - avg_156w)
                / NULLIF(py_sqrt(MAX(0.0, avg_sq_156w - avg_156w * avg_156w)), 0),
                2
            )
            ELSE NULL
        END AS z_score_3y
    FROM windowed
),
final_metrics AS (
    SELECT
        *,
        ROUND(
            cot_index_3y - LAG(cot_index_3y) OVER (
                PARTITION BY asset, trader_group
                ORDER BY report_date
            ),
            1
        ) AS cot_index_change_1w,
        -- Автоматичний сигнал перекосу на базі 3Y COT Index
        CASE
            WHEN cot_index_3y IS NULL THEN NULL
            WHEN cot_index_3y >= 80 THEN 'Overbought'
            WHEN cot_index_3y <= 20 THEN 'Oversold'
            ELSE 'Neutral'
        END AS signal
    FROM metrics
)
"""


def _connect(db_path: str = DB_PATH) -> sqlite3.Connection:
    """Відкриває з'єднання SQLite і реєструє функцію квадратного кореня для Z-Score."""
    conn = sqlite3.connect(db_path)
    conn.create_function(
        "py_sqrt",
        1,
        lambda x: math.sqrt(x) if x is not None and x > 0 else None,
    )
    return conn


def get_available_dates(db_path: str = DB_PATH) -> list[str]:
    """Повертає всі дати з валідним 3Y COT Index (від найсвіжішої до старіших)."""
    sql = (
        BASE_ANALYTICS_SQL
        + """
        SELECT DISTINCT report_date
        FROM final_metrics
        WHERE cot_index_3y IS NOT NULL
        ORDER BY report_date DESC;
        """
    )
    with _connect(db_path) as conn:
        rows = conn.execute(sql).fetchall()
    return [r[0] for r in rows]


def get_asset_groups(asset: str, db_path: str = DB_PATH) -> list[str]:
    """Повертає 5 груп CFTC для активу в логічному порядку (від фондів до ритейлу)."""
    sql = """
        SELECT DISTINCT trader_group
        FROM cot_reports
        WHERE asset = ?
        ORDER BY
            CASE trader_group
                WHEN 'Leveraged Funds' THEN 1
                WHEN 'Managed Money' THEN 1
                WHEN 'Asset Managers' THEN 2
                WHEN 'Producers / Merchants' THEN 2
                WHEN 'Dealer Intermediary' THEN 3
                WHEN 'Swap Dealers' THEN 3
                WHEN 'Other Reportables' THEN 4
                WHEN 'Non-Reportables' THEN 5
                ELSE 6
            END;
    """
    with _connect(db_path) as conn:
        rows = conn.execute(sql, (asset,)).fetchall()
    return [r[0] for r in rows]


def get_screener_snapshot(
    report_date: str | None = None,
    db_path: str = DB_PATH,
) -> pd.DataFrame:
    """Повертає скринер по основній інституційній групі + позицію Retail (Non-Reportables)."""
    date_filter = "WHERE report_date = ?" if report_date else "WHERE rn = 1"
    params = (report_date,) if report_date else ()

    sql = (
        BASE_ANALYTICS_SQL
        + f"""
        , primary_inst AS (
            SELECT
                *,
                ROW_NUMBER() OVER (
                    PARTITION BY asset
                    ORDER BY report_date DESC
                ) AS rn
            FROM final_metrics
            WHERE (category = 'Forex' AND trader_group = 'Leveraged Funds')
               OR (category = 'Metals' AND trader_group = 'Managed Money')
        ),
        inst_slice AS (
            SELECT *
            FROM primary_inst
            {date_filter}
        ),
        retail_slice AS (
            SELECT
                asset,
                report_date,
                net_pos AS retail_net_pos,
                net_change_1w AS retail_change_1w,
                cot_index_3y AS retail_index_3y
            FROM final_metrics
            WHERE trader_group = 'Non-Reportables'
        )
        SELECT
            i.asset,
            i.category,
            i.report_date,
            i.trader_group,
            i.close_price,
            i.open_interest,
            i.oi_change_1w,
            i.net_pos,
            i.net_change_1w,
            i.pct_oi,
            i.cot_index_3y,
            i.cot_index_change_1w,
            i.z_score_3y,
            i.signal,
            r.retail_net_pos,
            r.retail_index_3y
        FROM inst_slice i
        LEFT JOIN retail_slice r
            ON r.asset = i.asset
            AND r.report_date = i.report_date
        ORDER BY i.category, i.asset;
        """
    )
    with _connect(db_path) as conn:
        return pd.read_sql_query(sql, conn, params=params)


def get_asset_history(
    asset: str,
    trader_group: str,
    only_valid_index: bool = True,
    db_path: str = DB_PATH,
) -> pd.DataFrame:
    """Повертає повну історію по вибраному активу та групі гравців."""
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
            long_change_1w,
            short_pos,
            short_change_1w,
            net_pos,
            net_change_1w,
            pct_oi,
            cot_index_3y,
            cot_index_change_1w,
            z_score_3y,
            signal
        FROM final_metrics
        WHERE asset = ?
          AND trader_group = ?
          {extra_filter}
        ORDER BY report_date ASC;
        """
    )
    with _connect(db_path) as conn:
        return pd.read_sql_query(sql, conn, params=(asset, trader_group))


def get_group_comparison(
    asset: str,
    group_a: str,
    group_b: str = "Non-Reportables",
    db_path: str = DB_PATH,
) -> pd.DataFrame:
    """Повертає синхронні ряди двох груп для графіка Sentiment Divergence."""
    sql = (
        BASE_ANALYTICS_SQL
        + """
        SELECT
            a.report_date,
            a.close_price,
            a.net_pos AS net_a,
            a.cot_index_3y AS index_a,
            b.net_pos AS net_b,
            b.cot_index_3y AS index_b,
            ROUND(a.cot_index_3y - b.cot_index_3y, 1) AS index_spread
        FROM final_metrics a
        INNER JOIN final_metrics b
            ON b.asset = a.asset
            AND b.report_date = a.report_date
        WHERE a.asset = ?
          AND a.trader_group = ?
          AND b.trader_group = ?
          AND a.cot_index_3y IS NOT NULL
        ORDER BY a.report_date ASC;
        """
    )
    with _connect(db_path) as conn:
        return pd.read_sql_query(sql, conn, params=(asset, group_a, group_b))


if __name__ == "__main__":
    pd.set_option("display.max_columns", None)
    pd.set_option("display.width", 160)

    print("=== СКРИНЕР v2.0 (останній тиждень) ===")
    print(get_screener_snapshot().to_string(index=False))

    print("\n=== ГРУПИ ДЛЯ EUR/USD ===")
    print(get_asset_groups("EUR/USD"))

    print("\n=== EUR/USD — Leveraged Funds (останні 3 тижні, Δ Long / Δ Short / Z-Score) ===")
    hist = get_asset_history("EUR/USD", "Leveraged Funds")
    cols = ["report_date", "close_price", "long_pos", "long_change_1w", "short_pos", "short_change_1w", "net_pos", "cot_index_3y", "z_score_3y", "signal"]
    print(hist[cols].tail(3).to_string(index=False))

    print("\n=== SENTIMENT DIVERGENCE: EUR/USD (Leveraged Funds vs Non-Reportables, останні 3 тижні) ===")
    print(get_group_comparison("EUR/USD", "Leveraged Funds", "Non-Reportables").tail(3).to_string(index=False))