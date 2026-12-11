import sqlite3
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from pathlib import Path
import streamlit as st

import fetch_data
import queries

st.set_page_config(
    page_title="COT Dashboard",
    page_icon="📊",
    layout="wide",
)

PERIOD_WEEKS = {
    "1M": 4,
    "3M": 13,
    "6M": 26,
    "1Y": 52,
    "2Y": 104,
    "Уся історія": None,
}


# --- Кешоване читання з SQLite ---
@st.cache_data
def load_dates() -> list[str]:
    return queries.get_available_dates()


@st.cache_data
def load_screener(report_date: str) -> pd.DataFrame:
    return queries.get_screener_snapshot(report_date=report_date)


@st.cache_data
def load_history(asset: str) -> pd.DataFrame:
    df = queries.get_asset_history(asset)
    df["report_date"] = pd.to_datetime(df["report_date"])
    return df


# --- Форматування чисел і кольорів ---
def fmt_contracts(val, compact: bool = True, signed: bool = False) -> str:
    """Форматує контракти у компактному (914.1K) або точному (914,133) вигляді."""
    if pd.isna(val):
        return "—"
    sign = "+" if (signed and val > 0) else ""
    if compact:
        abs_v = abs(val)
        if abs_v >= 1_000_000:
            return f"{sign}{val / 1_000_000:.2f}M"
        if abs_v >= 1_000:
            return f"{sign}{val / 1_000:.1f}K"
        return f"{sign}{int(val)}"
    return f"{int(val):+,d}" if signed else f"{int(val):,d}"


def fmt_price(val) -> str:
    """Адаптивна точність ціни: 4 знаки для EUR/USD, 2 знаки для USD/JPY та золота."""
    if pd.isna(val):
        return "—"
    return f"{val:.4f}" if val < 10 else f"{val:,.2f}"


def fmt_signed_float(val, suffix: str = "") -> str:
    if pd.isna(val):
        return "—"
    return f"{val:+.1f}{suffix}" if suffix == "" else f"{val:+.2f}{suffix}"


def color_sign(val) -> str:
    """Зелений для позитивних значень, червоний для негативних."""
    if pd.isna(val) or val == 0:
        return ""
    return "color: #26a69a" if val > 0 else "color: #ef5350"


def style_table(df: pd.DataFrame, compact: bool, cols_to_color: list[str]):
    """Застосовує форматування і кольори, зберігаючи числове сортування у Streamlit."""
    formatters = {}
    if "close_price" in df.columns:
        formatters["close_price"] = fmt_price
    for col in ("open_interest", "long_pos", "short_pos"):
        if col in df.columns:
            formatters[col] = lambda v: fmt_contracts(v, compact=compact, signed=False)
    for col in ("oi_change_1w", "net_pos", "net_change_1w"):
        if col in df.columns:
            formatters[col] = lambda v: fmt_contracts(v, compact=compact, signed=True)
    if "pct_oi" in df.columns:
        formatters["pct_oi"] = lambda v: fmt_signed_float(v, suffix="%")
    if "cot_index_change_1w" in df.columns:
        formatters["cot_index_change_1w"] = lambda v: fmt_signed_float(v, suffix="")

    styled = df.style.format(formatters)
    present_color_cols = [c for c in cols_to_color if c in df.columns]
    if present_color_cols:
        styled = styled.map(color_sign, subset=present_color_cols)
    return styled


