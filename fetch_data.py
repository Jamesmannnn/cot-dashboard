from datetime import date, timedelta
import sqlite3
import requests
import yfinance as yf

DB_PATH = "cot.db"
WEEKS_TO_FETCH = 300  # 156 тижнів на вікно 3Y COT Index + ~144 тижні запасу

# Мапінг усіх 5 груп учасників для кожного типу звіту CFTC
REPORT_TYPES = {
    "TFF": {
        "url": "https://publicreporting.cftc.gov/resource/gpe5-46if.json",
        "groups": {
            "Leveraged Funds": ("lev_money_positions_long", "lev_money_positions_short"),
            "Asset Managers": ("asset_mgr_positions_long", "asset_mgr_positions_short"),
            "Dealer Intermediary": ("dealer_positions_long_all", "dealer_positions_short_all"),
            "Other Reportables": ("other_rept_positions_long", "other_rept_positions_short"),
            "Non-Reportables": ("nonrept_positions_long_all", "nonrept_positions_short_all"),
        },
    },
    "Disaggregated": {
        "url": "https://publicreporting.cftc.gov/resource/72hh-3qpy.json",
        "groups": {
            "Managed Money": ("m_money_positions_long_all", "m_money_positions_short_all"),
            "Producers / Merchants": ("prod_merc_positions_long", "prod_merc_positions_short"),
            # У CFTC API в полі шортів Swap Dealers реально стоїть подвійне підкреслення (__)
            "Swap Dealers": ("swap_positions_long_all", "swap__positions_short_all"),
            "Other Reportables": ("other_rept_positions_long", "other_rept_positions_short"),
            "Non-Reportables": ("nonrept_positions_long_all", "nonrept_positions_short_all"),
        },
    },
}

# Конфігурація активів: мінімум дублювання, легко масштабувати
ASSETS = {
    "EUR/USD": {"report_type": "TFF", "category": "Forex", "code": "099741", "ticker": "EURUSD=X"},
    "GBP/USD": {"report_type": "TFF", "category": "Forex", "code": "096742", "ticker": "GBPUSD=X"},
    "USD/JPY": {"report_type": "TFF", "category": "Forex", "code": "097741", "ticker": "JPY=X"},
    "XAU/USD": {"report_type": "Disaggregated", "category": "Metals", "code": "088691", "ticker": "GC=F"},
    "XAG/USD": {"report_type": "Disaggregated", "category": "Metals", "code": "084691", "ticker": "SI=F"},
}


