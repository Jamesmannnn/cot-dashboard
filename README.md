# CFTC COT Dashboard

An interactive BI web dashboard for weekly institutional positioning analysis based on **CFTC Commitment of Traders (COT)** reports and **Yahoo Finance** weekly price data.

> **Live Demo:**[Open COT Dashboard](https://cot-dashboard-gg2p95ocufwtf9rf9bxytj.streamlit.app/)

---

## Overview

Retail traders and macro analysts use CFTC COT reports to track how large speculative funds position across major currencies and precious metals. Raw CFTC datasets, however, are split across multiple endpoints, lack aligned price data, and report currency futures in non-standard quote conventions (e.g., JPY futures instead of USD/JPY).

This project solves that with a clean, self-contained **3-layer analytics pipeline**:
1. **ETL (`fetch_data.py`):** Pulls 300 weeks of raw Futures-Only COT data from the CFTC Socrata Open Data API and weekly close prices via `yfinance`, storing them idempotently in SQLite.
2. **SQL Analytics Layer (`queries.py`):** Computes all derived metrics directly in SQL using **CTEs** and **Window Functions** (`LAG`, 156-week rolling `MIN`/`MAX`, `ROW_NUMBER`), including range-based temporal joins and currency sign inversion.
3. **Interactive UI (`app.py`):** A Streamlit + Plotly dashboard featuring an asset screener, historical "Time Machine" snapshot viewer, synchronized multi-panel charts, and one-click data refresh.

---

## Key Features

- **Multi-Asset Screener with "Time Machine":** Inspect the latest CFTC snapshot or roll back to any historical report date over the past ~3 years to compare positioning before and after weekly updates.
- **SQL-Driven Metrics:** Net Position, 1-Week Deltas (`Δ Net`, `Δ OI`, `Δ Index`), `% of Open Interest`, and rolling **3-Year COT Index (0–100)**.
- **Synchronized 3-Panel Charts (Plotly):** Weekly Price, Net Position histogram, and 3Y COT Index with 80/20 extreme zones, pan/scroll-zoom navigation, and aligned crosshair across panels.
- **Recent Flow Breakdown:** 8-week detailed table exposing raw Long and Short contract counts to distinguish fresh trend accumulation from short-covering rallies.
- **Flexible Number Formatting:** Toggle between compact (`914.1K`) display for quick scanning and exact (`914,133`) integers for auditing against CFTC / Tradingster.
- **Self-Contained Setup:** Automatically initializes `cot.db` and fetches initial data on first launch.

---

## Tracked Assets

| Asset | CFTC Report (Futures Only) | CFTC Code | Trader Group | Price Ticker | Notes |
| :--- | :--- | :---: | :--- | :---: | :--- |
| **EUR/USD** | Traders in Financial Futures (TFF) | `099741` | Leveraged Funds | `EURUSD=X` | Direct quote |
| **GBP/USD** | Traders in Financial Futures (TFF) | `096742` | Leveraged Funds | `GBPUSD=X` | Direct quote |
| **USD/JPY** | Traders in Financial Futures (TFF) | `097741` | Leveraged Funds | `JPY=X` | Sign inverted in SQL (`Short - Long`) |
| **XAU/USD** | Disaggregated | `088691` | Managed Money | `GC=F` | Gold Futures (COMEX) |
| **XAG/USD** | Disaggregated | `084691` | Managed Money | `SI=F` | Silver Futures (COMEX) |

---

## Methodology & Data Architecture

### Database Schema (`cot.db`)
Only **raw facts** are persisted in SQLite; all transformations live in `queries.py` so formulas can evolve without rebuilding the database:
- **`cot_reports`** (`asset`, `report_date`, `trader_group`, `open_interest`, `long_pos`, `short_pos`) — composite `PRIMARY KEY (asset, report_date)` with `INSERT OR REPLACE` for idempotent weekly updates.
- **`weekly_prices`** (`asset`, `price_date`, `close_price`) — composite `PRIMARY KEY (asset, price_date)`.

### Analytical Logic (SQL)
- **Date Alignment:** CFTC snapshots are recorded on Tuesdays (or Wednesdays around holidays), while `yfinance` weekly bars are stamped on Mondays. Tables are joined via a 7-day window (`p.price_date BETWEEN date(c.report_date, '-6 days') AND c.report_date`).
- **USD/JPY Sign Inversion:** CME trades JPY/USD futures (long futures = bullish JPY = bearish USD/JPY). Net Position is inverted in SQL (`short_pos - long_pos`) to match the standard `USD/JPY` spot chart.
- **3Y COT Index (156-Week Rolling Window):**
  $$\text{COT Index}_{3Y} = \frac{\text{NetPos}_t - \min_{156w}(\text{NetPos})}{\max_{156w}(\text{NetPos}) - \min_{156w}(\text{NetPos})} \times 100$$
  The pipeline fetches 300 weeks so the first 155 weeks serve as a warm-up window, preventing distorted early index values.
- **Data Verification:** Output values (`Open Interest`, `Long`, `Short`, `Net Position`, `Δ 1W`, `% OI`) were audited against official CFTC / Tradingster tables to exact contract precision.

---

## Tech Stack

- **Language:** Python 3.11+
- **Data Ingestion:** `requests` (CFTC Socrata API), `yfinance`
- **Storage & Analytics:** SQLite, SQL (CTEs, Window Functions)
- **Data Processing & Visualization:** `pandas`, `Plotly`, `Streamlit`

---

## Project Structure

```text
cot-dashboard/
├── fetch_data.py      # ETL script: CFTC API + Yahoo Finance -> SQLite (cot.db)
├── queries.py         # SQL analytics layer (CTEs & Window Functions)
├── app.py             # Streamlit UI & Plotly visualizations
├── requirements.txt   # Python dependencies
├── .gitignore         # Excludes .venv, local cot.db, editor files
└── README.md
```

---

## Run Locally

```bash
# 1. Clone the repository
git clone [https://github.com/](https://github.com/)<your-username>/cot-dashboard.git
cd cot-dashboard

# 2. Create and activate a virtual environment
python -m venv .venv
# Windows (PowerShell):
.venv\Scripts\Activate.ps1
# macOS / Linux:
source .venv/bin/activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Launch the dashboard (cot.db is created and populated automatically on first run)
streamlit run app.py
```

---

## Data Sources & Disclaimer

- Positioning data: [U.S. Commodity Futures Trading Commission (CFTC) Public Reporting API](https://publicreporting.cftc.gov/) (Futures Only).
- Price data: [Yahoo Finance](https://finance.yahoo.com/) via `yfinance`.
- *This dashboard is built for educational and analytical purposes only and does not constitute financial advice.*