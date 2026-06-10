"""
Spot grid bot backtester — arithmetic grid, correct buy-low / sell-high logic.

Grid mechanics:
  - N grid intervals → N+1 price levels: L0 < L1 < ... < LN
  - Buy order at Li: triggered when price crosses Li downward
    → holds 1 unit of BTC (= order_usdt / Li)
  - Sell order for that unit: triggered when price crosses Li+1 upward
    → each buy unit is paired with the next higher level for its sell
  - Profit per round trip at Li: order_usdt * (Li+1 - Li) / Li - 2*fee*order_usdt

Capital split at start:
  - Roughly half capital deployed as BTC across levels below start price
    (simulating a grid bot that starts with BTC pre-positioned)
  - The other half stays as USDT for buy orders above start price
"""

from dataclasses import dataclass, field
from typing import List
from .data_fetcher import Candle


@dataclass
class GridParams:
    price_low: float      # lower boundary of the grid
    price_high: float     # upper boundary of the grid
    grid_count: int       # number of grid intervals (levels = grid_count + 1)
    total_capital: float  # total USDT capital
    fee_rate: float = 0.001  # 0.1% taker fee per side


@dataclass
class BacktestResult:
    params: GridParams
    total_return_pct: float
    max_drawdown_pct: float
    num_trades: int
    final_value: float
    initial_value: float
    annualized_return_pct: float
    sharpe_estimate: float


def run_backtest(params: GridParams, candles: List[Candle]) -> BacktestResult:
    if len(candles) < 2:
        raise ValueError("Not enough candles for backtest")

    gc = params.grid_count
    pl = params.price_low
    ph = params.price_high
    capital = params.total_capital
    fee = params.fee_rate

    step = (ph - pl) / gc
    levels = [pl + i * step for i in range(gc + 1)]  # L0 ... LN

    # order_usdt: USDT allocated to each grid slot
    order_usdt = capital / gc

    # State: for each interval i (between Li and Li+1), track pending BTC
    # (bought at Li, waiting to be sold at Li+1).
    # pending_btc[i] = amount of BTC bought at Li waiting for Li+1 sell.
    pending_btc: List[float] = [0.0] * gc

    start_price = candles[0].open
    usdt = capital
    btc = 0.0

    # ── Initial deployment ──────────────────────────────────────────────
    # Split capital: buy BTC at market price for grid levels above start_price
    # (to have sell inventory ready), leave USDT for buy orders below.
    # This mirrors how a real grid bot is funded at launch.
    levels_above = [i for i in range(gc) if levels[i + 1] > start_price]
    levels_below = [i for i in range(gc) if levels[i] < start_price]

    n_sell_slots = len(levels_above)
    n_buy_slots = len(levels_below)
    total_slots = n_sell_slots + n_buy_slots
    if total_slots == 0:
        total_slots = gc

    # Capital for sell-side: buy BTC at current market price
    sell_capital = capital * n_sell_slots / total_slots
    buy_capital = capital - sell_capital

    if n_sell_slots > 0 and sell_capital > 0:
        cost = sell_capital * (1 + fee)
        if usdt >= cost:
            usdt -= cost
            btc_bought = sell_capital / start_price
            btc += btc_bought
            # distribute evenly across sell slots as pending sells
            btc_per_slot = btc_bought / n_sell_slots
            for i in levels_above:
                pending_btc[i] = btc_per_slot

    usdt = buy_capital  # remaining for buy orders
    # ───────────────────────────────────────────────────────────────────

    num_trades = 0
    last_price = start_price
    peak_value = _val(usdt, btc, start_price)
    max_drawdown = 0.0
    daily_values: List[float] = []
    prev_day = candles[0].open_time // 86_400_000

    for candle in candles:
        o, c = candle.open, candle.close
        # Determine intra-candle waypoints: simulate open → extreme → close
        if c >= o:
            waypoints = (candle.low, candle.high)
        else:
            waypoints = (candle.high, candle.low)

        for price in waypoints:
            if price <= 0:
                continue

            if price < last_price:
                # Price dropped: trigger buy orders at levels we cross downward
                for i in range(gc - 1, -1, -1):
                    li = levels[i]
                    if last_price > li >= price and pending_btc[i] == 0:
                        cost = order_usdt * (1 + fee)
                        if usdt >= cost:
                            usdt -= cost
                            bought = order_usdt / li
                            btc += bought
                            pending_btc[i] = bought
                            num_trades += 1

            elif price > last_price:
                # Price rose: trigger sell orders at levels we cross upward
                # A sell at Li+1 closes the buy that was placed at Li
                for i in range(gc):
                    li1 = levels[i + 1]
                    if last_price < li1 <= price and pending_btc[i] > 0:
                        sell_btc = pending_btc[i]
                        if btc >= sell_btc:
                            btc -= sell_btc
                            # Sell at the grid level price (limit order at li1)
                            usdt += sell_btc * li1 * (1 - fee)
                            pending_btc[i] = 0.0
                            num_trades += 1

            last_price = price

        close_val = _val(usdt, btc, candle.close)
        if close_val > peak_value:
            peak_value = close_val
        dd = (peak_value - close_val) / peak_value * 100
        if dd > max_drawdown:
            max_drawdown = dd

        day = candle.open_time // 86_400_000
        if day != prev_day:
            daily_values.append(close_val)
            prev_day = day

    final_value = _val(usdt, btc, last_price)
    total_return_pct = (final_value - capital) / capital * 100

    days = (candles[-1].open_time - candles[0].open_time) / 86_400_000
    days = max(days, 1)
    annualized = ((1 + total_return_pct / 100) ** (365 / days) - 1) * 100

    return BacktestResult(
        params=params,
        total_return_pct=round(total_return_pct, 4),
        max_drawdown_pct=round(max_drawdown, 4),
        num_trades=num_trades,
        final_value=round(final_value, 2),
        initial_value=capital,
        annualized_return_pct=round(annualized, 4),
        sharpe_estimate=round(_sharpe(daily_values), 4),
    )


def _val(usdt: float, btc: float, price: float) -> float:
    return usdt + btc * price


def _sharpe(daily_values: List[float]) -> float:
    if len(daily_values) < 2:
        return 0.0
    returns = [
        (daily_values[i] - daily_values[i - 1]) / daily_values[i - 1]
        for i in range(1, len(daily_values))
    ]
    n = len(returns)
    mean = sum(returns) / n
    var = sum((r - mean) ** 2 for r in returns) / n
    std = var ** 0.5
    return (mean / std) * (365 ** 0.5) if std > 0 else 0.0
