<div align="center">

# 🥇 XAU/USD (Gold) Precision Institutional SMC Bot

[![Python](https://img.shields.io/badge/Python-3.9+-blue?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![Telegram API](https://img.shields.io/badge/Telegram-API-0088CC?style=for-the-badge&logo=telegram&logoColor=white)](https://core.telegram.org/bots)
[![TwelveData](https://img.shields.io/badge/TwelveData-Market_Data-FF4B4B?style=for-the-badge)](https://twelvedata.com/)
[![Railway](https://img.shields.io/badge/Railway-Deploy-0B0D0E?style=for-the-badge&logo=railway&logoColor=white)](https://railway.app/)

*An institutional-grade algorithmic trading signal engine engineered specifically for Gold (XAU/USD). Utilizes Smart Money Concepts (SMC) including Chronological Market Structure (BOS / CHoCH), Order Block Displacement & Mitigation, Verified Liquidity Sweeps, Fair Value Gap (FVG) Retests, Wilder's Smoothed RSI, and Dynamic ATR-based Risk Management.*

</div>

---

## 📑 Table of Contents
- [Strategy Architecture](#-strategy-architecture)
- [Institutional SMC Enhancements](#-institutional-smc-enhancements)
- [Key Risk Management Rules](#-key-risk-management-rules)
- [Session Awareness & Timing](#-session-awareness--timing)
- [Requirements & Setup](#-requirements--setup)
- [Environment Variables](#-environment-variables)
- [Deployment](#-deployment)
- [Disclaimer](#-disclaimer)

---

## 🧠 Strategy Architecture

The bot monitors the **XAU/USD (Gold)** market 24/5 with a strict multi-timeframe approach:
1. **15-Minute Macro Structure (Non-negotiable Gate):** Maps higher-timeframe swing highs and lows into an alternating chronological ZigZag. Identifies macro trend (Higher Highs/Higher Lows or Lower Highs/Lower Lows), Breaks of Structure (BOS), and Changes of Character (CHoCH reversals). No trade is ever taken against the 15M macro trend.
2. **5-Minute Entry & Execution:** Isolates high-probability execution setups within verified liquidity zones, order blocks, and FVGs.

---

## ⚙️ Institutional SMC Enhancements

1. **Chronological Market Structure (ZigZag):** Prevents lookahead bias and ensures swing highs and swing lows alternate sequentially. Accurately flags continuation BOS and reversal CHoCH.
2. **Verified Liquidity Sweeps:** Flags a sweep only when a candle wicks beyond key swing extremes / equal levels AND aggressively closes back inside the range, confirming institutional stop hunts.
3. **FVG Retest & Mitigation:** Requires price to retrace *into* the Fair Value Gap zone before considering an entry (rather than buying overextended momentum).
4. **Order Blocks with Displacement:** Validates order blocks only when followed by genuine displacement momentum and ensures they remain unmitigated.
5. **Wilder's Smoothed RSI:** Replaces erratic simple-sum formulas with standard Wilder's smoothing over historical price changes to prevent false overbought/oversold whipsaws.
6. **ATR Volatility Sizing:** Uses 14-period Wilder's Average True Range to place stop losses safely outside market noise.

---

## 🛡️ Key Risk Management Rules

- **Capital Protection Ceiling:** Position sizing strictly adheres to `RISK_PERCENT` (default 2% of capital). If an account is too small to take the minimum 0.01 lot without violating the strict risk ceiling, the setup is **automatically rejected**.
- **Dynamic Structural Stop Loss:** Stop losses are placed beyond confirmed Order Blocks or Swing Highs/Lows with an ATR buffer, bound by volatility floors and safety ceilings.
- **Multi-Target Scaling:**
  - **TP1 (1:1.5 R:R):** Recommended partial take-profit / move stop to breakeven.
  - **TP2 (1:2.0 R:R):** Full institutional target.
- **Paper Trading Mode:** Defaults to paper mode (`PAPER_MODE=True`) for safe forward-testing.

---

## 🌐 Session Awareness & Timing

Gold exhibits its cleanest institutional volume and highest liquidity during:
- **London Session:** 13:00 - 18:00 IST (07:30 - 12:30 UTC)
- **London / New York Overlap (Prime):** 18:00 - 21:30 IST (12:30 - 16:00 UTC)
- **New York Session:** 21:30 - 23:30 IST (16:00 - 18:00 UTC)

`TRADE_SESSIONS_ONLY=True` automatically filters out dead, low-liquidity Asian and off-hours periods to prevent whipsaws and wide spread hits.

---

## 🛠️ Requirements & Setup

### Prerequisites
- Python 3.9+
- Telegram Bot Token & Chat ID
- TwelveData API Key

### Installation

1. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

2. **Configure environment in `.env`:**
   ```ini
   TELEGRAM_TOKEN=your_bot_token
   TELEGRAM_CHAT_ID=your_chat_id
   TWELVEDATA_API_KEY=your_twelvedata_api_key
   CAPITAL=200
   RISK_PERCENT=0.02
   TRADE_SESSIONS_ONLY=True
   PAPER_MODE=True
   ```

3. **Run the bot:**
   ```bash
   python bot.py
   ```

---

## 🔑 Environment Variables

| Variable | Default | Description |
|---|---|---|
| `TELEGRAM_TOKEN` | *None* | Bot token from @BotFather |
| `TELEGRAM_CHAT_ID` | *None* | Target chat ID or Channel ID |
| `TWELVEDATA_API_KEY` | *None* | Twelve Data API key |
| `CAPITAL` | `200` | Account balance in USD |
| `RISK_PERCENT` | `0.02` | Risk per trade (0.02 = 2%) |
| `MAX_TRADES_PER_DAY` | `3` | Maximum signals allowed per day |
| `TRADE_SESSIONS_ONLY` | `True` | Filter out low-liquidity sessions |
| `PAPER_MODE` | `True` | Test mode without live execution |

---

## ⚠️ Disclaimer

Trading Gold (XAU/USD) carries a high level of risk and may not be suitable for all investors. High volatility can work against you as well as for you. Past performance of any algorithm does not guarantee future results. Always forward-test thoroughly in paper mode before risking real capital.
