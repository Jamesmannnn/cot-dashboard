from pathlib import Path
import sqlite3
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st

import fetch_data
import queries

st.set_page_config(
    page_title="COT Dashboard v2.0",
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

BUBBLE_METRICS = {
    "Δ Net Position": ("net_change_1w", "Δ Net"),
    "Δ Long (набір/закриття лонгів)": ("long_change_1w", "Δ Long"),
    "Δ Short (набір/закриття шортів)": ("short_change_1w", "Δ Short"),
}

CHART_CONFIG = {
    "scrollZoom": True,
    "displaylogo": False,
    "modeBarButtonsToRemove": ["lasso2d", "select2d", "zoomIn2d", "zoomOut2d"],
}


def ensure_db_ready() -> None:
    """Ініціалізує cot.db або мігрує стару схему v1.0 автоматично при старті."""
    db_file = Path(fetch_data.DB_PATH)
    needs_load = not db_file.exists() or db_file.stat().st_size == 0

    if not needs_load:
        with sqlite3.connect(fetch_data.DB_PATH) as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(cot_reports)").fetchall()}
            if "category" not in cols:
                needs_load = True

    if needs_load:
        with st.spinner("Оновлюю базу даних під усі 5 груп CFTC та ціни (~10 сек)..."):
            with sqlite3.connect(fetch_data.DB_PATH) as conn:
                fetch_data.init_db(conn)
                fetch_data.load_all_cftc(conn)
                fetch_data.load_all_prices(conn)
        st.cache_data.clear()


ensure_db_ready()


# --- Кешоване читання з SQLite ---
@st.cache_data
def load_dates() -> list[str]:
    return queries.get_available_dates()


@st.cache_data
def load_groups(asset: str) -> list[str]:
    return queries.get_asset_groups(asset)


@st.cache_data
def load_screener(report_date: str) -> pd.DataFrame:
    return queries.get_screener_snapshot(report_date=report_date)


@st.cache_data
def load_history(asset: str, trader_group: str) -> pd.DataFrame:
    df = queries.get_asset_history(asset, trader_group)
    df["report_date"] = pd.to_datetime(df["report_date"])
    return df


@st.cache_data
def load_comparison(asset: str, group_a: str, group_b: str) -> pd.DataFrame:
    df = queries.get_group_comparison(asset, group_a, group_b)
    df["report_date"] = pd.to_datetime(df["report_date"])
    return df


# --- Форматування чисел і кольорів ---
def fmt_contracts(val, compact: bool = True, signed: bool = False) -> str:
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
    if pd.isna(val):
        return "—"
    return f"{val:.4f}" if val < 10 else f"{val:,.2f}"


def fmt_signed_float(val, decimals: int = 2, suffix: str = "") -> str:
    if pd.isna(val):
        return "—"
    return f"{val:+.{decimals}f}{suffix}"


def color_sign(val) -> str:
    if pd.isna(val) or val == 0:
        return ""
    return "color: #26a69a" if val > 0 else "color: #ef5350"


def color_signal(val) -> str:
    if val == "Overbought":
        return "color: #ef5350; font-weight: 600"
    if val == "Oversold":
        return "color: #26a69a; font-weight: 600"
    return "color: #8a94a6"


def style_table(df: pd.DataFrame, compact: bool, cols_to_color: list[str]):
    formatters = {}
    if "close_price" in df.columns:
        formatters["close_price"] = fmt_price
    for col in ("open_interest", "long_pos", "short_pos"):
        if col in df.columns:
            formatters[col] = lambda v: fmt_contracts(v, compact=compact, signed=False)
    for col in ("oi_change_1w", "long_change_1w", "short_change_1w", "net_pos", "net_change_1w", "retail_net_pos"):
        if col in df.columns:
            formatters[col] = lambda v: fmt_contracts(v, compact=compact, signed=True)
    if "pct_oi" in df.columns:
        formatters["pct_oi"] = lambda v: fmt_signed_float(v, decimals=2, suffix="%")
    if "cot_index_change_1w" in df.columns:
        formatters["cot_index_change_1w"] = lambda v: fmt_signed_float(v, decimals=1)
    if "z_score_3y" in df.columns:
        formatters["z_score_3y"] = lambda v: fmt_signed_float(v, decimals=2)
    if "retail_index_3y" in df.columns:
        formatters["retail_index_3y"] = lambda v: "—" if pd.isna(v) else f"{v:.1f}"

    styled = df.style.format(formatters)
    present_color_cols = [c for c in cols_to_color if c in df.columns]
    if present_color_cols:
        styled = styled.map(color_sign, subset=present_color_cols)
    if "signal" in df.columns:
        styled = styled.map(color_signal, subset=["signal"])
    return styled


# --- Спільне оформлення графіків Plotly (полегшений стиль без лагів crosshair) ---
def apply_clean_layout(
    fig: go.Figure,
    height: int,
    highlight_date: str | None = None,
    dates_series: pd.Series | None = None,
) -> go.Figure:
    if highlight_date and dates_series is not None and not dates_series.empty:
        hl_ts = pd.to_datetime(highlight_date)
        if dates_series.min() <= hl_ts <= dates_series.max():
            fig.add_vline(
                x=highlight_date,
                line_dash="dash",
                line_width=1,
                line_color="rgba(255, 255, 255, 0.35)",
            )

    grid_color = "rgba(255, 255, 255, 0.04)"
    fig.update_yaxes(
        side="right",
        gridcolor=grid_color,
        zeroline=False,
        showspikes=False,
    )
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
        ann.font.color = "rgba(255, 255, 255, 0.70)"
        ann.x = 0.0
        ann.xanchor = "left"

    fig.update_layout(
        height=height,
        dragmode="pan",
        hovermode="x",
        spikedistance=-1,
        hoverdistance=50,
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        margin=dict(l=8, r=52, t=30, b=10),
        hoverlabel=dict(
            bgcolor="#1b1f2a",
            bordercolor="rgba(255,255,255,0.12)",
            font_size=12,
        ),
    )
    return fig


def build_mini_panel(
    df: pd.DataFrame,
    y_col: str,
    title: str,
    line_color: str,
    fill_color: str | None = None,
    chart_type: str = "area",
    highlight_date: str | None = None,
) -> go.Figure:
    """Будує одну компактну картку (Ціна зверху + метрика знизу) для сітки 2x2."""
    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.05,
        row_heights=[0.50, 0.50],
        subplot_titles=(title, ""),
    )

    is_short = len(df) <= 15
    last_price = df["close_price"].iloc[-1]
    price_fmt = "%{y:,.4f}" if last_price < 10 else "%{y:,.2f}"

    # Верх: ціна
    fig.add_trace(
        go.Scatter(
            x=df["report_date"],
            y=df["close_price"],
            name="Ціна",
            mode="lines+markers" if is_short else "lines",
            line=dict(color="#d6dce8", width=1.4),
            marker=dict(size=4, color="#d6dce8"),
            hovertemplate=f"{price_fmt}<extra>Ціна</extra>",
            showlegend=False,
        ),
        row=1,
        col=1,
    )

    # Низ: вибрана метрика
    if chart_type == "bar":
        colors = ["rgba(38, 166, 154, 0.85)" if v >= 0 else "rgba(239, 83, 80, 0.85)" for v in df[y_col]]
        fig.add_trace(
            go.Bar(
                x=df["report_date"],
                y=df[y_col],
                marker_color=colors,
                marker_line_width=0,
                hovertemplate="%{y:+,.0f}<extra>Net Pos</extra>",
                showlegend=False,
            ),
            row=2,
            col=1,
        )
        fig.add_hline(y=0, line_width=0.8, line_color="rgba(255,255,255,0.16)", row=2, col=1)
    else:
        fig.add_trace(
            go.Scatter(
                x=df["report_date"],
                y=df[y_col],
                mode="lines+markers" if is_short else "lines",
                line=dict(color=line_color, width=1.6),
                marker=dict(size=4, color=line_color),
                fill="tozeroy" if fill_color else None,
                fillcolor=fill_color,
                hovertemplate="%{y:,.0f}<extra></extra>",
                showlegend=False,
            ),
            row=2,
            col=1,
        )

    return apply_clean_layout(fig, height=340, highlight_date=highlight_date, dates_series=df["report_date"])


