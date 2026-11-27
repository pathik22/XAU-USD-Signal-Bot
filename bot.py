import os
import requests
import time
from datetime import datetime, date
import pytz
from dotenv import load_dotenv

load_dotenv()

# ============================================
# CONFIGURATION & RISK SETTINGS
# ============================================
TELEGRAM_TOKEN     = os.environ.get("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID   = os.environ.get("TELEGRAM_CHAT_ID")
DISCORD_WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL")
NTFY_TOPIC          = os.environ.get("NTFY_TOPIC")
TWELVEDATA_API_KEY = os.environ.get("TWELVEDATA_API_KEY")

SYMBOL       = "XAU/USD"
CAPITAL      = float(os.environ.get("CAPITAL", 200))
# Default to conservative 2% risk per trade instead of aggressive 5%
RISK_PERCENT = float(os.environ.get("RISK_PERCENT", 0.02))
RISK_AMOUNT  = CAPITAL * RISK_PERCENT

# Strict risk ceiling: lot rounding cannot exceed 15% above target risk
MAX_ALLOWED_RISK_RATIO = 1.15

MAX_TRADES_PER_DAY   = int(os.environ.get("MAX_TRADES_PER_DAY", 3))
MIN_CONFIDENCE       = 70        # Confluence threshold out of 100
MIN_SL_DOLLARS       = 3.5       # Volatility floor for Gold SL
MAX_SL_DOLLARS       = 15.0      # Hard ceiling for SL
MIN_FVG_SIZE         = 1.00      # Minimum Fair Value Gap size in dollars
EQUAL_LEVEL_TOL      = 0.60      # Max dollar difference to classify equal highs/lows
TRADE_SESSIONS_ONLY  = os.environ.get("TRADE_SESSIONS_ONLY", "True").lower() == "true"
IST                  = pytz.timezone('Asia/Kolkata')

PAPER_MODE = os.environ.get("PAPER_MODE", "True").lower() == "true"

# Standard Gold Contract: 1.00 lot = 100oz -> $1 move = $1.00 per 0.01 lot
USD_PER_DOLLAR_MOVE_PER_001_LOT = 1.0

# ============================================
# RUNTIME STATE
# ============================================
trades_today          = 0
last_trade_date       = None
last_signal_direction = None
last_signal_time      = 0

# ============================================
# MULTI-CHANNEL NOTIFICATION DISPATCHERS
# ============================================
def send_telegram(message):
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID or "your-botfather-token" in str(TELEGRAM_TOKEN) or "123456" in str(TELEGRAM_TOKEN):
        return
    url     = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = {"chat_id": TELEGRAM_CHAT_ID, "text": message, "parse_mode": "HTML"}
    try:
        r = requests.post(url, json=payload, timeout=10)
        if r.status_code != 200:
            print(f"Telegram API warning: status code {r.status_code} - {r.text}")
    except Exception as e:
        print(f"Telegram dispatch error: {e}")

def send_discord(content=None, embed=None):
    if not DISCORD_WEBHOOK_URL:
        return
    payload = {}
    if content:
        payload["content"] = content
    if embed:
        payload["embeds"] = [embed]
    try:
        r = requests.post(DISCORD_WEBHOOK_URL, json=payload, timeout=10)
        if r.status_code not in [200, 204]:
            print(f"Discord API warning: status code {r.status_code} - {r.text}")
    except Exception as e:
        print(f"Discord dispatch error: {e}")

def send_ntfy(title, message, priority="default", tags=None):
    if not NTFY_TOPIC:
        return
    url = f"https://ntfy.sh/{NTFY_TOPIC}"
    headers = {"Title": title, "Priority": priority}
    if tags:
        headers["Tags"] = tags
    try:
        r = requests.post(url, data=message.encode("utf-8"), headers=headers, timeout=10)
        if r.status_code != 200:
            print(f"ntfy API warning: status code {r.status_code} - {r.text}")
    except Exception as e:
        print(f"ntfy dispatch error: {e}")

def broadcast_alert(message_html, title="XAU/USD Bot Alert"):
    """
    Broadcasts general operational alerts to all configured mobile channels.
    """
    plain = message_html.replace("<b>", "").replace("</b>", "").replace("<i>", "").replace("</i>", "")
    if TELEGRAM_TOKEN and TELEGRAM_CHAT_ID:
        send_telegram(message_html)
    if DISCORD_WEBHOOK_URL:
        send_discord(content=plain)
    if NTFY_TOPIC:
        send_ntfy(title=title, message=plain, priority="default", tags="bell")

# ============================================
# DATA INGESTION (TWELVE DATA)
# ============================================
def get_candles(interval="5min", outputsize=100):
    """
    Fetches OHLCV candlestick series from Twelve Data with rate-limit protection.
    """
    if not TWELVEDATA_API_KEY:
        print("API Error: TWELVEDATA_API_KEY environment variable is missing.")
        return None

    url    = "https://api.twelvedata.com/time_series"
    params = {
        "symbol": SYMBOL,
        "interval": interval,
        "outputsize": outputsize,
        "apikey": TWELVEDATA_API_KEY,
        "format": "JSON"
    }
    try:
        r = requests.get(url, params=params, timeout=15)
        data = r.json()

        # Handle rate limits or provider error messages
        if "code" in data and data.get("status") == "error":
            print(f"TwelveData Provider Error ({data.get('code')}): {data.get('message')}")
            return None

        if "values" not in data:
            print(f"TwelveData Unexpected Response: {data}")
            return None

        candles = []
        for c in reversed(data["values"]):
            candles.append({
                "time":  c["datetime"],
                "open":  float(c["open"]),
                "high":  float(c["high"]),
                "low":   float(c["low"]),
                "close": float(c["close"])
            })
        return candles
    except requests.exceptions.Timeout:
        print(f"TwelveData Error: Request timed out for {interval} candles.")
        return None
    except Exception as e:
        print(f"TwelveData Fetch Exception: {e}")
        return None

# ============================================
# TECHNICAL INDICATORS
# ============================================
def calculate_atr(candles, period=14):
    """
    Calculates Average True Range (ATR) with Wilder's Smoothing.
    Used for dynamic volatility-based stop loss placement.
    """
    if len(candles) < period + 1:
        return 3.5

    tr_list = []
    for i in range(1, len(candles)):
        h = candles[i]["high"]
        l = candles[i]["low"]
        prev_c = candles[i-1]["close"]
        tr = max(h - l, abs(h - prev_c), abs(l - prev_c))
        tr_list.append(tr)

    if len(tr_list) < period:
        return sum(tr_list) / max(len(tr_list), 1)

    atr = sum(tr_list[:period]) / period
    for tr in tr_list[period:]:
        atr = (atr * (period - 1) + tr) / period

    return round(atr, 2)

def calculate_rsi(candles, period=14):
    """
    Calculates standard Wilder's Smoothed RSI across available history.
    """
    if len(candles) < period + 1:
        return 50.0

    closes = [c["close"] for c in candles]
    gains, losses = [], []
    for i in range(1, len(closes)):
        diff = closes[i] - closes[i-1]
        gains.append(max(diff, 0.0))
        losses.append(max(-diff, 0.0))

    if len(gains) < period:
        return 50.0

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period

    if avg_loss == 0:
        return 100.0

    rs = avg_gain / avg_loss
    return round(100.0 - (100.0 / (1.0 + rs)), 2)

# ============================================
# CHRONOLOGICAL SWING DETECTION (ZIGZAG)
# ============================================
def find_swings(candles, lookback=3):
    """
    Finds confirmed swing highs and lows without lookahead bias.
    Enforces chronological alternation (High -> Low -> High -> Low).
    """
    if len(candles) < (lookback * 2 + 1):
        return []

    raw_swings = []
    # Confirmed swings up to len - lookback
    for i in range(lookback, len(candles) - lookback):
        high = candles[i]["high"]
        low  = candles[i]["low"]

        is_swing_high = all(high >= candles[i - j]["high"] and high >= candles[i + j]["high"] for j in range(1, lookback + 1))
        is_swing_low  = all(low <= candles[i - j]["low"] and low <= candles[i + j]["low"] for j in range(1, lookback + 1))

        if is_swing_high and not is_swing_low:
            raw_swings.append({"index": i, "type": "HIGH", "price": high, "candle": candles[i]})
        elif is_swing_low and not is_swing_high:
            raw_swings.append({"index": i, "type": "LOW", "price": low, "candle": candles[i]})
        elif is_swing_high and is_swing_low:
            raw_swings.append({"index": i, "type": "HIGH", "price": high, "candle": candles[i]})

    if not raw_swings:
        return []

    # Clean to alternating sequence: High -> Low -> High -> Low
    alternating = [raw_swings[0]]
    for s in raw_swings[1:]:
        last = alternating[-1]
        if s["type"] == last["type"]:
            if s["type"] == "HIGH" and s["price"] > last["price"]:
                alternating[-1] = s
            elif s["type"] == "LOW" and s["price"] < last["price"]:
                alternating[-1] = s
        else:
            alternating.append(s)

    return alternating

# ============================================
# MARKET STRUCTURE: TREND, BOS & CHoCH
# ============================================
def analyze_market_structure(candles, lookback=3):
    """
    Analyzes true SMC Market Structure:
    - Bullish: Series of Higher Highs (HH) & Higher Lows (HL)
    - Bearish: Series of Lower Highs (LH) & Lower Lows (LL)
    - BOS: Break of Structure in continuation of existing trend
    - CHoCH: Change of Character (trend reversal break)
    Returns: (bias, structure_type, is_choch, last_sh, last_sl)
    """
    if len(candles) < 20:
        return "NEUTRAL", None, False, None, None

    swings = find_swings(candles, lookback=lookback)
    high_swings = [s for s in swings if s["type"] == "HIGH"]
    low_swings  = [s for s in swings if s["type"] == "LOW"]

    # Fallback to EMA trend if not enough swing points have formed yet
    closes = [c["close"] for c in candles]
    ema_fast = sum(closes[-10:]) / 10
    ema_slow = sum(closes[-30:]) / 30
    ema_bias = "BULLISH" if ema_fast > ema_slow else "BEARISH"

    if len(high_swings) < 2 or len(low_swings) < 2:
        return ema_bias, None, False, None, None

    last_sh = high_swings[-1]["price"]
    prev_sh = high_swings[-2]["price"]
    last_sl = low_swings[-1]["price"]
    prev_sl = low_swings[-2]["price"]

    curr_close = candles[-1]["close"]

    prior_bullish = last_sh > prev_sh and last_sl > prev_sl
    prior_bearish = last_sh < prev_sh and last_sl < prev_sl

    if prior_bullish:
        # Bullish market breaking below the last Higher Low confirms a Bearish CHoCH
        if curr_close < last_sl:
            return "BEARISH", "CHoCH", True, last_sh, last_sl
        # Breaking above recent confirmed Swing High is a continuation BOS
        elif curr_close > last_sh:
            return "BULLISH", "BOS", False, last_sh, last_sl
        else:
            return "BULLISH", None, False, last_sh, last_sl

    elif prior_bearish:
        # Bearish market breaking above the last Lower High confirms a Bullish CHoCH
        if curr_close > last_sh:
            return "BULLISH", "CHoCH", True, last_sh, last_sl
        # Breaking below recent confirmed Swing Low is a continuation BOS
        elif curr_close < last_sl:
            return "BEARISH", "BOS", False, last_sh, last_sl
        else:
            return "BEARISH", None, False, last_sh, last_sl

    # Consolidating / mixed structure: defer to EMA with key swing boundaries
    if curr_close > last_sh:
        return "BULLISH", "BOS", False, last_sh, last_sl
    elif curr_close < last_sl:
        return "BEARISH", "BOS", False, last_sh, last_sl

    return ema_bias, None, False, last_sh, last_sl

# ============================================
# INSTITUTIONAL ORDER BLOCK DETECTION
# ============================================
def detect_order_block(candles, bias, atr):
    """
    Identifies institutional order blocks with verified displacement:
    - Bullish OB: last bearish candle before a strong bullish impulse (displacement).
    - Bearish OB: last bullish candle before a strong bearish impulse.
    Ensures OB is unmitigated (not blown through) and verifies if price is currently inside.
    """
    if len(candles) < 15:
        return None, None, False

    curr_price = candles[-1]["close"]
    min_displacement = max(atr * 0.8, 1.5)

    if bias == "BULLISH":
        for i in range(len(candles) - 3, max(len(candles) - 20, 2), -1):
            c = candles[i]
            # Must be a bearish candle
            if c["close"] < c["open"]:
                next_closes = [candles[i+j]["close"] for j in range(1, 4) if i+j < len(candles)]
                if next_closes and (max(next_closes) - c["high"]) >= min_displacement:
                    ob_high = c["high"]
                    ob_low  = c["low"]

                    # Check if subsequent candles closed below ob_low (invalidation)
                    subsequent_closes = [candles[k]["close"] for k in range(i+1, len(candles))]
                    if any(sc < ob_low for sc in subsequent_closes):
                        continue  # OB violated

                    price_in_ob = (ob_low - 0.20) <= curr_price <= (ob_high + 0.20)
                    return round(ob_high, 2), round(ob_low, 2), price_in_ob

    elif bias == "BEARISH":
        for i in range(len(candles) - 3, max(len(candles) - 20, 2), -1):
            c = candles[i]
            # Must be a bullish candle
            if c["close"] > c["open"]:
                next_closes = [candles[i+j]["close"] for j in range(1, 4) if i+j < len(candles)]
                if next_closes and (c["low"] - min(next_closes)) >= min_displacement:
                    ob_high = c["high"]
                    ob_low  = c["low"]

                    subsequent_closes = [candles[k]["close"] for k in range(i+1, len(candles))]
                    if any(sc > ob_high for sc in subsequent_closes):
                        continue  # OB violated

                    price_in_ob = (ob_low - 0.20) <= curr_price <= (ob_high + 0.20)
                    return round(ob_high, 2), round(ob_low, 2), price_in_ob

    return None, None, False

# ============================================
# LIQUIDITY SWEEPS & STOP HUNTS
# ============================================
def detect_liquidity_sweeps(candles, swings):
    """
    Detects true liquidity sweeps:
    - Bullish Sweep (Sell-Side Liquidity Swept): Price wicks below recent swing low or equal lows,
      but the candle body rejects and closes back ABOVE the level.
    - Bearish Sweep (Buy-Side Liquidity Swept): Price wicks above recent swing high or equal highs,
      but the candle body rejects and closes back BELOW the level.
    """
    if len(candles) < 10 or not swings:
        return False, False, None

    high_levels = [s["price"] for s in swings if s["type"] == "HIGH"][-3:]
    low_levels  = [s["price"] for s in swings if s["type"] == "LOW"][-3:]

    # Check for equal highs / lows among recent swings
    has_eq_highs = False
    for i in range(len(high_levels)):
        for j in range(i+1, len(high_levels)):
            if abs(high_levels[i] - high_levels[j]) <= EQUAL_LEVEL_TOL:
                has_eq_highs = True

    has_eq_lows = False
    for i in range(len(low_levels)):
        for j in range(i+1, len(low_levels)):
            if abs(low_levels[i] - low_levels[j]) <= EQUAL_LEVEL_TOL:
                has_eq_lows = True

    # Test the most recent 2 candles for wick sweep + body rejection
    swept_high = False
    swept_low  = False
    sweep_detail = None

    eval_candles = candles[-2:]
    for c in eval_candles:
        o, h, l, cl = c["open"], c["high"], c["low"], c["close"]

        # Bearish Sweep: wicked above a key high, closed back below
        for high_lvl in high_levels:
            if h > high_lvl and cl < high_lvl:
                upper_wick = h - max(o, cl)
                if upper_wick >= 0.80:  # Confirmed rejection wick
                    swept_high = True
                    sweep_detail = f"BSL Swept @ {high_lvl:.2f} (Rejected Below)"

        # Bullish Sweep: wicked below a key low, closed back above
        for low_lvl in low_levels:
            if l < low_lvl and cl > low_lvl:
                lower_wick = min(o, cl) - l
                if lower_wick >= 0.80:  # Confirmed rejection wick
                    swept_low = True
                    sweep_detail = f"SSL Swept @ {low_lvl:.2f} (Rejected Above)"

    return swept_high, swept_low, sweep_detail

# ============================================
# FAIR VALUE GAP (FVG) RETRACEMENT ENGINE
# ============================================
def detect_fvg_mitigation(candles):
    """
    Checks if an unfilled Fair Value Gap exists and whether current price
    is actively retracing INTO the gap zone (valid SMC mitigation entry).
    """
    if len(candles) < 6:
        return None, 0, None

    curr_price = candles[-1]["close"]

    # Check recent triplets
    for i in range(len(candles) - 3, max(len(candles) - 12, 0), -1):
        c1 = candles[i]
        c3 = candles[i+2]

        # Bullish FVG: gap between c1 high and c3 low
        if c1["high"] < c3["low"]:
            gap_size = c3["low"] - c1["high"]
            if gap_size >= MIN_FVG_SIZE:
                gap_low  = c1["high"]
                gap_high = c3["low"]

                # Has price respected the gap without blowing through?
                subsequent_lows = [candles[k]["low"] for k in range(i+3, len(candles))]
                if any(sl < gap_low for sl in subsequent_lows):
                    continue  # Gap invalidated

                # Valid entry condition: price is currently inside the gap zone
                if gap_low <= curr_price <= gap_high:
                    return "BULLISH_FVG_RETEST", 1, f"{gap_low:.2f} - {gap_high:.2f}"

        # Bearish FVG: gap between c1 low and c3 high
        if c1["low"] > c3["high"]:
            gap_size = c1["low"] - c3["high"]
            if gap_size >= MIN_FVG_SIZE:
                gap_low  = c3["high"]
                gap_high = c1["low"]

                subsequent_highs = [candles[k]["high"] for k in range(i+3, len(candles))]
                if any(sh > gap_high for sh in subsequent_highs):
                    continue  # Gap invalidated

                if gap_low <= curr_price <= gap_high:
                    return "BEARISH_FVG_RETEST", 1, f"{gap_low:.2f} - {gap_high:.2f}"

    return None, 0, None

# ============================================
# CANDLESTICK PATTERNS (REJECTION / MOMENTUM)
# ============================================
def check_candle_pattern(candles):
    """
    Validates high-probability rejection and momentum patterns:
    Engulfing candles, Hammers, and Shooting Stars with structural wick validation.
    """
    if len(candles) < 2:
        return None, 0

    c_prev = candles[-2]
    c_curr = candles[-1]

    o_p, c_p = c_prev["open"], c_prev["close"]
    o, h, l, c = c_curr["open"], c_curr["high"], c_curr["low"], c_curr["close"]
    total_range = h - l

    if total_range <= 0.3:
        return None, 0

    body = abs(c - o)
    upper_wick = h - max(o, c)
    lower_wick = min(o, c) - l

    # Bullish Engulfing: previous red candle engulfed by current green candle
    if c_p < o_p and c > o and c >= o_p and o <= c_p:
        if body >= 0.65 * total_range:
            return "BULLISH_ENGULFING", 2

    # Bearish Engulfing: previous green candle engulfed by current red candle
    if c_p > o_p and c < o and c <= o_p and o >= c_p:
        if body >= 0.65 * total_range:
            return "BEARISH_ENGULFING", 2

    # Hammer: bullish rejection with long lower wick and minimal upper wick
    if lower_wick >= 2.0 * body and upper_wick <= 0.25 * total_range and body > 0.2:
        return "HAMMER_REJECTION", 1

    # Shooting Star: bearish rejection with long upper wick and minimal lower wick
    if upper_wick >= 2.0 * body and lower_wick <= 0.25 * total_range and body > 0.2:
        return "SHOOTING_STAR_REJECTION", 1

    return None, 0

# ============================================
# DYNAMIC RISK MANAGEMENT & POSITION SIZING
# ============================================
def calculate_sl_and_tp(candles, signal, ob_high, ob_low, last_sh, last_sl, atr):
    """
    Calculates structural, volatility-adjusted Stop Loss and Take Profit levels.
    """
    curr_price = candles[-1]["close"]
    buffer = max(round(atr * 0.35, 2), 0.50)

    if signal == "LONG":
        if ob_low is not None and ob_low < curr_price:
            sl_price = ob_low - buffer
        elif last_sl is not None and last_sl < curr_price:
            sl_price = last_sl - buffer
        else:
            sl_price = curr_price - (atr * 1.5)

        sl_distance = curr_price - sl_price
        sl_distance = max(sl_distance, MIN_SL_DOLLARS, round(atr * 1.2, 2))
        sl_distance = min(sl_distance, MAX_SL_DOLLARS)
        sl_price    = round(curr_price - sl_distance, 2)

        tp1_distance = round(sl_distance * 1.5, 2)
        tp2_distance = round(sl_distance * 2.0, 2)
        tp1_price    = round(curr_price + tp1_distance, 2)
        tp2_price    = round(curr_price + tp2_distance, 2)

    else:  # SHORT
        if ob_high is not None and ob_high > curr_price:
            sl_price = ob_high + buffer
        elif last_sh is not None and last_sh > curr_price:
            sl_price = last_sh + buffer
        else:
            sl_price = curr_price + (atr * 1.5)

        sl_distance = sl_price - curr_price
        sl_distance = max(sl_distance, MIN_SL_DOLLARS, round(atr * 1.2, 2))
        sl_distance = min(sl_distance, MAX_SL_DOLLARS)
        sl_price    = round(curr_price + sl_distance, 2)

        tp1_distance = round(sl_distance * 1.5, 2)
        tp2_distance = round(sl_distance * 2.0, 2)
        tp1_price    = round(curr_price - tp1_distance, 2)
        tp2_price    = round(curr_price - tp2_distance, 2)

    return sl_distance, sl_price, tp1_distance, tp1_price, tp2_distance, tp2_price

def calculate_lots(sl_dollars):
    """
    Enforces institutional capital protection:
    Calculates exact lot size based on defined risk percentage.
    Rejects the setup if minimum micro-lot (0.01) exceeds the strict risk ceiling.
    """
    if sl_dollars <= 0:
        return 0.01, 0.0, False, "Invalid Stop Loss distance."

    raw_lots = (RISK_AMOUNT / sl_dollars) * 0.01
    lots = round(raw_lots, 2)

    if lots < 0.01:
        lots = 0.01

    lots = min(lots, 0.50)
    actual_risk = sl_dollars * (lots / 0.01) * USD_PER_DOLLAR_MOVE_PER_001_LOT

    # Account safety guard: actual risk cannot exceed allowed multiplier
    max_tolerable_risk = RISK_AMOUNT * MAX_ALLOWED_RISK_RATIO
    is_safe = actual_risk <= max_tolerable_risk

    reason = "Risk within parameter." if is_safe else (
        f"Capital protection rejection: Account size (${CAPITAL:.2f}) with 0.01 lot minimum "
        f"would risk ${actual_risk:.2f}, exceeding max allowable limit of ${max_tolerable_risk:.2f}."
    )

    return lots, round(actual_risk, 2), is_safe, reason

# ============================================
# SESSION & MARKET SCHEDULE MANAGEMENT
# ============================================
def get_session():
    """
    Classifies the current global market session for Gold liquidity analysis in IST (UTC+5:30):
    - London Session: 13:00 - 18:00 IST
    - London/NY Overlap: 18:00 - 21:30 IST (Prime institutional Gold volatility)
    - New York Session: 21:30 - 03:30 AM IST (Wall Street active trading)
    - Asian Session: 05:00 - 13:00 IST
    - Broker Rollover / Off Hours: 03:30 - 04:30 AM IST (Daily spread widening maintenance)
    """
    now = datetime.now(IST)
    time_float = now.hour + (now.minute / 60.0)

    if 13.0 <= time_float < 18.0:
        return "London Session 🇬🇧", True
    elif 18.0 <= time_float < 21.5:
        return "London/NY Overlap ⚡", True
    elif time_float >= 21.5 or time_float < 3.5:
        return "New York Session 🗽", True
    elif 5.0 <= time_float < 13.0:
        return "Asian Session 🌏", False
    else:
        return "Broker Rollover Break 🌙", False

def is_market_open(now_dt=None):
    """
    Accurate Forex/Gold market schedule in IST (UTC+5:30):
    - Market closes for weekend: Saturday morning at ~03:30/04:00 AM IST (Friday 5:00 PM EST).
    - Market reopens for week: Monday morning at 03:30 AM IST (Sunday 5:00 PM EST).
    - Daily rollover break: 03:30 AM - 04:30 AM IST (Tue - Fri).
    """
    if now_dt is None:
        now_dt = datetime.now(IST)

    weekday = now_dt.weekday()  # Monday=0, ..., Saturday=5, Sunday=6
    time_float = now_dt.hour + (now_dt.minute / 60.0)

    # Saturday: Open until Friday US close at ~03:30/04:00 AM IST
    if weekday == 5:
        if time_float >= 3.75:  # Closes after 03:45 AM IST Saturday
            return False, "Weekend (Market Closed until Monday 03:30 AM IST)"
        return True, "Friday NY Session Final Hours"

    # Sunday: Market is completely closed all day until Monday 03:30 AM IST
    if weekday == 6:
        return False, "Weekend (Market Closed until Monday 03:30 AM IST)"

    # Monday: Closed until Sunday NY open at 03:30 AM IST
    if weekday == 0:
        if time_float < 3.5:
            return False, "Weekend (Opening Monday at 03:30 AM IST)"
        return True, "Market Open"

    # Tuesday - Friday: Daily 1-hr rollover spread break (03:30 - 04:30 AM IST)
    if 3.5 <= time_float < 4.5:
        return False, "Daily Broker Rollover Break (03:30 - 04:30 AM IST)"

    return True, "Market Open"

# ============================================
# SIGNAL GENERATION ENGINE
# ============================================
def generate_signal(candles_5m, candles_15m):
    """
    Institutional SMC Confluence Engine:
    - 15M Macro Structure Gate (Direction must align)
    - 5M Micro Structure Confirmation
    - Zone Retest (Order Block, FVG Mitigation, or Liquidity Sweep)
    - Momentum & Candlestick Confirmation
    - ATR-based Risk & Safe Lot Sizing
    """
    if not candles_5m or not candles_15m:
        return None

    session_name, is_active_session = get_session()
    if TRADE_SESSIONS_ONLY and not is_active_session:
        print(f"Session Filter: Current session ({session_name}) is outside active institutional hours. Skipping.")
        return None

    curr_price = candles_5m[-1]["close"]
    atr_5m     = calculate_atr(candles_5m, 14)

    # 1. Macro 15M Structure Gate
    tf_bias, tf_bos, tf_choch, tf_sh, tf_sl = analyze_market_structure(candles_15m, lookback=3)
    if tf_bias == "NEUTRAL":
        print(f"Price: {curr_price:.2f} | 15M Macro Structure is NEUTRAL. Standing aside.")
        return None

    # 2. 5M Micro Analysis
    m5_bias, m5_bos, m5_choch, m5_sh, m5_sl = analyze_market_structure(candles_5m, lookback=3)
    swings_5m = find_swings(candles_5m, lookback=3)

    swept_high, swept_low, sweep_detail = detect_liquidity_sweeps(candles_5m, swings_5m)
    ob_high, ob_low, price_in_ob        = detect_order_block(candles_5m, tf_bias, atr_5m)
    fvg_type, fvg_score, fvg_zone       = detect_fvg_mitigation(candles_5m)
    pattern, pat_score                  = check_candle_pattern(candles_5m)
    rsi                                 = calculate_rsi(candles_5m, 14)

    print(f"\n--- INSTITUTIONAL MARKET SCAN ---")
    print(f"Price:        {curr_price:.2f} | ATR: {atr_5m:.2f} | Session: {session_name}")
    print(f"15M Macro:    {tf_bias} | Event: {tf_bos or 'None'} | CHoCH: {tf_choch}")
    print(f"5M Micro:     {m5_bias} | Event: {m5_bos or 'None'} | CHoCH: {m5_choch}")
    print(f"Order Block:  High={ob_high} Low={ob_low} In_OB={price_in_ob}")
    print(f"Liquidity:    SweptHigh={swept_high} SweptLow={swept_low} ({sweep_detail})")
    print(f"FVG Retest:   {fvg_type} ({fvg_zone})")
    print(f"Candle Pat:   {pattern}")
    print(f"Wilder RSI:   {rsi:.2f}")

    # 3. Confluence Scoring
    long_score, long_reasons   = 0, []
    short_score, short_reasons = 0, []

    # A. 15M Macro Structure (30 pts base)
    if tf_bias == "BULLISH":
        long_score += 30
        long_reasons.append(f"15M Macro Bullish ({tf_bos or 'Trend'}{' + CHoCH Reversal' if tf_choch else ''})")
    elif tf_bias == "BEARISH":
        short_score += 30
        short_reasons.append(f"15M Macro Bearish ({tf_bos or 'Trend'}{' + CHoCH Reversal' if tf_choch else ''})")

    # B. 5M Structure Alignment (15 pts)
    if m5_bias == "BULLISH" and tf_bias == "BULLISH":
        long_score += 15
        long_reasons.append(f"5M Structure Aligned ({m5_bos or 'Bullish Structure'})")
    elif m5_bias == "BEARISH" and tf_bias == "BEARISH":
        short_score += 15
        short_reasons.append(f"5M Structure Aligned ({m5_bos or 'Bearish Structure'})")

    # C. Execution Zone Confluence: Order Block, FVG Retest, or Liquidity Sweep (Up to 30 pts)
    has_valid_long_zone  = False
    has_valid_short_zone = False

    if price_in_ob and tf_bias == "BULLISH":
        long_score += 20
        has_valid_long_zone = True
        long_reasons.append(f"Price Retesting Bullish Order Block ({ob_low:.2f} - {ob_high:.2f})")
    elif price_in_ob and tf_bias == "BEARISH":
        short_score += 20
        has_valid_short_zone = True
        short_reasons.append(f"Price Retesting Bearish Order Block ({ob_low:.2f} - {ob_high:.2f})")

    if swept_low and tf_bias == "BULLISH":
        long_score += 20
        has_valid_long_zone = True
        long_reasons.append(f"Sell-Side Liquidity Swept with Rejection ({sweep_detail})")
    if swept_high and tf_bias == "BEARISH":
        short_score += 20
        has_valid_short_zone = True
        short_reasons.append(f"Buy-Side Liquidity Swept with Rejection ({sweep_detail})")

    if fvg_type == "BULLISH_FVG_RETEST" and tf_bias == "BULLISH":
        long_score += 15
        has_valid_long_zone = True
        long_reasons.append(f"Bullish FVG Retest & Respected ({fvg_zone})")
    elif fvg_type == "BEARISH_FVG_RETEST" and tf_bias == "BEARISH":
        short_score += 15
        has_valid_short_zone = True
        short_reasons.append(f"Bearish FVG Retest & Respected ({fvg_zone})")

    # D. Candlestick Confirmation (10-15 pts)
    if pattern in ["BULLISH_ENGULFING", "HAMMER_REJECTION"]:
        long_score += pat_score * 7
        long_reasons.append(f"Candle Rejection: {pattern}")
    elif pattern in ["BEARISH_ENGULFING", "SHOOTING_STAR_REJECTION"]:
        short_score += pat_score * 7
        short_reasons.append(f"Candle Rejection: {pattern}")

    # E. RSI Momentum Health (8 pts)
    if rsi <= 40 and tf_bias == "BULLISH":
        long_score += 8
        long_reasons.append(f"RSI Pullback to Support ({rsi:.1f})")
    elif rsi >= 60 and tf_bias == "BEARISH":
        short_score += 8
        short_reasons.append(f"RSI Pullback to Resistance ({rsi:.1f})")

    print(f"Confluence Scores -> LONG: {long_score} | SHORT: {short_score} (Required: {MIN_CONFIDENCE}+)")

    # 4. Signal Determination
    signal, score, reasons = None, 0, []

    if long_score > short_score and long_score >= MIN_CONFIDENCE and tf_bias == "BULLISH":
        if not has_valid_long_zone:
            print("Setup rejected: No primary execution zone (OB, FVG Retest, or Liquidity Sweep).")
            return None
        signal  = "LONG"
        score   = min(long_score, 98)
        reasons = long_reasons

    elif short_score > long_score and short_score >= MIN_CONFIDENCE and tf_bias == "BEARISH":
        if not has_valid_short_zone:
            print("Setup rejected: No primary execution zone (OB, FVG Retest, or Liquidity Sweep).")
            return None
        signal  = "SHORT"
        score   = min(short_score, 98)
        reasons = short_reasons

    if not signal:
        print("No high-confluence setup identified.")
        return None

    # 5. Volatility-Adjusted Stops and Targets
    sl_dist, sl_price, tp1_dist, tp1_price, tp2_dist, tp2_price = calculate_sl_and_tp(
        candles_5m, signal, ob_high, ob_low, m5_sh, m5_sl, atr_5m
    )

    # 6. Position Sizing & Safety Ceiling Check
    lots, actual_risk, is_safe, risk_reason = calculate_lots(sl_dist)
    if not is_safe:
        print(f"Safety Gate: {risk_reason}")
        return None

    return {
        "signal":         signal,
        "price":          curr_price,
        "sl_price":       sl_price,
        "sl_dollars":     sl_dist,
        "tp1_price":      tp1_price,
        "tp1_dollars":    tp1_dist,
        "tp2_price":      tp2_price,
        "tp2_dollars":    tp2_dist,
        "lots":           lots,
        "potential_loss": actual_risk,
        "confidence":     score,
        "reasons":        reasons,
        "rsi":            rsi,
        "atr":            atr_5m,
        "session":        session_name,
        "tf_bias":        tf_bias,
        "bos_type":       tf_bos or "None",
        "choch":          tf_choch,
        "ob_high":        ob_high,
        "ob_low":         ob_low,
        "price_in_ob":    price_in_ob,
        "sweep_detail":   sweep_detail or "None",
        "fvg_zone":       fvg_zone or "None",
        "pattern":        pattern or "None"
    }

# ============================================
# MESSAGE FORMATTER & MULTI-CHANNEL DISPATCH
# ============================================
def send_signal(sig):
    direction = "🟢 LONG (BUY)" if sig["signal"] == "LONG" else "🔴 SHORT (SELL)"
    emoji     = "📈" if sig["signal"] == "LONG" else "📉"
    now_ist   = datetime.now(IST).strftime('%d %b %Y %H:%M IST')

    mode_banner = (
        "🧪 <b>PAPER TRADING MODE — FORWARD TEST ONLY</b>\n<i>Strict Risk & Validation Active</i>\n\n"
        if PAPER_MODE else "⚡ <b>LIVE SIGNAL EXECUTION</b>\n\n"
    )

    reasons_text = "\n".join([f"  ✅ {r}" for r in sig["reasons"]])

    ob_text = (
        f"📦 <b>Order Block:</b> {sig['ob_low']:.2f} - {sig['ob_high']:.2f}\n"
        if sig["ob_high"] else ""
    )
    liq_text = (
        f"💧 <b>Liquidity:</b> {sig['sweep_detail']}\n"
        if sig["sweep_detail"] != "None" else ""
    )
    fvg_text = (
        f"📊 <b>FVG Zone:</b> {sig['fvg_zone']}\n"
        if sig["fvg_zone"] != "None" else ""
    )

    # 1. Telegram Dispatch
    if TELEGRAM_TOKEN and TELEGRAM_CHAT_ID:
        msg = f"""{mode_banner}🥇 <b>XAU/USD INSTITUTIONAL SIGNAL</b> {emoji}
━━━━━━━━━━━━━━━━━━━━
📊 <b>Direction:</b> {direction}
💰 <b>Entry Price:</b> {sig["price"]:.2f} (Market)
🛑 <b>Stop Loss:</b> {sig["sl_price"]:.2f} (${sig["sl_dollars"]:.2f} buffer)
🎯 <b>Take Profit 1 (1:1.5):</b> {sig["tp1_price"]:.2f} (${sig["tp1_dollars"]:.2f})
🎯 <b>Take Profit 2 (1:2.0):</b> {sig["tp2_price"]:.2f} (${sig["tp2_dollars"]:.2f})
📦 <b>Recommended Lot:</b> {sig["lots"]}
💵 <b>Calculated Max Risk:</b> ${sig["potential_loss"]:.2f} ({((sig['potential_loss']/CAPITAL)*100):.1f}% of capital)
🎯 <b>System Confluence:</b> {sig["confidence"]}%
━━━━━━━━━━━━━━━━━━━━
📋 <b>CONFLUENCE FACTORS:</b>
{reasons_text}

🏛 <b>15M Macro Bias:</b> {sig["tf_bias"]} | {sig["bos_type"]}{' (CHoCH Reversal)' if sig["choch"] else ''}
{ob_text}{liq_text}{fvg_text}🕯 <b>Candle Trigger:</b> {sig["pattern"]}
📉 <b>Wilder RSI:</b> {sig["rsi"]:.1f} | <b>ATR (5M):</b> ${sig["atr"]:.2f}
🌐 <b>Session:</b> {sig["session"]}
━━━━━━━━━━━━━━━━━━━━
🕐 {now_ist}
⚠️ <i>Execution Note: Always verify broker spread and pending high-impact economic news before executing.</i>"""
        send_telegram(msg)

    # 2. Discord Webhook Dispatch (Rich Embed Card)
    if DISCORD_WEBHOOK_URL:
        embed_color = 0x2ECC71 if sig["signal"] == "LONG" else 0xE74C3C
        discord_embed = {
            "title": f"🥇 XAU/USD Signal: {direction}",
            "color": embed_color,
            "description": (
                f"**Mode:** {'🧪 Paper Forward-Test' if PAPER_MODE else '⚡ Live Trade'}\n"
                f"**Confidence:** {sig['confidence']}%\n\n"
                "**Confluence Factors:**\n" + "\n".join([f"• {r}" for r in sig["reasons"]])
            ),
            "fields": [
                {"name": "💰 Entry", "value": f"${sig['price']:.2f}", "inline": True},
                {"name": "🛑 Stop Loss", "value": f"${sig['sl_price']:.2f} (-${sig['sl_dollars']:.2f})", "inline": True},
                {"name": "🎯 TP 1 (1:1.5)", "value": f"${sig['tp1_price']:.2f}", "inline": True},
                {"name": "🎯 TP 2 (1:2.0)", "value": f"${sig['tp2_price']:.2f}", "inline": True},
                {"name": "📦 Recommended Lot", "value": f"{sig['lots']} lot", "inline": True},
                {"name": "💵 Max Risk", "value": f"${sig['potential_loss']:.2f} ({((sig['potential_loss']/CAPITAL)*100):.1f}%)", "inline": True},
                {"name": "📉 Wilder RSI", "value": f"{sig['rsi']:.1f}", "inline": True},
                {"name": "📊 5M ATR", "value": f"${sig['atr']:.2f}", "inline": True},
                {"name": "🌐 Session", "value": f"{sig['session']}", "inline": True}
            ],
            "footer": {"text": f"{now_ist} | Verify spreads before entering"}
        }
        send_discord(embed=discord_embed)

    # 3. ntfy.sh Mobile Push Dispatch
    if NTFY_TOPIC:
        ntfy_title = f"Gold {sig['signal']}: {sig['price']:.2f} | SL: {sig['sl_price']:.2f} | TP: {sig['tp2_price']:.2f}"
        ntfy_body = (
            f"Direction: {direction}\n"
            f"Lot: {sig['lots']} | Risk: ${sig['potential_loss']:.2f}\n"
            f"TP1: {sig['tp1_price']:.2f} | TP2: {sig['tp2_price']:.2f}\n"
            f"Session: {sig['session']}\n"
            + "\n".join([f"• {r}" for r in sig["reasons"]])
        )
        tag = "chart_with_upwards_trend" if sig["signal"] == "LONG" else "chart_with_downwards_trend"
        send_ntfy(title=ntfy_title, message=ntfy_body, priority="urgent", tags=f"{tag},moneybag")

    print(f"✅ Dispatched Signal: {sig['signal']} @ {sig['price']} | Conf: {sig['confidence']}% | Risk: ${sig['potential_loss']:.2f}")

# ============================================
# MAIN ORCHESTRATION LOOP
# ============================================
def main():
    global trades_today, last_trade_date, last_signal_direction, last_signal_time

    print("=" * 50)
    print("🚀 XAU/USD Institutional SMC Bot Initialized")
    print("=" * 50)
    print(f"Capital: ${CAPITAL:.2f} | Risk Target: {RISK_PERCENT*100:.1f}% (${RISK_AMOUNT:.2f})")
    print(f"Min Confidence: {MIN_CONFIDENCE}% | Max Signals/Day: {MAX_TRADES_PER_DAY}")
    print(f"Active Sessions Only: {TRADE_SESSIONS_ONLY} | Paper Mode: {PAPER_MODE}")
    print("=" * 50)

    broadcast_alert(
        f"🚀 <b>XAU/USD Institutional SMC Bot Started</b>\n\n"
        f"{'🧪 PAPER FORWARD-TEST MODE' if PAPER_MODE else '⚡ LIVE PRODUCTION MODE'}\n\n"
        f"• Capital: ${CAPITAL:.2f}\n"
        f"• Risk Budget: {RISK_PERCENT*100:.1f}% (${RISK_AMOUNT:.2f}/trade)\n"
        f"• Active Sessions Filter: {'Enabled (London/NY)' if TRADE_SESSIONS_ONLY else 'All Hours'}\n"
        f"• Confluence Gate: {MIN_CONFIDENCE}% Min Confluence\n"
        f"• Timeframes: 15M (Macro Structure) + 5M (Execution Entry)\n\n"
        f"Scanning on 5-minute candle closes.",
        title="XAU/USD Bot Started"
    )

    while True:
        try:
            now   = datetime.now(IST)
            today = date.today()

            # Reset daily trade limits at midnight IST
            if last_trade_date != today:
                trades_today = 0
                last_trade_date = today
                last_signal_direction = None
                print(f"\n📅 New Trading Day Initiated: {today}")
                broadcast_alert(f"📅 <b>New Trading Day: {today}</b>\nDaily signals remaining: {MAX_TRADES_PER_DAY}", title="New Trading Day")

            session_name, is_active_session = get_session()
            print(f"\n[{now.strftime('%H:%M:%S IST')}] Session: {session_name} | Daily Signals: {trades_today}/{MAX_TRADES_PER_DAY}")

            # Check daily trade quota
            if trades_today >= MAX_TRADES_PER_DAY:
                print("Daily trade limit reached. Sleeping until next cycle...")
                time.sleep(1800)
                continue

            # Check real global market open status (Forex/Gold closes ~03:30/04:00 AM IST Saturday)
            market_open, market_status = is_market_open(now)
            if not market_open:
                print(f"Market Closed: {market_status}. Sleeping 15 minutes...")
                time.sleep(900)
                continue

            # Fetch multi-timeframe candle data
            print("Fetching multi-timeframe market data (5M & 15M)...")
            candles_5m = get_candles("5min", 100)
            time.sleep(3)  # Respect API provider rate boundaries
            candles_15m = get_candles("15min", 100)

            if not candles_5m or not candles_15m:
                print("Data feed unavailable or rate limited. Retrying in 90s...")
                time.sleep(90)
                continue

            sig = generate_signal(candles_5m, candles_15m)

            if sig:
                now_ts = time.time()
                # Cooldown gate: prevent spamming duplicate signals within 45 minutes
                if last_signal_direction == sig["signal"] and (now_ts - last_signal_time < 2700):
                    print("Duplicate signal direction within 45-minute window. Suppressed.")
                else:
                    send_signal(sig)
                    trades_today         += 1
                    last_signal_time      = now_ts
                    last_signal_direction = sig["signal"]

                    if trades_today >= MAX_TRADES_PER_DAY:
                        broadcast_alert(
                            f"🔴 <b>Daily Signal Ceiling Reached</b>\n"
                            f"Dispatched {MAX_TRADES_PER_DAY}/{MAX_TRADES_PER_DAY} quality signals today.\n"
                            f"Bot standing down until tomorrow.",
                            title="Daily Limit Reached"
                        )
            else:
                print("Scan complete: No confluence setup found.")

            # Synchronize sleep to wake up directly after the next 5-minute candle close
            ts = time.time()
            sleep_time = (300 - (ts % 300)) + 3
            print(f"Sleeping {int(sleep_time)}s until next 5M candle close...")
            time.sleep(sleep_time)

        except KeyboardInterrupt:
            print("\nShutting down bot safely...")
            broadcast_alert("🔴 <b>XAU/USD Bot stopped by user.</b>", title="Bot Stopped")
            break
        except Exception as e:
            print(f"Runtime Exception in main loop: {e}")
            time.sleep(60)

if __name__ == "__main__":
    main()
