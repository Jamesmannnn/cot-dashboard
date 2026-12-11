from datetime import date, timedelta
import sqlite3
import requests
import yfinance as yf

DB_PATH = "cot.db"
WEEKS_TO_FETCH = 300  # 156 тижнів на вікно 3Y COT Index + ~144 тижні запасу для графіка

# Конфігурація активів: CFTC + Yahoo Finance в одному місці
ASSETS = {
    "EUR/USD": {
        "url": "https://publicreporting.cftc.gov/resource/gpe5-46if.json",
        "code": "099741",
        "group": "Leveraged Funds",
        "long_col": "lev_money_positions_long",
        "short_col": "lev_money_positions_short",
        "ticker": "EURUSD=X",
    },
    "USD/JPY": {
        "url": "https://publicreporting.cftc.gov/resource/gpe5-46if.json",
        "code": "097741",
        "group": "Leveraged Funds",
        "long_col": "lev_money_positions_long",
        "short_col": "lev_money_positions_short",
        "ticker": "JPY=X",
    },
    "XAU/USD": {
        "url": "https://publicreporting.cftc.gov/resource/72hh-3qpy.json",
        "code": "088691",
        "group": "Managed Money",
        "long_col": "m_money_positions_long_all",
        "short_col": "m_money_positions_short_all",
        "ticker": "GC=F",
    },
    "GBP/USD": {
        "url": "https://publicreporting.cftc.gov/resource/gpe5-46if.json",
        "code": "096742",
        "group": "Leveraged Funds",
        "long_col": "lev_money_positions_long",
        "short_col": "lev_money_positions_short",
        "ticker": "GBPUSD=X",
    },
    "XAG/USD": {
        "url": "https://publicreporting.cftc.gov/resource/72hh-3qpy.json",
        "code": "084691",
        "group": "Managed Money",
        "long_col": "m_money_positions_long_all",
        "short_col": "m_money_positions_short_all",
        "ticker": "SI=F",
    },
}


def init_db(conn: sqlite3.Connection) -> None:
    """Створює таблиці у cot.db, якщо їх ще не існує."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS cot_reports (
            asset         TEXT NOT NULL,
            report_date   TEXT NOT NULL,
            trader_group  TEXT NOT NULL,
            open_interest INTEGER NOT NULL,
            long_pos      INTEGER NOT NULL,
            short_pos     INTEGER NOT NULL,
            PRIMARY KEY (asset, report_date)
        );

        CREATE TABLE IF NOT EXISTS weekly_prices (
            asset         TEXT NOT NULL,
            price_date    TEXT NOT NULL,
            close_price   REAL NOT NULL,
            PRIMARY KEY (asset, price_date)
        );
        """
    )


def fetch_cftc_asset(asset_name: str, cfg: dict) -> list[tuple]:
    """Завантажує історію COT по одному активу і повертає список кортежів для SQLite."""
    params = {
        "cftc_contract_market_code": cfg["code"],
        "$order": "report_date_as_yyyy_mm_dd DESC",
        "$limit": WEEKS_TO_FETCH,
    }

    response = requests.get(cfg["url"], params=params, timeout=20)
    response.raise_for_status()
    rows = response.json()

    records = []
    for row in rows:
        report_date = row["report_date_as_yyyy_mm_dd"][:10]
        oi = int(float(row["open_interest_all"]))
        long_pos = int(float(row[cfg["long_col"]]))
        short_pos = int(float(row[cfg["short_col"]]))

        records.append((asset_name, report_date, cfg["group"], oi, long_pos, short_pos))

    return records


def load_all_cftc(conn: sqlite3.Connection) -> None:
    """Збирає дані CFTC по всіх активах і зберігає їх у cot_reports."""
    sql = """
        INSERT OR REPLACE INTO cot_reports
            (asset, report_date, trader_group, open_interest, long_pos, short_pos)
        VALUES (?, ?, ?, ?, ?, ?)
    """

    for asset_name, cfg in ASSETS.items():
        records = fetch_cftc_asset(asset_name, cfg)
        conn.executemany(sql, records)
        print(f"[CFTC] {asset_name}: завантажено {len(records)} тижнів")

    conn.commit()


def get_price_start_date(conn: sqlite3.Connection) -> str:
    """Бере найранішу дату з cot_reports із запасом 7 днів, щоб не втратити перший тиждень."""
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
    """Збирає тижневі ціни по всіх активах і зберігає їх у weekly_prices."""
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
    """Перевірка обох таблиць після завантаження."""
    print("\n--- Перевірка cot_reports ---")
    for row in conn.execute(
        """
        SELECT asset, COUNT(*), MIN(report_date), MAX(report_date)
        FROM cot_reports
        GROUP BY asset
        ORDER BY asset
        """
    ):
        print(f"{row[0]:8} | {row[1]} тижнів | з {row[2]} по {row[3]}")

    print("\n--- Перевірка weekly_prices ---")
    for row in conn.execute(
        """
        SELECT asset, COUNT(*), MIN(price_date), MAX(price_date)
        FROM weekly_prices
        GROUP BY asset
        ORDER BY asset
        """
    ):
        print(f"{row[0]:8} | {row[1]} тижнів | з {row[2]} по {row[3]}")

    print("\n--- Останні ціни закриття ---")
    for row in conn.execute(
        """
        SELECT asset, price_date, close_price
        FROM weekly_prices
        WHERE (asset, price_date) IN (
            SELECT asset, MAX(price_date)
            FROM weekly_prices
            GROUP BY asset
        )
        ORDER BY asset
        """
    ):
        print(f"{row[0]:8} | {row[1]} | {row[2]}")


if __name__ == "__main__":
    with sqlite3.connect(DB_PATH) as conn:
        init_db(conn)
        load_all_cftc(conn)
        load_all_prices(conn)
        verify_db(conn)