def build_divergence_panel(
    comp_df: pd.DataFrame,
    group_a: str,
    group_b: str,
    highlight_date: str | None = None,
) -> go.Figure:
    """Четверта картка сітки 2x2: Sentiment Divergence (порівняння 3Y COT Index двох груп)."""
    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.05,
        row_heights=[0.50, 0.50],
        subplot_titles=(f"Sentiment Divergence ({group_a} vs {group_b})", ""),
    )

    is_short = len(comp_df) <= 15
    last_price = comp_df["close_price"].iloc[-1]
    price_fmt = "%{y:,.4f}" if last_price < 10 else "%{y:,.2f}"

    fig.add_trace(
        go.Scatter(
            x=comp_df["report_date"],
            y=comp_df["close_price"],
            name="Ціна",
            mode="lines+markers" if is_short else "lines",
            line=dict(color="#d6dce8", width=1.4),
            marker=dict(size=4, color="#d6dce8"),
            hovertemplate=f"{price_fmt}<extra>Ціна</extra>",
            showlegend=False,
        ),
        row=1,
        col=1,
    )

    # Зони 80 / 20
    fig.add_hline(y=80, line_dash="dash", line_width=0.7, line_color="rgba(239, 83, 80, 0.30)", row=2, col=1)
    fig.add_hline(y=20, line_dash="dash", line_width=0.7, line_color="rgba(38, 166, 154, 0.30)", row=2, col=1)

    fig.add_trace(
        go.Scatter(
            x=comp_df["report_date"],
            y=comp_df["index_a"],
            name=group_a,
            mode="lines+markers" if is_short else "lines",
            line=dict(color="#4b8bff", width=1.7),
            marker=dict(size=4, color="#4b8bff"),
            hovertemplate="%{y:.1f}<extra>" + group_a + "</extra>",
        ),
        row=2,
        col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=comp_df["report_date"],
            y=comp_df["index_b"],
            name=group_b,
            mode="lines+markers" if is_short else "lines",
            line=dict(color="#f0a830", width=1.5),
            marker=dict(size=4, color="#f0a830"),
            hovertemplate="%{y:.1f}<extra>" + group_b + "</extra>",
        ),
        row=2,
        col=1,
    )

    fig.update_yaxes(range=[0, 100], dtick=25, row=2, col=1)
    fig = apply_clean_layout(fig, height=340, highlight_date=highlight_date, dates_series=comp_df["report_date"])
    fig.update_layout(
        showlegend=True,
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=0.45,
            xanchor="right",
            x=1.0,
            font=dict(size=11),
            bgcolor="rgba(0,0,0,0)",
        ),
    )
    return fig


