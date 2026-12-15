import os
import json
import urllib.request
from datetime import datetime, timezone

BOT_TOKEN = os.environ["BOT_TOKEN"]
CHAT_ID = os.environ["CHAT_ID"]
STATE_FILE = "last_signal_state.json"

SYMBOLS = ["BTCUSDT", "BTCIRT", "ETHUSDT", "ETHIRT"]


def fetch_json(url):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_candles(symbol, resolution="15", count_back=40):
    now_ts = int(datetime.now(timezone.utc).timestamp())
    from_ts = now_ts - (count_back * int(resolution) * 60)
    url = (
        f"https://apiv2.nobitex.ir/market/udf/history"
        f"?symbol={symbol}&resolution={resolution}&from={from_ts}&to={now_ts}"
    )
    data = fetch_json(url)
    if data.get("s") != "ok":
        return []
    candles = []
    for i in range(len(data["t"])):
        candles.append({
            "t": data["t"][i],
            "o": float(data["o"][i]),
            "h": float(data["h"][i]),
            "l": float(data["l"][i]),
            "c": float(data["c"][i]),
            "v": float(data["v"][i]),
        })
    return candles


def fetch_orderbook(symbol):
    url = f"https://apiv2.nobitex.ir/v2/orderbook/{symbol}"
    return fetch_json(url)


def calc_rsi(closes, period=14):
    if len(closes) <= period:
        return None
    gains, losses = [], []
    for i in range(1, len(closes)):
        diff = closes[i] - closes[i - 1]
        gains.append(max(diff, 0.0))
        losses.append(max(-diff, 0.0))
    avg_gain = sum(gains[-period:]) / period
    avg_loss = sum(losses[-period:]) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def analyze_symbol(symbol):
    candles_15m = fetch_candles(symbol, resolution="15", count_back=35)
    candles_1h = fetch_candles(symbol, resolution="60", count_back=30)
    if len(candles_15m) < 16 or len(candles_1h) < 10:
        return None

    closes_15m = [c["c"] for c in candles_15m]
    last_close = closes_15m[-1]
    prev_close = closes_15m[-2]

    ma_fast_1h = sum(c["c"] for c in candles_1h[-5:]) / 5
    ma_slow_1h = sum(c["c"] for c in candles_1h[-10:]) / 10
    rsi_15m = calc_rsi(closes_15m, 14)

    recent_lows = [c["l"] for c in candles_15m[-8:]]
    recent_highs = [c["h"] for c in candles_15m[-8:]]
    swing_low = min(recent_lows)
    swing_high = max(recent_highs)

    try:
        ob = fetch_orderbook(symbol)
        bids = ob.get("bids", [])[:5]
        asks = ob.get("asks", [])[:5]
        bid_vol = sum(float(b[1]) for b in bids)
        ask_vol = sum(float(a[1]) for a in asks)
    except Exception:
        bid_vol, ask_vol = 1.0, 1.0

    imbalance_buy = bid_vol > ask_vol * 1.15
    imbalance_sell = ask_vol > bid_vol * 1.15

    if ma_fast_1h >= ma_slow_1h and rsi_15m is not None and rsi_15m < 42 and last_close >= prev_close and imbalance_buy:
        entry_low = round(last_close * 0.9985, 2)
        entry_high = round(last_close * 1.0005, 2)
        sl = round(min(swing_low, last_close * 0.992), 2)
        risk = max(last_close - sl, last_close * 0.005)
        tp1 = round(last_close + risk * 1.5, 2)
        tp2 = round(last_close + risk * 2.5, 2)
        return {
            "symbol": symbol,
            "side": "BUY",
            "title": "🟢 سیگنال خرید کوتاه‌مدت",
            "price": last_close,
            "entry": f"{entry_low} تا {entry_high}",
            "sl": sl,
            "tp1": tp1,
            "tp2": tp2,
            "rsi": round(rsi_15m, 1),
        }

    if ma_fast_1h <= ma_slow_1h and rsi_15m is not None and rsi_15m > 62 and last_close <= prev_close and imbalance_sell:
        entry_low = round(last_close * 0.9995, 2)
        entry_high = round(last_close * 1.0015, 2)
        sl = round(max(swing_high, last_close * 1.008), 2)
        risk = max(sl - last_close, last_close * 0.005)
        tp1 = round(last_close - risk * 1.5, 2)
        tp2 = round(last_close - risk * 2.5, 2)
        return {
            "symbol": symbol,
            "side": "SELL",
            "title": "🔴 سیگنال فروش / احتیاط کوتاه‌مدت",
            "price": last_close,
            "entry": f"{entry_low} تا {entry_high}",
            "sl": sl,
            "tp1": tp1,
            "tp2": tp2,
            "rsi": round(rsi_15m, 1),
        }

    return None


def send_telegram(text):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    payload = json.dumps({
        "chat_id": CHAT_ID,
        "text": text,
    }).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.read().decode("utf-8")


def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def main():
    state = load_state()
    sent_any = False

    for sym in SYMBOLS:
        try:
            sig = analyze_symbol(sym)
            if not sig:
                continue
            key = f"{sig['symbol']}_{sig['side']}"
            if state.get(key) == sig["entry"]:
                continue

            msg = (
                f"{sig['title']} | {sig['symbol']} | 15m\n"
                f"قیمت لحظه‌ای نوبیتکس: {sig['price']}\n"
                f"محدوده ورود: {sig['entry']}\n"
                f"حد ضرر (SL): {sig['sl']}\n"
                f"حد سود ۱ (TP1): {sig['tp1']}\n"
                f"حد سود ۲ (TP2): {sig['tp2']}\n"
                f"RSI (15m): {sig['rsi']}\n"
                f"وضعیت: تحلیل پیشنهادی (بدون معامله خودکار)"
            )
            send_telegram(msg)
            state[key] = sig["entry"]
            sent_any = True
        except Exception as e:
            print(f"Error on {sym}: {e}")

    if sent_any:
        save_state(state)


if __name__ == "__main__":
    main()
