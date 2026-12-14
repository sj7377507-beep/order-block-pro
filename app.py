import io
import time
import warnings
from datetime import datetime

import pandas as pd
import requests
import streamlit as st
import yfinance as yf

warnings.filterwarnings("ignore")

st.set_page_config(
    page_title="OrderBlock Karkhana - Trading Dashboard",
    page_icon="📈",
    layout="wide",
)

st.markdown("""
<style>
.stApp { background:#080d18; color:#e5e7eb; }
[data-testid="stSidebar"] { background:#101827; }
div[data-testid="stMetric"] {
    background:#111c2e; border:1px solid #263449;
    padding:12px; border-radius:10px;
}
</style>
""", unsafe_allow_html=True)


@st.cache_data(ttl=3600, show_spinner=False)
def get_all_nse_symbols():
    url = "https://archives.nseindia.com/content/equities/EQUITY_L.csv"
    headers = {"User-Agent": "Mozilla/5.0"}
    try:
        response = requests.get(url, headers=headers, timeout=15)
        response.raise_for_status()
        df = pd.read_csv(io.StringIO(response.text))
        if "SERIES" in df.columns:
            df = df[df["SERIES"].astype(str).str.strip().eq("EQ")]
        symbols = df["SYMBOL"].dropna().astype(str).str.strip()
        return [f"{s}.NS" for s in symbols if s]
    except Exception:
        return [
            "RELIANCE.NS", "TCS.NS", "HDFCBANK.NS", "INFY.NS",
            "ICICIBANK.NS", "SBIN.NS", "TATAMOTORS.NS", "WIPRO.NS",
            "ITC.NS", "BHARTIARTL.NS", "LT.NS", "AXISBANK.NS",
        ]


ALL_NSE_SYMBOLS = get_all_nse_symbols()


def extract_frame(raw, symbol, symbols):
    if raw is None or raw.empty:
        return pd.DataFrame()
    try:
        frame = raw.copy() if len(symbols) == 1 else raw[symbol].copy()
    except Exception:
        try:
            frame = raw.xs(symbol, axis=1, level=0).copy()
        except Exception:
            try:
                frame = raw.xs(symbol, axis=1, level=1).copy()
            except Exception:
                return pd.DataFrame()
    if isinstance(frame.columns, pd.MultiIndex):
        frame.columns = frame.columns.get_level_values(0)
    frame = frame.loc[:, ~frame.columns.duplicated()]
    cols = ["Open", "High", "Low", "Close", "Volume"]
    if not all(c in frame.columns for c in cols):
        return pd.DataFrame()
    return frame[cols].dropna(subset=["Open", "High", "Low", "Close"])


@st.cache_data(ttl=180, show_spinner=False)
def fetch_market_snapshot(symbols):
    rows = []
    chunk_size = 80
    total = max(len(symbols), 1)
    label, bar = st.empty(), st.progress(0)

    for start in range(0, len(symbols), chunk_size):
        chunk = symbols[start:start + chunk_size]
        scanned = min(start + len(chunk), total)
        pct = int(scanned / total * 100)

        label.markdown(
            f"**Scanning NSE Market Data: {pct}%** "
            f"({scanned:,} / {total:,} stocks)"
        )
        bar.progress(pct)

        try:
            raw = yf.download(
                chunk, period="5d", interval="1d", group_by="ticker",
                progress=False, threads=True, auto_adjust=True,
            )

            for symbol in chunk:
                frame = extract_frame(raw, symbol, chunk)
                if frame.empty:
                    continue

                close = frame["Close"].dropna()
                if close.empty:
                    continue

                ltp = float(close.iloc[-1])
                prev = float(close.iloc[-2]) if len(close) > 1 else ltp
                change = ltp - prev
                pct_change = change / prev * 100 if prev else 0
                volume = int(frame["Volume"].fillna(0).iloc[-1])

                rows.append({
                    "Symbol": symbol.replace(".NS", ""),
                    "LTP": round(ltp, 2),
                    "Change": round(change, 2),
                    "P_Change": round(pct_change, 2),
                    "Volume": volume,
                    "Volume_Str": (
                        f"{volume/1_000_000:.2f}M"
                        if volume >= 1_000_000
                        else f"{volume/1_000:.1f}K"
                    ),
                    "Abs_Move": abs(pct_change),
                })

        except Exception:
            continue

    label.markdown("**Scanning NSE Market Data: 100% — Complete**")
    bar.progress(100)
    time.sleep(0.2)
    label.empty()
    bar.empty()

    return pd.DataFrame(rows)