def build_bubbles_chart(
    df: pd.DataFrame,
    asset: str,
    trader_group: str,
    metric_col: str,
    metric_short: str,
    highlight_date: str | None = None,
) -> go.Figure:
    """Вкладка Bubbles: ціна з колами сили тижневого потоку + гістограма змін знизу."""
    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.05,
        row_heights=[0.64, 0.36],
        subplot_titles=(
            f"{asset} — Ціна + бульбашки тижневого потоку ({trader_group}: {metric_short})",
            f"Тижнева зміна ({metric_short}, контракти)",
        ),
    )

    vals = df[metric_col].fillna(0)
    abs_vals = vals.abs()
    max_abs = float(abs_vals.max()) if not abs_vals.empty else 0.0
    sizes = [7 + 25 * (v / max_abs) if max_abs > 0 else 8 for v in abs_vals]
    colors = ["rgba(38, 166, 154, 0.85)" if v >= 0 else "rgba(239, 83, 80, 0.85)" for v in vals]

    last_price = df["close_price"].iloc[-1]
    price_fmt = "%{y:,.4f}" if last_price < 10 else "%{y:,.2f}"

    # Тонка лінія ціни на фоні
    fig.add_trace(
        go.Scatter(
            x=df["report_date"],
            y=df["close_price"],
            mode="lines",
            line=dict(color="rgba(214, 220, 232, 0.45)", width=1.4),
            hoverinfo="skip",
            showlegend=False,
        ),
        row=1,
        col=1,
    )

    # Бульбашки потоку на точках звітів
    fig.add_trace(
        go.Scatter(
            x=df["report_date"],
            y=df["close_price"],
            mode="markers",
            marker=dict(
                size=sizes,
                color=colors,
                line=dict(width=1, color="rgba(255,255,255,0.25)"),
            ),
            customdata=df[["net_change_1w", "long_change_1w", "short_change_1w", "cot_index_3y"]].fillna(0),
            hovertemplate=(
                f"Ціна: {price_fmt}<br>"
                "Δ Net: %{customdata[0]:+,.0f}<br>"
                "Δ Long: %{customdata[1]:+,.0f} | Δ Short: %{customdata[2]:+,.0f}<br>"
                "3Y Index: %{customdata[3]:.1f}<extra></extra>"
            ),
            showlegend=False,
        ),
        row=1,
        col=1,
    )

    # Нижня гістограма тижневих змін
    fig.add_trace(
        go.Bar(
            x=df["report_date"],
            y=vals,
            marker_color=colors,
            marker_line_width=0,
            hovertemplate="%{y:+,.0f}<extra>" + metric_short + "</extra>",
            showlegend=False,
        ),
        row=2,
        col=1,
    )
    fig.add_hline(y=0, line_width=0.8, line_color="rgba(255,255,255,0.18)", row=2, col=1)

    return apply_clean_layout(fig, height=620, highlight_date=highlight_date, dates_series=df["report_date"])


