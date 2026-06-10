"""
Fetch BTC/USDT historical OHLCV data.

Priority:
  1. CSV file (--csv path)
  2. Binance public API
  3. CoinGecko public API
  4. Demo mode: synthetic BTC-like data (--demo)
"""

import csv
import math
import random
import time
import requests
from dataclasses import dataclass
from typing import List, Optional


@dataclass
class Candle:
    open_time: int  # ms timestamp
    open: float
    high: float
    low: float
    close: float
    volume: float


def fetch_btc_klines(
    days: int = 120,
    interval: str = "1h",
    csv_path: Optional[str] = None,
    demo: bool = False,
) -> List[Candle]:
    if csv_path:
        return _load_csv(csv_path)

    if demo:
        return _generate_demo(days)

    # try live sources
    for source_fn in (_fetch_binance, _fetch_coingecko, _fetch_kraken):
        try:
            candles = source_fn(days, interval) if source_fn != _fetch_coingecko else _fetch_coingecko(days)
            if candles:
                return candles
        except Exception as e:
            name = source_fn.__name__.replace("_fetch_", "")
            print(f"  ⚠️  {name} 不可用 ({e.__class__.__name__})，尝试下一个...")

    raise RuntimeError(
        "所有数据源均不可用。\n"
        "  · 使用 --csv <file> 提供本地OHLCV数据（列：timestamp,open,high,low,close,volume）\n"
        "  · 使用 --demo 运行演示模式（合成数据）"
    )


# ──────────────────────────── CSV ────────────────────────────────

def _load_csv(path: str) -> List[Candle]:
    """
    Expected columns (with header): timestamp,open,high,low,close,volume
    timestamp: unix ms or ISO-8601 string
    """
    candles = []
    with open(path, newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            ts = row.get("timestamp") or row.get("open_time") or row.get("time")
            if ts is None:
                raise ValueError("CSV必须包含 timestamp/open_time/time 列")
            ts_ms = int(float(ts)) if float(ts) > 1e10 else int(float(ts) * 1000)
            candles.append(Candle(
                open_time=ts_ms,
                open=float(row["open"]),
                high=float(row["high"]),
                low=float(row["low"]),
                close=float(row["close"]),
                volume=float(row.get("volume", 0)),
            ))
    return _dedup_sort(candles)


# ──────────────────────────── Demo ───────────────────────────────

def _generate_demo(days: int) -> List[Candle]:
    """
    Sine-wave oscillation + small random noise simulating a range-bound BTC market.
    This is NOT a realistic market simulation; it is only for demonstrating that
    the optimizer and backtester work correctly. Use real data for actual analysis.

    Price oscillates between ~78k and ~92k with multiple cycles over the period.
    """
    random.seed(7)
    mean_price = 85_000.0
    amplitude = 7_000.0    # ±7k swing around mean
    noise_pct = 0.003      # 0.3% hourly random noise
    cycle_hours = 21 * 24  # one full cycle ≈ 3 weeks

    hours = days * 24
    start_ms = int(time.time() * 1000) - hours * 3_600_000
    candles = []
    prev_close = mean_price

    for i in range(hours):
        trend = mean_price + amplitude * math.sin(2 * math.pi * i / cycle_hours)
        noise = random.gauss(0, mean_price * noise_pct)
        close = max(trend + noise, 1_000.0)
        wiggle = close * 0.0012
        high = max(prev_close, close) + abs(random.gauss(0, wiggle))
        low = min(prev_close, close) - abs(random.gauss(0, wiggle))
        candles.append(Candle(
            open_time=start_ms + i * 3_600_000,
            open=prev_close,
            high=high,
            low=max(low, 1.0),
            close=close,
            volume=random.uniform(100, 2000),
        ))
        prev_close = close

    return candles


# ──────────────────────────── Binance ────────────────────────────

def _fetch_binance(days: int, interval: str) -> List[Candle]:
    url = "https://api.binance.com/api/v3/klines"
    interval_ms = _interval_to_ms(interval)
    end_ms = int(time.time() * 1000)
    start_ms = end_ms - days * 24 * 3600 * 1000
    candles: List[Candle] = []
    current_start = start_ms

    while current_start < end_ms:
        params = {
            "symbol": "BTCUSDT",
            "interval": interval,
            "startTime": current_start,
            "endTime": end_ms,
            "limit": 1000,
        }
        resp = requests.get(url, params=params, timeout=10)
        resp.raise_for_status()
        raw = resp.json()
        if not raw:
            break
        for r in raw:
            candles.append(Candle(
                open_time=int(r[0]), open=float(r[1]), high=float(r[2]),
                low=float(r[3]), close=float(r[4]), volume=float(r[5]),
            ))
        last_time = int(raw[-1][0])
        if last_time >= end_ms - interval_ms:
            break
        current_start = last_time + interval_ms

    return _dedup_sort(candles)


# ──────────────────────────── CoinGecko ──────────────────────────

def _fetch_coingecko(days: int) -> List[Candle]:
    url = "https://api.coingecko.com/api/v3/coins/bitcoin/ohlc"
    cg_days = _nearest_cg_days(days)
    resp = requests.get(url, params={"vs_currency": "usd", "days": cg_days}, timeout=15)
    resp.raise_for_status()
    raw = resp.json()
    candles = []
    for r in raw:
        ts, o, h, l, c = int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4])
        candles.append(Candle(open_time=ts, open=o, high=h, low=l, close=c, volume=0.0))
    return _dedup_sort(candles)


# ──────────────────────────── Kraken ─────────────────────────────

def _fetch_kraken(days: int, interval: str) -> List[Candle]:
    url = "https://api.kraken.com/0/public/OHLC"
    kraken_interval = _interval_to_minutes(interval)
    since = int(time.time()) - days * 86400
    resp = requests.get(
        url,
        params={"pair": "XBTUSD", "interval": kraken_interval, "since": since},
        timeout=10,
    )
    resp.raise_for_status()
    data = resp.json()
    if data.get("error"):
        raise ValueError(data["error"])
    raw = next(iter(data["result"].values()))
    candles = []
    for r in raw:
        ts_ms = int(r[0]) * 1000
        candles.append(Candle(
            open_time=ts_ms, open=float(r[1]), high=float(r[2]),
            low=float(r[3]), close=float(r[4]), volume=float(r[6]),
        ))
    return _dedup_sort(candles)


# ──────────────────────────── helpers ────────────────────────────

def _dedup_sort(candles: List[Candle]) -> List[Candle]:
    seen: set = set()
    unique = []
    for c in candles:
        if c.open_time not in seen:
            seen.add(c.open_time)
            unique.append(c)
    unique.sort(key=lambda c: c.open_time)
    return unique


def _interval_to_ms(interval: str) -> int:
    units = {"m": 60_000, "h": 3_600_000, "d": 86_400_000}
    return int(interval[:-1]) * units[interval[-1]]


def _interval_to_minutes(interval: str) -> int:
    units = {"m": 1, "h": 60, "d": 1440}
    return int(interval[:-1]) * units[interval[-1]]


def _nearest_cg_days(days: int) -> int:
    options = [1, 7, 14, 30, 90, 180, 365]
    return min((x for x in options if x >= days), default=365)