# --- Графік Plotly (полегшений дизайн без лагів crosshair) ---
def build_cot_chart(
    df: pd.DataFrame,
    asset: str,
    highlight_date: str | None = None,
) -> go.Figure:
    fig = make_subplots(
        rows=3,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.04,
        row_heights=[0.44, 0.28, 0.28],
        subplot_titles=(
            f"{asset} — Тижнева ціна закриття",
            "Net Position (контракти)",
            "3Y COT Index (0–100, вікно 156 тижнів)",
        ),
    )

    is_short_period = len(df) <= 15
    last_price = df["close_price"].iloc[-1]
    price_fmt = "%{y:,.4f}" if last_price < 10 else "%{y:,.2f}"

    # Панель 1: Ціна
    fig.add_trace(
        go.Scatter(
            x=df["report_date"],
            y=df["close_price"],
            name="Ціна",
            mode="lines+markers" if is_short_period else "lines",
            line=dict(color="#4b8bff", width=1.5),
            marker=dict(size=4.5, color="#4b8bff"),
            hovertemplate=f"{price_fmt}<extra>Ціна</extra>",
        ),
        row=1,
        col=1,
    )
    fig.add_hline(
        y=last_price,
        line_dash="dot",
        line_width=0.8,
        line_color="rgba(75, 139, 255, 0.35)",
        row=1,
        col=1,
    )

    # Панель 2: Net Position (приглушені стовпчики)
    bar_colors = ["rgba(38, 166, 154, 0.82)" if v >= 0 else "rgba(239, 83, 80, 0.82)" for v in df["net_pos"]]
    fig.add_trace(
        go.Bar(
            x=df["report_date"],
            y=df["net_pos"],
            name="Net Position",
            marker_color=bar_colors,
            marker_line_width=0,
            hovertemplate="%{y:+,.0f}<extra>Net Pos</extra>",
        ),
        row=2,
        col=1,
    )
    fig.add_hline(y=0, line_width=0.8, line_color="rgba(255, 255, 255, 0.16)", row=2, col=1)

    # Панель 3: 3Y COT Index + делікатні зони 80 / 20
    fig.add_hrect(y0=80, y1=100, fillcolor="rgba(239, 83, 80, 0.06)", line_width=0, row=3, col=1)
    fig.add_hrect(y0=0, y1=20, fillcolor="rgba(38, 166, 154, 0.06)", line_width=0, row=3, col=1)
    fig.add_hline(y=80, line_dash="dash", line_width=0.8, line_color="rgba(239, 83, 80, 0.35)", row=3, col=1)
    fig.add_hline(y=20, line_dash="dash", line_width=0.8, line_color="rgba(38, 166, 154, 0.35)", row=3, col=1)

    fig.add_trace(
        go.Scatter(
            x=df["report_date"],
            y=df["cot_index_3y"],
            name="3Y COT Index",
            mode="lines+markers" if is_short_period else "lines",
            line=dict(color="#f0a830", width=1.5),
            marker=dict(size=4.5, color="#f0a830"),
            hovertemplate="%{y:.1f} / 100<extra>3Y Index</extra>",
        ),
        row=3,
        col=1,
    )

    # Позначка вибраної історичної дати з «Машини часу»
    if highlight_date:
        hl_ts = pd.to_datetime(highlight_date)
        if df["report_date"].min() <= hl_ts <= df["report_date"].max():
            fig.add_vline(
                x=highlight_date,
                line_dash="dash",
                line_width=1,
                line_color="rgba(255, 255, 255, 0.35)",
            )

    # Мінімалістичні осі: без горизонтальних спайків, лише 1 швидка вертикальна лінія по датах
    grid_color = "rgba(255, 255, 255, 0.04)"
    fig.update_yaxes(
        side="right",
        gridcolor=grid_color,
        zeroline=False,
        showspikes=False,
    )
    fig.update_yaxes(range=[0, 100], dtick=20, row=3, col=1)

    fig.update_xaxes(
        gridcolor=grid_color,
        showspikes=True,
        spikemode="across",
        spikesnap="data",
        spikedash="solid",
        spikethickness=1,
        spikecolor="rgba(200, 215, 235, 0.22)",
    )

    for ann in fig.layout.annotations:
        ann.font.size = 12
        ann.font.color = "rgba(255, 255, 255, 0.65)"
        ann.x = 0.0
        ann.xanchor = "left"

    fig.update_layout(
        height=740,
        showlegend=False,
        dragmode="pan",
        hovermode="x",
        spikedistance=-1,
        hoverdistance=50,
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        margin=dict(l=10, r=55, t=30, b=10),
        hoverlabel=dict(
            bgcolor="#1b1f2a",
            bordercolor="rgba(255,255,255,0.12)",
            font_size=12,
        ),
    )
    return fig