def render_stock_chart(symbol):
    st.markdown(f"### 📊 Price Chart: **{symbol}**")

    try:
        hist = yf.Ticker(f"{symbol}.NS").history(
            period="1mo", interval="15m", auto_adjust=True
        )

        if hist.empty:
            hist = yf.Ticker(f"{symbol}.NS").history(
                period="6mo", interval="1d", auto_adjust=True
            )

        if hist.empty:
            st.warning("Is stock ka chart data available nahi hai.")
            return

        latest = hist.iloc[-1]
        previous = hist.iloc[-2] if len(hist) > 1 else latest

        diff = float(latest["Close"] - previous["Close"])
        pct = diff / float(previous["Close"]) * 100 if previous["Close"] else 0

        a, b, c, d = st.columns(4)

        a.metric("LTP", f"₹{latest['Close']:.2f}", f"{diff:.2f} ({pct:.2f}%)")
        b.metric("Period High", f"₹{hist['High'].max():.2f}")
        c.metric("Period Low", f"₹{hist['Low'].min():.2f}")
        d.metric("Latest Volume", f"{int(latest['Volume']):,}")

        st.line_chart(hist["Close"], color="#00e676")

    except Exception as exc:
        st.error(f"Chart load error: {exc}")


def calculate_rsi(series, period=14):
    delta = series.diff()
    gain = delta.clip(lower=0).ewm(alpha=1/period, adjust=False).mean()
    loss = -delta.clip(upper=0).ewm(alpha=1/period, adjust=False).mean()
    rs = gain / loss.replace(0, pd.NA)
    return (100 - 100/(1+rs)).fillna(50)


def resample_ohlcv(frame, rule):
    return frame.resample(rule).agg({
        "Open": "first",
        "High": "max",
        "Low": "min",
        "Close": "last",
        "Volume": "sum"
    }).dropna(subset=["Open", "High", "Low", "Close"])


def timeframe_direction(frame):
    if len(frame) < 5:
        return "N/A"

    close = frame["Close"]

    fast = close.ewm(span=9, adjust=False).mean().iloc[-1]
    slow = close.ewm(span=21, adjust=False).mean().iloc[-1]

    if fast > slow and close.iloc[-1] > fast:
        return "BULLISH"

    if fast < slow and close.iloc[-1] < fast:
        return "BEARISH"

    return "NEUTRAL"