def build_classic_chart(
    df: pd.DataFrame,
    asset: str,
    trader_group: str,
    highlight_date: str | None = None,
) -> go.Figure:
    """Класичний 3-панельний графік: Ціна, Net Position, 3Y COT Index."""
    fig = make_subplots(
        rows=3,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.04,
        row_heights=[0.44, 0.28, 0.28],
        subplot_titles=(
            f"{asset} — Тижнева ціна закриття",
            f"Net Position ({trader_group})",
            "3Y COT Index (0–100, вікно 156 тижнів)",
        ),
    )

    is_short = len(df) <= 15
    last_price = df["close_price"].iloc[-1]
    price_fmt = "%{y:,.4f}" if last_price < 10 else "%{y:,.2f}"

    fig.add_trace(
        go.Scatter(
            x=df["report_date"],
            y=df["close_price"],
            mode="lines+markers" if is_short else "lines",
            line=dict(color="#4b8bff", width=1.5),
            marker=dict(size=4.5, color="#4b8bff"),
            hovertemplate=f"{price_fmt}<extra>Ціна</extra>",
            showlegend=False,
        ),
        row=1,
        col=1,
    )

    bar_colors = ["rgba(38, 166, 154, 0.82)" if v >= 0 else "rgba(239, 83, 80, 0.82)" for v in df["net_pos"]]
    fig.add_trace(
        go.Bar(
            x=df["report_date"],
            y=df["net_pos"],
            marker_color=bar_colors,
            marker_line_width=0,
            hovertemplate="%{y:+,.0f}<extra>Net Pos</extra>",
            showlegend=False,
        ),
        row=2,
        col=1,
    )
    fig.add_hline(y=0, line_width=0.8, line_color="rgba(255,255,255,0.16)", row=2, col=1)

    fig.add_hrect(y0=80, y1=100, fillcolor="rgba(239, 83, 80, 0.06)", line_width=0, row=3, col=1)
    fig.add_hrect(y0=0, y1=20, fillcolor="rgba(38, 166, 154, 0.06)", line_width=0, row=3, col=1)
    fig.add_hline(y=80, line_dash="dash", line_width=0.8, line_color="rgba(239, 83, 80, 0.35)", row=3, col=1)
    fig.add_hline(y=20, line_dash="dash", line_width=0.8, line_color="rgba(38, 166, 154, 0.35)", row=3, col=1)

    fig.add_trace(
        go.Scatter(
            x=df["report_date"],
            y=df["cot_index_3y"],
            mode="lines+markers" if is_short else "lines",
            line=dict(color="#f0a830", width=1.5),
            marker=dict(size=4.5, color="#f0a830"),
            hovertemplate="%{y:.1f} / 100<extra>3Y Index</extra>",
            showlegend=False,
        ),
        row=3,
        col=1,
    )
    fig.update_yaxes(range=[0, 100], dtick=20, row=3, col=1)
    return apply_clean_layout(fig, height=700, highlight_date=highlight_date, dates_series=df["report_date"])