def ensure_db_ready() -> None:
    """Створює cot.db і підтягує дані при першому запуску (для Streamlit Cloud та git clone)."""
    db_file = Path(fetch_data.DB_PATH)
    if not db_file.exists() or db_file.stat().st_size == 0:
        with st.spinner("Перший запуск: завантажую звіти CFTC та ціни Yahoo Finance (~10 сек)..."):
            with sqlite3.connect(fetch_data.DB_PATH) as conn:
                fetch_data.init_db(conn)
                fetch_data.load_all_cftc(conn)
                fetch_data.load_all_prices(conn)
        st.cache_data.clear()


ensure_db_ready()

# --- Сайдбар ---
with st.sidebar:
    st.header("Налаштування")

    if st.button("🔄 Оновити дані (CFTC + YF)", use_container_width=True):
        prev_dates = load_dates()
        prev_latest = prev_dates[0] if prev_dates else None

        with st.spinner("Завантажую свіжі звіти CFTC та ціни..."):
            with sqlite3.connect(fetch_data.DB_PATH) as conn:
                fetch_data.init_db(conn)
                fetch_data.load_all_cftc(conn)
                fetch_data.load_all_prices(conn)

        st.cache_data.clear()
        new_dates = load_dates()
        new_latest = new_dates[0] if new_dates else None

        if new_latest and new_latest != prev_latest:
            st.session_state["update_msg"] = (
                "success",
                f"Додано новий звіт за **{new_latest}** (попередній: {prev_latest}).",
            )
        else:
            st.session_state["update_msg"] = (
                "info",
                f"Нових звітів CFTC ще немає. Актуальна дата: **{new_latest}**.",
            )
        st.rerun()

    if "update_msg" in st.session_state:
        level, msg = st.session_state["update_msg"]
        if level == "success":
            st.success(msg)
        else:
            st.info(msg)

    st.divider()

    number_mode = st.radio(
        "Формат великих чисел",
        options=["Компактний (K)", "Точний (1,234)"],
        index=0,
        help="Компактний зручний для швидкого сканування; точний — для звірки з CFTC / Tradingster.",
    )
    compact_nums = number_mode.startswith("Компактний")

    st.divider()
    st.caption(
        "**Підказка по графіку:**\n"
        "• Тягни мишкою для прокрутки\n"
        "• Колесо миші — масштаб (zoom)\n"
        "• Подвійний клік — скинути зум"
    )
    st.caption(
        "Джерела: CFTC Public Reporting API (Futures Only) та Yahoo Finance. "
        "Для USD/JPY знак позиції інвертовано відносно ф'ючерсу JPY."
    )

# --- Головна сторінка ---
st.title("📊 CFTC COT Dashboard")
st.caption("Щотижневий інтравік-аналіз позиціонування великих фондів (Leveraged Funds / Managed Money)")

available_dates = load_dates()
latest_date = available_dates[0]

# 1. Скринер + «Машина часу»
hdr_col, date_col = st.columns([3, 1.2])
with hdr_col:
    st.subheader("Скринер активів")
with date_col:
    selected_date = st.selectbox(
        "Дата звіту (Машина часу)",
        options=available_dates,
        index=0,
        format_func=lambda d: f"{d} (останній)" if d == latest_date else d,
    )

if selected_date != latest_date:
    st.caption(f"⏱️ Режим перегляду історії: показані дані станом на **{selected_date}** (останній доступний звіт — {latest_date}).")

screener_df = load_screener(selected_date)
screener_styled = style_table(
    screener_df,
    compact=compact_nums,
    cols_to_color=["oi_change_1w", "net_pos", "net_change_1w", "pct_oi", "cot_index_change_1w"],
)

st.dataframe(
    screener_styled,
    use_container_width=True,
    hide_index=True,
    column_config={
        "asset": st.column_config.TextColumn("Актив"),
        "report_date": st.column_config.TextColumn("Дата"),
        "trader_group": st.column_config.TextColumn("Група"),
        "close_price": st.column_config.NumberColumn("Ціна"),
        "open_interest": st.column_config.NumberColumn("Open Interest"),
        "oi_change_1w": st.column_config.NumberColumn("Δ OI 1W"),
        "net_pos": st.column_config.NumberColumn("Net Position"),
        "net_change_1w": st.column_config.NumberColumn("Δ Net 1W"),
        "pct_oi": st.column_config.NumberColumn("% OI"),
        "cot_index_3y": st.column_config.ProgressColumn(
            "3Y COT Index",
            min_value=0,
            max_value=100,
            format="%.1f",
        ),
        "cot_index_change_1w": st.column_config.NumberColumn("Δ Index 1W"),
    },
)

