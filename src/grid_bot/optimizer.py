"""
Grid parameter optimizer.

Search strategy:
- Price range: use percentiles of historical prices ± padding
- Grid count: 5 to 50
- Filter: max_drawdown <= max_drawdown_threshold
- Rank: by total_return_pct descending, then sharpe descending
"""

from dataclasses import dataclass
from typing import List, Tuple
from .data_fetcher import Candle
from .backtester import GridParams, BacktestResult, run_backtest


@dataclass
class OptimizationConfig:
    total_capital: float = 10_000.0    # USDT
    max_drawdown_threshold: float = 10.0  # %
    fee_rate: float = 0.001
    grid_counts: Tuple[int, ...] = (5, 8, 10, 15, 20, 25, 30, 40, 50)
    top_n: int = 10


def _build_price_ranges(closes: List[float]) -> List[Tuple[float, float]]:
    """
    Generate candidate (price_low, price_high) pairs from multiple strategies:
    - Percentile-based: vary lower and upper percentile cutoffs
    - Symmetric around median: ±N% bands
    - Full-range: cover full historical extent
    """
    closes_sorted = sorted(closes)
    n = len(closes_sorted)

    def pct(p: float) -> float:
        idx = int(p * n)
        return closes_sorted[max(0, min(idx, n - 1))]

    ranges = set()

    # percentile combinations
    for lp in (0.03, 0.05, 0.10, 0.15, 0.20):
        for up in (0.80, 0.85, 0.90, 0.95, 0.97):
            pl, ph = pct(lp), pct(up)
            if ph > pl * 1.05:
                ranges.add((round(pl, -1), round(ph, -1)))

    # symmetric bands around median
    median = pct(0.50)
    for pct_band in (0.10, 0.15, 0.20, 0.25, 0.30, 0.40):
        pl = round(median * (1 - pct_band), -1)
        ph = round(median * (1 + pct_band), -1)
        if ph > pl:
            ranges.add((pl, ph))

    # full historical range with small padding
    full_low = round(closes_sorted[0] * 0.97, -1)
    full_high = round(closes_sorted[-1] * 1.03, -1)
    ranges.add((full_low, full_high))

    return sorted(ranges)


def optimize(
    candles: List[Candle],
    config: OptimizationConfig | None = None,
) -> List[BacktestResult]:
    """
    Run grid search over parameter space and return top-N results
    satisfying the drawdown constraint, sorted by return.
    """
    if config is None:
        config = OptimizationConfig()

    closes = [c.close for c in candles]
    price_ranges = _build_price_ranges(closes)

    candidates: List[GridParams] = []
    for (pl, ph) in price_ranges:
        for gc in config.grid_counts:
            candidates.append(GridParams(
                price_low=pl,
                price_high=ph,
                grid_count=gc,
                total_capital=config.total_capital,
                fee_rate=config.fee_rate,
            ))

    results: List[BacktestResult] = []
    for params in candidates:
        try:
            result = run_backtest(params, candles)
        except Exception:
            continue
        if result.max_drawdown_pct <= config.max_drawdown_threshold:
            results.append(result)

    results.sort(key=lambda r: (r.total_return_pct, r.sharpe_estimate), reverse=True)
    return results[: config.top_n]


def summarize_results(results: List[BacktestResult]) -> str:
    if not results:
        return "没有找到满足回撤约束的参数组合。"

    lines = [
        f"{'排名':<4} {'低价':>10} {'高价':>10} {'格数':>5} "
        f"{'总收益%':>9} {'最大回撤%':>10} {'年化%':>9} {'夏普':>7} {'交易次数':>8}",
        "-" * 80,
    ]
    for i, r in enumerate(results, 1):
        p = r.params
        lines.append(
            f"{i:<4} {p.price_low:>10,.0f} {p.price_high:>10,.0f} {p.grid_count:>5} "
            f"{r.total_return_pct:>9.2f} {r.max_drawdown_pct:>10.2f} "
            f"{r.annualized_return_pct:>9.2f} {r.sharpe_estimate:>7.2f} {r.num_trades:>8}"
        )
    return "\n".join(lines)