def init_db(conn: sqlite3.Connection) -> None:
    """Створює таблиці v2.0; автоматично мігрує стару схему v1.0 без ручного видалення cot.db."""
    existing_cols = {
        row[1] for row in conn.execute("PRAGMA table_info(cot_reports)").fetchall()
    }
    if existing_cols and "category" not in existing_cols:
        conn.execute("DROP TABLE cot_reports")

    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS cot_reports (
            asset         TEXT NOT NULL,
            category      TEXT NOT NULL,
            report_date   TEXT NOT NULL,
            trader_group  TEXT NOT NULL,
            open_interest INTEGER NOT NULL,
            long_pos      INTEGER NOT NULL,
            short_pos     INTEGER NOT NULL,
            PRIMARY KEY (asset, report_date, trader_group)
        );

        CREATE TABLE IF NOT EXISTS weekly_prices (
            asset         TEXT NOT NULL,
            price_date    TEXT NOT NULL,
            close_price   REAL NOT NULL,
            PRIMARY KEY (asset, price_date)
        );
        """
    )


def _to_int(value) -> int:
    """Безпечно конвертує рядки Socrata API (включно з None / '123.0') у ціле число."""
    if value is None or value == "":
        return 0
    return int(float(value))


def fetch_cftc_asset(asset_name: str, cfg: dict) -> list[tuple]:
    """За один запит до CFTC API розкладає тижневий звіт на 5 рядків (по одному на групу)."""
    report_cfg = REPORT_TYPES[cfg["report_type"]]
    params = {
        "cftc_contract_market_code": cfg["code"],
        "$order": "report_date_as_yyyy_mm_dd DESC",
        "$limit": WEEKS_TO_FETCH,
    }

    response = requests.get(report_cfg["url"], params=params, timeout=20)
    response.raise_for_status()
    rows = response.json()

    records = []
    for row in rows:
        report_date = row["report_date_as_yyyy_mm_dd"][:10]
        oi = _to_int(row.get("open_interest_all"))

        for group_name, (long_col, short_col) in report_cfg["groups"].items():
            long_pos = _to_int(row.get(long_col))
            short_pos = _to_int(row.get(short_col))
            records.append(
                (asset_name, cfg["category"], report_date, group_name, oi, long_pos, short_pos)
            )

    return records


def load_all_cftc(conn: sqlite3.Connection) -> None:
    """Збирає дані CFTC по всіх активах і всіх групах та зберігає у cot_reports."""
    sql = """
        INSERT OR REPLACE INTO cot_reports
            (asset, category, report_date, trader_group, open_interest, long_pos, short_pos)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """

    for asset_name, cfg in ASSETS.items():
        records = fetch_cftc_asset(asset_name, cfg)
        conn.executemany(sql, records)
        print(f"[CFTC] {asset_name}: завантажено {len(records)} записів (5 груп)")

    conn.commit()


def get_price_start_date(conn: sqlite3.Connection) -> str:
    """Бере найранішу дату з cot_reports із запасом 7 днів."""
    min_date_str = conn.execute("SELECT MIN(report_date) FROM cot_reports").fetchone()[0]
    start_date = date.fromisoformat(min_date_str) - timedelta(days=7)
    return start_date.isoformat()


def fetch_weekly_prices(asset_name: str, ticker: str, start_date: str) -> list[tuple]:
    """Завантажує тижневі ціни закриття з Yahoo Finance."""
    df = yf.Ticker(ticker).history(start=start_date, interval="1wk")
    df = df.dropna(subset=["Close"])

    records = []
    for dt, row in df.iterrows():
        price_date = dt.strftime("%Y-%m-%d")
        close_price = round(float(row["Close"]), 5)
        records.append((asset_name, price_date, close_price))

    return records


def load_all_prices(conn: sqlite3.Connection) -> None:
    """Збирає тижневі ціни по всіх активах і зберігає у weekly_prices."""
    start_date = get_price_start_date(conn)
    sql = """
        INSERT OR REPLACE INTO weekly_prices (asset, price_date, close_price)
        VALUES (?, ?, ?)
    """

    for asset_name, cfg in ASSETS.items():
        records = fetch_weekly_prices(asset_name, cfg["ticker"], start_date)
        conn.executemany(sql, records)
        print(f"[YF]   {asset_name} ({cfg['ticker']}): завантажено {len(records)} тижнів")

    conn.commit()


def verify_db(conn: sqlite3.Connection) -> None:
    """Перевірка вмісту cot.db після міграції на v2.0."""
    print("\n--- Перевірка cot_reports (v2.0) ---")
    for row in conn.execute(
        """
        SELECT
            asset,
            category,
            COUNT(DISTINCT trader_group) AS groups_cnt,
            COUNT(DISTINCT report_date) AS weeks_cnt,
            COUNT(*) AS total_rows,
            MAX(report_date) AS last_date
        FROM cot_reports
        GROUP BY asset, category
        ORDER BY category, asset
        """
    ):
        print(
            f"{row[0]:8} ({row[1]:6}) | груп: {row[2]} | тижнів: {row[3]} "
            f"| рядків: {row[4]} | останній: {row[5]}"
        )

    print("\n--- Перевірка останнього звіту по групах (EUR/USD) ---")
    for row in conn.execute(
        """
        SELECT trader_group, long_pos, short_pos, (long_pos - short_pos) AS net
        FROM cot_reports
        WHERE asset = 'EUR/USD'
          AND report_date = (SELECT MAX(report_date) FROM cot_reports WHERE asset = 'EUR/USD')
        ORDER BY trader_group
        """
    ):
        print(f"{row[0]:22} | Long: {row[1]:>7,} | Short: {row[2]:>7,} | Net: {row[3]:>+8,}")


if __name__ == "__main__":
    with sqlite3.connect(DB_PATH) as conn:
        init_db(conn)
        load_all_cftc(conn)
        load_all_prices(conn)
        verify_db(conn)