# --- Сайдбар ---
with st.sidebar:
    st.header("Налаштування")

    if st.button("🔄 Оновити дані (CFTC + YF)", width="stretch"):
        prev_dates = load_dates()
        prev_latest = prev_dates[0] if prev_dates else None

        with st.spinner("Завантажую всі 5 груп CFTC та ціни Yahoo Finance..."):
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
        help="Компактний — для швидкого сканування; точний — для звірки з CFTC / Tradingster.",
    )
    compact_nums = number_mode.startswith("Компактний")

    st.divider()
    st.caption(
        "**Керування графіками:**\n"
        "• Тягни мишкою — прокрутка\n"
        "• Колесо миші — масштаб (zoom)\n"
        "• Подвійний клік — скинути зум"
    )
    st.caption(
        "Джерела: CFTC Public Reporting API (Futures Only, усі 5 груп) та Yahoo Finance. "
        "Для USD/JPY Long і Short інвертовані відносно ф'ючерсу JPY, щоб відповідати спот-парі USD/JPY."
    )

# --- Головна сторінка ---
st.title("📊 CFTC COT Dashboard")
st.caption("Інституційне позиціонування vs Ритейл · Менеджмент позицій (Δ Long / Δ Short) · 3Y Index & Z-Score")

available_dates = load_dates()
latest_date = available_dates[0]

# 1. Скринер + Фільтр категорій + «Машина часу»
top_left, top_mid, top_right = st.columns([1.8, 1.4, 1.3])
with top_left:
    st.subheader("Скринер активів")
with top_mid:
    category_filter = st.radio(
        "Категорія",
        options=["Усі", "Forex", "Metals"],
        horizontal=True,
    )
with top_right:
    selected_date = st.selectbox(
        "Дата звіту (Машина часу)",
        options=available_dates,
        index=0,
        format_func=lambda d: f"{d} (останній)" if d == latest_date else d,
    )

if selected_date != latest_date:
    st.caption(
        f"⏱️ Історичний режим: показано дані станом на **{selected_date}** "
        f"(останній доступний звіт — {latest_date})."
    )

screener_df = load_screener(selected_date)
if category_filter != "Усі":
    screener_df = screener_df.loc[screener_df["category"] == category_filter].copy()

screener_view = screener_df.drop(columns=["category", "report_date"])
screener_styled = style_table(
    screener_view,
    compact=compact_nums,
    cols_to_color=[
        "oi_change_1w",
        "net_pos",
        "net_change_1w",
        "pct_oi",
        "cot_index_change_1w",
        "z_score_3y",
        "retail_net_pos",
    ],
)

st.dataframe(
    screener_styled,
    width="stretch",
    hide_index=True,
    column_config={
        "asset": st.column_config.TextColumn("Актив"),
        "trader_group": st.column_config.TextColumn("Основна група"),
        "close_price": st.column_config.NumberColumn("Ціна"),
        "open_interest": st.column_config.NumberColumn("OI"),
        "oi_change_1w": st.column_config.NumberColumn("Δ OI 1W"),
        "net_pos": st.column_config.NumberColumn("Net Pos"),
        "net_change_1w": st.column_config.NumberColumn("Δ Net 1W"),
        "pct_oi": st.column_config.NumberColumn("% OI"),
        "cot_index_3y": st.column_config.ProgressColumn(
            "3Y Index",
            min_value=0,
            max_value=100,
            format="%.1f",
        ),
        "cot_index_change_1w": st.column_config.NumberColumn("Δ Idx"),
        "z_score_3y": st.column_config.NumberColumn("Z-Score"),
        "signal": st.column_config.TextColumn("Сигнал"),
        "retail_net_pos": st.column_config.NumberColumn("Retail Net"),
        "retail_index_3y": st.column_config.NumberColumn("Retail 3Y"),
    },
)

st.divider()

# 2. Панель керування детальним аналізом (Актив + Група CFTC + Період)
c_asset, c_group, c_period = st.columns([1.4, 1.5, 2.0])
with c_asset:
    selected_asset = st.selectbox(
        "Актив",
        options=screener_df["asset"].tolist(),
    )

asset_groups = load_groups(selected_asset)
with c_group:
    selected_group = st.selectbox(
        "Група гравців (CFTC)",
        options=asset_groups,
        index=0,  # Leveraged Funds для Forex, Managed Money для Metals
    )

with c_period:
    selected_period = st.radio(
        "Період на графіках",
        options=list(PERIOD_WEEKS.keys()),
        index=3,  # 1Y за замовчуванням
        horizontal=True,
    )