def analyze_one_stock(intraday, daily, symbol, lookback=20):

    if intraday.empty or daily.empty or len(intraday) < 30 or len(daily) < 6:
        return None

    intraday, daily = intraday.sort_index(), daily.sort_index()

    bars = intraday.iloc[:-1].copy() if len(intraday) > 2 else intraday.copy()

    if len(bars) < max(25, lookback + 1):
        return None

    latest = bars.iloc[-1]

    # Original 20 candle analysis - unchanged
    prior = bars.iloc[-21:-1]

    if len(prior) < 15:
        return None

    price = float(latest["Close"])

    resistance = float(prior["High"].max())
    support = float(prior["Low"].min())

    avg_vol = float(prior["Volume"].mean())

    vol = float(latest["Volume"]) if pd.notna(latest["Volume"]) else 0

    rvol = vol / avg_vol if avg_vol > 0 else 0

    candle_range = float(latest["High"] - latest["Low"])

    body = abs(float(latest["Close"] - latest["Open"]))

    body_pct = body / candle_range * 100 if candle_range > 0 else 0

    bull_candle = latest["Close"] > latest["Open"]
    bear_candle = latest["Close"] < latest["Open"]

    rsi = float(calculate_rsi(bars["Close"]).iloc[-1])

    # Original daily analysis - unchanged
    completed_daily = daily.iloc[:-1] if len(daily) > 2 else daily

    base = completed_daily.tail(5)

    if len(base) < 3:
        return None

    base_high = float(base["High"].max())
    base_low = float(base["Low"].min())

    base_range = (
        (base_high-base_low)/base_low*100
        if base_low > 0 else 999
    )

    consolidating = base_range <= 6

    tf15 = timeframe_direction(resample_ohlcv(bars, "15min"))
    tf30 = timeframe_direction(resample_ohlcv(bars, "30min"))
    tf60 = timeframe_direction(resample_ohlcv(bars, "60min"))
    tfd = timeframe_direction(completed_daily)

    bull_break = (
        price > resistance
        and bull_candle
        and body_pct >= 45
        and rvol >= 2
    )

    bear_break = (
        price < support
        and bear_candle
        and body_pct >= 45
        and rvol >= 2
    )

    bull_warning = (
        consolidating
        and price >= resistance*.995
        and rvol >= 1.3
        and bull_candle
    )

    bear_warning = (
        consolidating
        and price <= support*1.005
        and rvol >= 1.3
        and bear_candle
    )

    # ==========================================
    # NEW: RANGE BREAKOUT DETECTOR
    # ==========================================

    range_prior = bars.iloc[-lookback-1:-1]

    range_high = float(range_prior["High"].max())
    range_low = float(range_prior["Low"].min())

    range_pct = (
        (range_high - range_low) / range_low * 100
        if range_low > 0 else 999
    )

    range_avg_volume = float(range_prior["Volume"].mean())

    range_volume = (
        float(latest["Volume"])
        if pd.notna(latest["Volume"]) else 0
    )

    range_rvol = (
        range_volume / range_avg_volume
        if range_avg_volume > 0 else 0
    )

    range_valid = range_pct <= 2.5

    bull_range_break = (
        range_valid
        and price > range_high
        and bull_candle
        and body_pct >= 50
        and range_rvol >= 1.5
    )

    bear_range_break = (
        range_valid
        and price < range_low
        and bear_candle
        and body_pct >= 50
        and range_rvol >= 1.5
    )

    range_breakout = bull_range_break or bear_range_break

    # ==========================================
    # SIGNAL GENERATION
    # ==========================================

    if bull_range_break:
        signal, direction = "RANGE BREAKOUT", "BULLISH"

    elif bear_range_break:
        signal, direction = "RANGE BREAKDOWN", "BEARISH"

    elif bull_break and rsi >= 52:
        signal, direction = "BREAKOUT CONFIRMED", "BULLISH"

    elif bear_break and rsi <= 48:
        signal, direction = "BREAKDOWN CONFIRMED", "BEARISH"

    elif bull_warning:
        signal, direction = "POSSIBLE BREAKOUT", "BULLISH"

    elif bear_warning:
        signal, direction = "POSSIBLE BREAKDOWN", "BEARISH"

    elif consolidating:
        signal, direction = "WATCH - CONSOLIDATION", "SIDEWAYS"

    elif rvol >= 2 and bull_candle:
        signal, direction = "UNUSUAL BUYING VOLUME", "BULLISH"

    elif rvol >= 2 and bear_candle:
        signal, direction = "UNUSUAL SELLING VOLUME", "BEARISH"

    else:
        signal, direction = "NORMAL", "NEUTRAL"

    tf_confirm = sum(
        x == ("BULLISH" if direction == "BULLISH" else "BEARISH")
        for x in [tf15, tf30, tf60, tfd]
    ) if direction in ("BULLISH", "BEARISH") else 0

    score = min(
        100,
        int(
            min(rvol/3, 1)*35
            + min(body_pct/100, 1)*20
            + (20 if consolidating else 0)
            + (15 if (bull_break or bear_break) else 0)
            + (10 if tf_confirm >= 2 else 0)
        )
    )

    return {
        "Symbol": symbol.replace(".NS", ""),
        "LTP": round(price, 2),
        "Signal": signal,
        "Direction": direction,
        "RVOL": round(rvol, 2),
        "RSI": round(rsi, 1),
        "Daily Base Range %": round(base_range, 2),
        "Support": round(support, 2),
        "Resistance": round(resistance, 2),
        "Momentum Score": score,
        "15m": tf15,
        "30m": tf30,
        "1H": tf60,
        "Daily": tfd,

        # NEW RANGE BREAKOUT COLUMNS
        "Range Breakout": range_breakout,
        "Range %": round(range_pct, 2),
        "Range Candles": lookback,
        "Range High": round(range_high, 2),
        "Range Low": round(range_low, 2),
        "Range RVOL": round(range_rvol, 2),
    }