st.divider()

# 2. Детальний аналіз вибраного активу
ctrl_left, ctrl_right = st.columns([1.5, 2])
with ctrl_left:
    selected_asset = st.radio(
        "Актив",
        options=screener_df["asset"].tolist(),
        horizontal=True,
    )
with ctrl_right:
    selected_period = st.radio(
        "Період на графіку",
        options=list(PERIOD_WEEKS.keys()),
        index=3,  # За замовчуванням 1Y — найзручніший баланс деталей і тренду
        horizontal=True,
    )

row = screener_df.loc[screener_df["asset"] == selected_asset].iloc[0]

col1, col2, col3, col4 = st.columns(4)
col1.metric("Ціна закриття", fmt_price(row["close_price"]))
col2.metric(
    "Net Position",
    fmt_contracts(row["net_pos"], compact=compact_nums, signed=True),
    delta=f"{fmt_contracts(row['net_change_1w'], compact=compact_nums, signed=True)} за тиждень",
)
col3.metric(
    "Частка від OI",
    f"{row['pct_oi']:+.2f}%",
    delta=f"OI: {fmt_contracts(row['oi_change_1w'], compact=compact_nums, signed=True)}",
    delta_color="off",
)
col4.metric(
    "3Y COT Index",
    f"{row['cot_index_3y']:.1f} / 100",
    delta=f"{row['cot_index_change_1w']:+.1f} за тиждень" if pd.notna(row["cot_index_change_1w"]) else None,
)

# Графік
history_df = load_history(selected_asset)
weeks_limit = PERIOD_WEEKS[selected_period]
chart_df = history_df.tail(weeks_limit) if weeks_limit else history_df

fig = build_cot_chart(
    chart_df,
    selected_asset,
    highlight_date=selected_date if selected_date != latest_date else None,
)
st.plotly_chart(
    fig,
    use_container_width=True,
    config={
        "scrollZoom": True,
        "displaylogo": False,
        "modeBarButtonsToRemove": ["lasso2d", "select2d", "zoomIn2d", "zoomOut2d"],
    },
)

# 3. Таблиця останніх 8 тижнів (деталі по потоках, включно з Long / Short)
st.subheader(f"{selected_asset} — Останні 8 тижнів (деталізація)")

recent_df = (
    history_df.tail(8)
    .sort_values("report_date", ascending=False)
    .copy()
)
recent_df["report_date"] = recent_df["report_date"].dt.strftime("%Y-%m-%d")

recent_styled = style_table(
    recent_df,
    compact=compact_nums,
    cols_to_color=["oi_change_1w", "net_pos", "net_change_1w", "pct_oi", "cot_index_change_1w"],
)

st.dataframe(
    recent_styled,
    use_container_width=True,
    hide_index=True,
    column_config={
        "report_date": st.column_config.TextColumn("Дата"),
        "close_price": st.column_config.NumberColumn("Ціна"),
        "open_interest": st.column_config.NumberColumn("Open Interest"),
        "oi_change_1w": st.column_config.NumberColumn("Δ OI 1W"),
        "long_pos": st.column_config.NumberColumn("Long"),
        "short_pos": st.column_config.NumberColumn("Short"),
        "net_pos": st.column_config.NumberColumn("Net Position"),
        "net_change_1w": st.column_config.NumberColumn("Δ Net 1W"),
        "pct_oi": st.column_config.NumberColumn("% OI"),
        "cot_index_3y": st.column_config.ProgressColumn(
            "3Y COT Index",
            min_value=0,
            max_value=100,
            format="%.1f",
        ),
        "cot_index_change_1w": st.column_config.NumberColumn("Δ Index 1W"),
    },
)