# Завантажуємо історію для вибраної пари (актив + група)
history_df = load_history(selected_asset, selected_group)

# Точний зріз KPI саме для вибраної групи й дати («Машина часу» працює і для карток)
sel_ts = pd.to_datetime(selected_date)
kpi_match = history_df.loc[history_df["report_date"] == sel_ts]
kpi_row = kpi_match.iloc[0] if not kpi_match.empty else history_df.iloc[-1]

# 5 KPI-карток (OI, Long, Short, Net, 3Y Index & Z-Score)
k1, k2, k3, k4, k5 = st.columns(5)
k1.metric(
    "Open Interest",
    fmt_contracts(kpi_row["open_interest"], compact=compact_nums, signed=False),
    delta=f"{fmt_contracts(kpi_row['oi_change_1w'], compact=compact_nums, signed=True)} за тижд.",
    delta_color="off",
)
k2.metric(
    "Long Positions",
    fmt_contracts(kpi_row["long_pos"], compact=compact_nums, signed=False),
    delta=f"{fmt_contracts(kpi_row['long_change_1w'], compact=compact_nums, signed=True)} за тижд.",
)
k3.metric(
    "Short Positions",
    fmt_contracts(kpi_row["short_pos"], compact=compact_nums, signed=False),
    delta=f"{fmt_contracts(kpi_row['short_change_1w'], compact=compact_nums, signed=True)} за тижд.",
    delta_color="inverse",  # Зростання шортів підсвічуємо червоним
)
k4.metric(
    "Net Position",
    fmt_contracts(kpi_row["net_pos"], compact=compact_nums, signed=True),
    delta=f"{fmt_contracts(kpi_row['net_change_1w'], compact=compact_nums, signed=True)} ({kpi_row['pct_oi']:+.1f}% OI)",
)
k5.metric(
    f"3Y Index · {kpi_row['signal']}",
    f"{kpi_row['cot_index_3y']:.1f} / 100",
    delta=f"Z-Score: {kpi_row['z_score_3y']:+.2f}",
    delta_color="off",
)

# Обрізаємо історію під вибраний період
weeks_limit = PERIOD_WEEKS[selected_period]
chart_df = history_df.tail(weeks_limit) if weeks_limit else history_df
hl_date = selected_date if selected_date != latest_date else None

# 3. Вкладки візуалізації
tab_dash, tab_bubbles, tab_table = st.tabs([
    "📊 Dashboard (2×2)",
    "🫧 Bubbles (Потоки)",
    "📋 Таблиця та класичний графік",
])

# --- Вкладка 1: Dashboard 2x2 ---
with tab_dash:
    # Вибір другої групи для графіка Sentiment Divergence
    other_groups = [g for g in asset_groups if g != selected_group]
    default_vs_idx = other_groups.index("Non-Reportables") if "Non-Reportables" in other_groups else 0

    div_ctrl_left, div_ctrl_right = st.columns([3, 1.3])
    with div_ctrl_left:
        st.caption(
            f"Поточна група: **{selected_group}** · Зліва зверху/справа зверху — окремо лонги й шорти, "
            "щоб бачити, чи це набір нових позицій, чи закриття старих."
        )
    with div_ctrl_right:
        compare_group = st.selectbox(
            "Порівняти в Divergence з:",
            options=other_groups,
            index=default_vs_idx,
        )

    comp_df = load_comparison(selected_asset, selected_group, compare_group)
    comp_chart_df = comp_df.tail(weeks_limit) if weeks_limit else comp_df

    r1_left, r1_right = st.columns(2)
    with r1_left:
        fig_long = build_mini_panel(
            chart_df,
            y_col="long_pos",
            title=f"{selected_asset} — Long Analysis ({selected_group})",
            line_color="#26a69a",
            fill_color="rgba(38, 166, 154, 0.12)",
            chart_type="area",
            highlight_date=hl_date,
        )
        st.plotly_chart(fig_long, width="stretch", config=CHART_CONFIG)

    with r1_right:
        fig_short = build_mini_panel(
            chart_df,
            y_col="short_pos",
            title=f"{selected_asset} — Short Analysis ({selected_group})",
            line_color="#ef5350",
            fill_color="rgba(239, 83, 80, 0.12)",
            chart_type="area",
            highlight_date=hl_date,
        )
        st.plotly_chart(fig_short, width="stretch", config=CHART_CONFIG)

    r2_left, r2_right = st.columns(2)
    with r2_left:
        fig_net = build_mini_panel(
            chart_df,
            y_col="net_pos",
            title=f"{selected_asset} — Net Position Flow ({selected_group})",
            line_color="#4b8bff",
            chart_type="bar",
            highlight_date=hl_date,
        )
        st.plotly_chart(fig_net, width="stretch", config=CHART_CONFIG)

    with r2_right:
        fig_div = build_divergence_panel(
            comp_chart_df,
            group_a=selected_group,
            group_b=compare_group,
            highlight_date=hl_date,
        )
        st.plotly_chart(fig_div, width="stretch", config=CHART_CONFIG)