@st.cache_data(ttl=180, show_spinner=False)
def scan_momentum_market(symbols, lookback=20):

    results, errors = [], 0

    chunk_size = 35

    label, bar = st.empty(), st.progress(0)

    total = max(len(symbols), 1)

    for start in range(0, len(symbols), chunk_size):

        chunk = symbols[start:start+chunk_size]

        scanned = min(start+len(chunk), total)

        pct = int(scanned/total*100)

        label.markdown(
            f"**AI Momentum Scanner: {pct}%** "
            f"({scanned:,} / {total:,} stocks)"
        )

        bar.progress(pct)

        try:

            intra_raw = yf.download(
                chunk,
                period="5d",
                interval="5m",
                group_by="ticker",
                progress=False,
                threads=True,
                auto_adjust=True,
                prepost=False
            )

            daily_raw = yf.download(
                chunk,
                period="3mo",
                interval="1d",
                group_by="ticker",
                progress=False,
                threads=True,
                auto_adjust=True,
                prepost=False
            )

            for symbol in chunk:

                try:

                    intra = extract_frame(intra_raw, symbol, chunk)

                    daily = extract_frame(daily_raw, symbol, chunk)

                    row = analyze_one_stock(
                        intra, daily, symbol, lookback
                    )

                    if row:
                        results.append(row)

                except Exception:
                    errors += 1

        except Exception:
            errors += len(chunk)

    label.markdown("**AI Momentum Scanner: 100% — Complete**")

    bar.progress(100)

    time.sleep(.2)

    label.empty()
    bar.empty()

    return pd.DataFrame(results), errors


@st.cache_data(ttl=180, show_spinner=False)
def scan_multi_day_range_breakouts(symbols, range_days=5):
    """Find only stocks breaking a tight multi-day range with a strong 5m candle."""
    results, errors = [], 0
    # One intraday download per batch; derive daily range from the same data.
    # Larger batches reduce Yahoo Finance requests substantially.
    chunk_size = 80
    label, bar = st.empty(), st.progress(0)
    total = max(len(symbols), 1)

    for start in range(0, len(symbols), chunk_size):
        chunk = symbols[start:start + chunk_size]
        scanned = min(start + len(chunk), total)
        pct = int(scanned / total * 100)
        label.markdown(f"**Range Breakout Scan: {pct}%** ({scanned:,} / {total:,} stocks)")
        bar.progress(pct)

        try:
            intra_raw = yf.download(
                chunk, period="7d", interval="5m", group_by="ticker",
                progress=False, threads=True, auto_adjust=True,
                prepost=False, timeout=20
            )

            for symbol in chunk:
                try:
                    intra = extract_frame(intra_raw, symbol, chunk).sort_index()
                    if len(intra) < 22:
                        continue

                    # Build daily OHLCV from the already-downloaded 5m candles,
                    # avoiding a second Yahoo request for every batch.
                    daily = intra.groupby(intra.index.date).agg({
                        "Open": "first", "High": "max", "Low": "min",
                        "Close": "last", "Volume": "sum"
                    }).dropna(subset=["Open", "High", "Low", "Close"])
                    if len(daily) < range_days + 1:
                        continue

                    # Ignore the latest (possibly unfinished) 5m candle and
                    # latest daily session, matching the original scan logic.
                    bars = intra.iloc[:-1]
                    completed_daily = daily.iloc[:-1]
                    if len(bars) < 22 or len(completed_daily) < range_days:
                        continue

                    base = completed_daily.tail(range_days)
                    range_high = float(base["High"].max())
                    range_low = float(base["Low"].min())
                    if range_low <= 0:
                        continue
                    range_pct = (range_high - range_low) / range_low * 100
                    if range_pct > 2.5:
                        continue

                    latest = bars.iloc[-1]
                    prior = bars.iloc[-21:-1]
                    candle_range = float(latest["High"] - latest["Low"])
                    body_pct = (abs(float(latest["Close"] - latest["Open"])) / candle_range * 100) if candle_range > 0 else 0
                    avg_volume = float(prior["Volume"].mean())
                    latest_volume = float(latest["Volume"]) if pd.notna(latest["Volume"]) else 0
                    rvol = latest_volume / avg_volume if avg_volume > 0 else 0
                    price = float(latest["Close"])

                    if price > range_high and latest["Close"] > latest["Open"] and body_pct >= 50 and rvol >= 1.5:
                        direction = "UP BREAKOUT"
                    elif price < range_low and latest["Close"] < latest["Open"] and body_pct >= 50 and rvol >= 1.5:
                        direction = "DOWN BREAKOUT"
                    else:
                        continue

                    results.append({
                        "Symbol": symbol.replace(".NS", ""),
                        "LTP": round(price, 2),
                        "Breakout": direction,
                        "Range Days": range_days,
                        "Range %": round(range_pct, 2),
                        "Range High": round(range_high, 2),
                        "Range Low": round(range_low, 2),
                        "5m Volume x": round(rvol, 2),
                    })
                except Exception:
                    errors += 1
        except Exception:
            errors += len(chunk)

    label.markdown("**Range Breakout Scan: 100% — Complete**")
    bar.progress(100)
    time.sleep(0.2)
    label.empty()
    bar.empty()
    return pd.DataFrame(results), errors