# --- Вкладка 2: Bubbles (тижневі потоки на ціні) ---
with tab_bubbles:
    bubble_choice = st.radio(
        "Що показувати бульбашками",
        options=list(BUBBLE_METRICS.keys()),
        horizontal=True,
    )
    metric_col, metric_short = BUBBLE_METRICS[bubble_choice]

    fig_bubbles = build_bubbles_chart(
        chart_df,
        asset=selected_asset,
        trader_group=selected_group,
        metric_col=metric_col,
        metric_short=metric_short,
        highlight_date=hl_date,
    )
    st.plotly_chart(fig_bubbles, width="stretch", config=CHART_CONFIG)
    st.caption(
        "Розмір кола пропорційний силі тижневої зміни в обраному періоді. "
        "Перемкни на «Δ Long» або «Δ Short», щоб одразу бачити тижні масового набору чи ліквідації позицій."
    )

# --- Вкладка 3: Таблиця + Класичний графік ---
with tab_table:
    t_hdr, t_rows = st.columns([3, 1])
    with t_hdr:
        st.subheader(f"{selected_asset} ({selected_group}) — Менеджмент позицій по тижнях")
    with t_rows:
        n_weeks = st.selectbox("Показати тижнів", options=[8, 16, 26, 52], index=0)

    recent_df = (
        history_df.tail(n_weeks)
        .sort_values("report_date", ascending=False)
        .copy()
    )
    recent_df["report_date"] = recent_df["report_date"].dt.strftime("%Y-%m-%d")

    recent_styled = style_table(
        recent_df,
        compact=compact_nums,
        cols_to_color=[
            "oi_change_1w",
            "long_change_1w",
            "short_change_1w",
            "net_pos",
            "net_change_1w",
            "pct_oi",
            "cot_index_change_1w",
            "z_score_3y",
        ],
    )

    st.dataframe(
        recent_styled,
        width="stretch",
        hide_index=True,
        column_config={
            "report_date": st.column_config.TextColumn("Дата"),
            "close_price": st.column_config.NumberColumn("Ціна"),
            "open_interest": st.column_config.NumberColumn("OI"),
            "oi_change_1w": st.column_config.NumberColumn("Δ OI"),
            "long_pos": st.column_config.NumberColumn("Long"),
            "long_change_1w": st.column_config.NumberColumn("Δ Long"),
            "short_pos": st.column_config.NumberColumn("Short"),
            "short_change_1w": st.column_config.NumberColumn("Δ Short"),
            "net_pos": st.column_config.NumberColumn("Net Pos"),
            "net_change_1w": st.column_config.NumberColumn("Δ Net"),
            "pct_oi": st.column_config.NumberColumn("% OI"),
            "cot_index_3y": st.column_config.ProgressColumn(
                "3Y Index",
                min_value=0,
                max_value=100,
                format="%.1f",
            ),
            "cot_index_change_1w": st.column_config.NumberColumn("Δ Idx"),
            "z_score_3y": st.column_config.NumberColumn("Z-Score"),
            "signal": st.column_config.TextColumn("Сигнал"),
        },
    )

    with st.expander("Відкрити повноекранний 3-панельний графік (Ціна + Net Position + 3Y Index)"):
        fig_classic = build_classic_chart(
            chart_df,
            asset=selected_asset,
            trader_group=selected_group,
            highlight_date=hl_date,
        )
        st.plotly_chart(fig_classic, width="stretch", config=CHART_CONFIG)