# ==========================================
# SESSION STATE
# ==========================================

if "selected_stock" not in st.session_state:
    st.session_state.selected_stock = "RELIANCE"

if "momentum_results" not in st.session_state:
    st.session_state.momentum_results = pd.DataFrame()

if "market_results" not in st.session_state:
    st.session_state.market_results = pd.DataFrame()

if "range_breakout_results" not in st.session_state:
    st.session_state.range_breakout_results = pd.DataFrame()


# ==========================================
# SIDEBAR
# ==========================================

st.sidebar.title("📌 OrderBlock Karkhana")

page = st.sidebar.radio(
    "Go to Page",
    ["🚀 SUPER INTRADAY", "⚡ Instant Move", "🎯 RANGE BREAKOUT ONLY"],
    format_func=lambda item: (
        f"1. {item}" if item == "🚀 SUPER INTRADAY"
        else f"2. {item}" if item == "⚡ Instant Move"
        else f"3. {item}"
    ),
)

st.sidebar.caption(f"NSE symbols loaded: {len(ALL_NSE_SYMBOLS)}")

st.sidebar.caption("Data: Yahoo Finance / yfinance")


def load_market_data():

    with st.spinner("Loading NSE market snapshot..."):

        df = fetch_market_snapshot(ALL_NSE_SYMBOLS)

    st.session_state.market_results = df

    return df


def stock_buttons(frame, prefix):

    if frame.empty:
        st.info("No stocks available in this section.")
        return

    for _, row in frame.iterrows():

        label = (
            f"{row['Symbol']} | ₹{row['LTP']} "
            f"({row['P_Change']:+.2f}%)"
        )

        if st.button(
            label,
            key=f"{prefix}_{row['Symbol']}",
            use_container_width=True
        ):

            st.session_state.selected_stock = row["Symbol"]


# ==========================================
# SUPER INTRADAY
# ==========================================

if page == "🚀 SUPER INTRADAY":

    st.title("🚀 SUPER INTRADAY FAST SCANNER")

    st.caption(
        "Top NSE gainers and losers based on latest available daily data."
    )

    if st.button("🔄 Refresh Market Data", key="refresh_super"):

        fetch_market_snapshot.clear()

        st.rerun()

    df = load_market_data()

    if not df.empty:

        advances = int((df["P_Change"] > 0).sum())

        breadth = advances / len(df) * 100

        a, b, c = st.columns(3)

        a.metric(
            "Market Breadth",
            "BULLISH 🟢" if breadth >= 50 else "BEARISH 🔴"
        )

        b.metric("Advances", advances)

        c.metric("Scanned", len(df))

        left, right = st.columns(2)

        with left:

            st.subheader("🟢 TOP 20 BULLISH STOCKS")

            stock_buttons(
                df.sort_values(
                    "P_Change", ascending=False
                ).head(20),
                "super_bull"
            )

        with right:

            st.subheader("🔴 TOP 20 BEARISH STOCKS")

            stock_buttons(
                df.sort_values(
                    "P_Change"
                ).head(20),
                "super_bear"
            )

        st.divider()

        render_stock_chart(st.session_state.selected_stock)

    else:

        st.warning("Market data unavailable. Please retry later.")


# ==========================================
# INSTANT MOVE
# ==========================================

elif page == "⚡ Instant Move":

    st.title("⚡ INSTANT MOVE SCANNER")

    st.caption(
        "Largest daily price movers + Smart Money sudden momentum detection."
    )

    if st.button("🔄 Refresh Market Data", key="refresh_instant"):

        fetch_market_snapshot.clear()

        st.rerun()

    df = load_market_data()

    if not df.empty:

        st.subheader("⚡ TOP 20 INSTANT MOVERS")

        stock_buttons(
            df.sort_values(
                "Abs_Move", ascending=False
            ).head(20),
            "instant_move"
        )

        st.divider()

        render_stock_chart(st.session_state.selected_stock)

    else:

        st.warning("Market data unavailable.")

    st.divider()

    st.header("🧠 AI SUDDEN MOMENTUM & BREAKOUT DETECTOR")

    st.caption(
        "Find stocks that consolidate and then show unusual volume, breakout or breakdown."
    )

    # ==========================================
    # ORIGINAL SCAN LIMIT
    # ==========================================

    scan_limit = st.selectbox(
        "Scan universe",
        ["Full NSE list", "First 300 symbols", "First 100 symbols"],
        index=0
    )

    symbols_to_scan = ALL_NSE_SYMBOLS

    if scan_limit == "First 300 symbols":

        symbols_to_scan = ALL_NSE_SYMBOLS[:300]

    elif scan_limit == "First 100 symbols":

        symbols_to_scan = ALL_NSE_SYMBOLS[:100]

    # ==========================================
    # NEW: RANGE CANDLE SELECTION
    # ==========================================

    st.divider()

    st.subheader("🚀 RANGE BREAKOUT SETTINGS")

    lookback = st.selectbox(
        "Previous Range Candles (5 Minutes)",

        [20, 40, 60],

        index=0,

        format_func=lambda x: {
            20: "20 Candles - 100 Minutes",
            40: "40 Candles - 200 Minutes",
            60: "60 Candles - 300 Minutes"
        }[x]
    )

    st.caption(
        "Scanner selected candles ki previous range check karega "
        "aur range ke bahar strong candle close hone par stock dikhayega."
    )

    # ==========================================
    # SCAN BUTTON
    # ==========================================

    if st.button(
        "🚀 SCAN FOR SUDDEN SMART MONEY-LIKE MOVES",
        type="primary",
        use_container_width=True
    ):

        scan_momentum_market.clear()

        with st.spinner("Downloading intraday and daily candles..."):

            result, errors = scan_momentum_market(
                symbols_to_scan,
                lookback
            )

        st.session_state.momentum_results = result

        st.session_state.momentum_scan_time = (
            datetime.now().strftime("%d-%m-%Y %H:%M:%S")
        )

        st.session_state.momentum_errors = errors

        st.session_state.momentum_lookback = lookback

    # ==========================================
    # RESULTS
    # ==========================================

    mdf = st.session_state.momentum_results

    if not mdf.empty:

        st.caption(
            f"Last scan: "
            f"{st.session_state.get('momentum_scan_time','N/A')} "
            f"| Analysed: {len(mdf)} "
            f"| Errors/skips: "
            f"{st.session_state.get('momentum_errors',0)}"
        )

        # ======================================
        # NEW: RANGE BREAKOUT BIG MOVES
        # ======================================

        st.divider()

        st.header("🚀 RANGE BREAKOUT - BIG MOVES")

        st.caption(
            f"Previous "
            f"{st.session_state.get('momentum_lookback',20)} "
            f"completed 5-minute candles ki range break karne wale stocks."
        )

        range_stocks = mdf[
            mdf["Range Breakout"] == True
        ].copy()

        bullish_range = range_stocks[
            range_stocks["Direction"] == "BULLISH"
        ].sort_values(
            "Momentum Score",
            ascending=False
        )

        bearish_range = range_stocks[
            range_stocks["Direction"] == "BEARISH"
        ].sort_values(
            "Momentum Score",
            ascending=False
        )

        a, b, c = st.columns(3)

        a.metric(
            "🚀 Total Range Breakouts",
            len(range_stocks)
        )

        b.metric(
            "🟢 Bullish Breakouts",
            len(bullish_range)
        )

        c.metric(
            "🔴 Bearish Breakdowns",
            len(bearish_range)
        )

        st.subheader("🟢 BULLISH RANGE BREAKOUT")

        if not bullish_range.empty:

            st.dataframe(
                bullish_range[
                    [
                        "Symbol",
                        "LTP",
                        "Signal",
                        "Range Candles",
                        "Range %",
                        "Range High",
                        "Range Low",
                        "Range RVOL",
                        "RSI",
                        "Momentum Score"
                    ]
                ],
                use_container_width=True,
                hide_index=True
            )

        else:

            st.info("No confirmed bullish range breakouts found.")

        st.subheader("🔴 BEARISH RANGE BREAKDOWN")

        if not bearish_range.empty:

            st.dataframe(
                bearish_range[
                    [
                        "Symbol",
                        "LTP",
                        "Signal",
                        "Range Candles",
                        "Range %",
                        "Range High",
                        "Range Low",
                        "Range RVOL",
                        "RSI",
                        "Momentum Score"
                    ]
                ],
                use_container_width=True,
                hide_index=True
            )

        else:

            st.info("No confirmed bearish range breakdowns found.")

        # ======================================
        # ORIGINAL RESULTS - UNCHANGED
        # ======================================

        bullish = mdf[
            mdf["Direction"] == "BULLISH"
        ].sort_values(
            "Momentum Score",
            ascending=False
        )

        bearish = mdf[
            mdf["Direction"] == "BEARISH"
        ].sort_values(
            "Momentum Score",
            ascending=False
        )

        sideways = mdf[
            mdf["Direction"] == "SIDEWAYS"
        ].sort_values(
            "Momentum Score",
            ascending=False
        )

        early = mdf[
            mdf["Signal"].isin(
                ["POSSIBLE BREAKOUT", "POSSIBLE BREAKDOWN"]
            )
        ].sort_values(
            "Momentum Score",
            ascending=False
        )

        a, b, c, d = st.columns(4)

        a.metric("🟢 Bullish candidates", len(bullish))

        b.metric("🔴 Bearish candidates", len(bearish))

        c.metric("🟡 Consolidating", len(sideways))

        d.metric("⚡ Early warnings", len(early))

        st.subheader("🚀 TOP BULLISH BREAKOUT / MOMENTUM")

        st.dataframe(
            bullish.head(20),
            use_container_width=True,
            hide_index=True
        )

        st.subheader("🔻 TOP BEARISH BREAKDOWN / MOMENTUM")

        st.dataframe(
            bearish.head(20),
            use_container_width=True,
            hide_index=True
        )

        st.subheader("⚠️ EARLY BREAKOUT / BREAKDOWN WARNINGS")

        st.dataframe(
            early.head(20),
            use_container_width=True,
            hide_index=True
        )

        st.subheader("📦 CONSOLIDATION WATCHLIST")

        st.dataframe(
            sideways.head(20),
            use_container_width=True,
            hide_index=True
        )

        csv = mdf.to_csv(index=False).encode("utf-8")

        st.download_button(
            "⬇️ Download scanner results (CSV)",
            csv,
            "orderblock_karkhana_momentum_scan.csv",
            "text/csv"
        )

    else:

        st.info(
            "Smart Money-like scanner abhi run nahi hua. "
            "Scan button dabayein."
        )

    st.warning(
        "Note: Yahoo Finance intraday data delayed, incomplete, unavailable "
        "or rate-limited ho sakta hai. Volume/breakout signals institutional "
        "buying ka proof nahi hain. Broker ke live chart par verify karein; "
        "ye automatic buy/sell advice nahi hai."
    )


elif page == "🎯 RANGE BREAKOUT ONLY":

    st.title("🎯 RANGE BREAKOUT ONLY")
    st.caption(
        "Sirf un NSE stocks ko dikhata hai jo pichhle 5 completed trading days "
        "ek tight range (2.5% tak) mein rahe aur ab strong 5-minute candle se "
        "range ke upar ya neeche nikle."
    )

    if st.button(
        "🔍 SCAN RANGE BREAKOUT STOCKS",
        type="primary",
        use_container_width=True,
        key="scan_range_only"
    ):
        with st.spinner("Checking tight multi-day ranges and fresh breakouts..."):
            result, errors = scan_multi_day_range_breakouts(ALL_NSE_SYMBOLS, 5)
        st.session_state.range_breakout_results = result
        st.session_state.range_breakout_scan_time = datetime.now().strftime("%d-%m-%Y %H:%M:%S")
        st.session_state.range_breakout_errors = errors

    breakout_df = st.session_state.range_breakout_results
    if not breakout_df.empty:
        st.caption(
            f"Last scan: {st.session_state.get('range_breakout_scan_time', 'N/A')} "
            f"| Matching stocks: {len(breakout_df)} "
            f"| Errors/skips: {st.session_state.get('range_breakout_errors', 0)}"
        )
        st.dataframe(
            breakout_df,
            use_container_width=True,
            hide_index=True
        )
    elif st.session_state.get("range_breakout_scan_time"):
        st.info("Abhi koi stock diye gaye breakout conditions ko match nahi karta.")
    else:
        st.info("Scan button dabayein. Sirf confirmed range breakout stocks yahan dikhenge.")
