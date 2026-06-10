"""
BTC Spot Grid Bot Parameter Optimizer — CLI entry point.

Usage:
    python grid_cli.py --capital 10000 --days 120 --max-drawdown 10
    python grid_cli.py --capital 5000 --days 120 --max-drawdown 10 --no-report
"""

import argparse
import os
import sys
from dotenv import load_dotenv

load_dotenv()

from src.grid_bot.data_fetcher import fetch_btc_klines
from src.grid_bot.optimizer import OptimizationConfig, optimize, summarize_results
from src.grid_bot.reporter import generate_report


def parse_args():
    p = argparse.ArgumentParser(description="BTC现货网格机器人参数优化器")
    p.add_argument("--capital", type=float, default=10_000.0, help="总资金 USDT（默认10000）")
    p.add_argument("--days", type=int, default=120, help="回测天数（默认120天≈4个月）")
    p.add_argument("--max-drawdown", type=float, default=10.0, help="最大允许回撤%（默认10）")
    p.add_argument("--fee", type=float, default=0.001, help="单边手续费率（默认0.001=0.1%%）")
    p.add_argument("--top", type=int, default=10, help="展示Top N结果（默认10）")
    p.add_argument("--no-report", action="store_true", help="跳过Claude分析报告")
    p.add_argument("--interval", type=str, default="1h", help="K线周期（默认1h）")
    p.add_argument("--csv", type=str, default=None, help="使用本地CSV文件作为数据源（列：timestamp,open,high,low,close,volume）")
    p.add_argument("--demo", action="store_true", help="使用合成BTC数据进行演示（无需网络）")
    return p.parse_args()


def main():
    args = parse_args()

    print(f"\n{'='*60}")
    print(f"  BTC现货网格机器人参数优化")
    print(f"{'='*60}")
    print(f"  资金: {args.capital:,.0f} USDT")
    print(f"  回测: 最近 {args.days} 天 ({args.interval} K线)")
    print(f"  回撤约束: ≤ {args.max_drawdown}%")
    print(f"{'='*60}\n")

    print("📡 正在从Binance拉取历史K线数据...")
    try:
        candles = fetch_btc_klines(
            days=args.days,
            interval=args.interval,
            csv_path=args.csv,
            demo=args.demo,
        )
    except Exception as e:
        print(f"❌ 数据获取失败: {e}", file=sys.stderr)
        sys.exit(1)

    if not candles:
        print("❌ 未获取到K线数据", file=sys.stderr)
        sys.exit(1)

    price_range = f"{min(c.low for c in candles):,.0f} ~ {max(c.high for c in candles):,.0f}"
    print(f"✅ 获取到 {len(candles)} 根K线，价格区间: {price_range} USDT\n")

    print("⚙️  正在进行参数网格搜索（回测中...）")
    config = OptimizationConfig(
        total_capital=args.capital,
        max_drawdown_threshold=args.max_drawdown,
        fee_rate=args.fee,
        top_n=args.top,
    )
    results = optimize(candles, config)

    print(f"\n{'='*60}")
    if not results:
        print("⚠️  没有找到满足回撤约束的参数组合。")
        print("建议：放宽回撤阈值，或换用更长的历史周期。")
        sys.exit(0)

    print(f"✅ 找到 {len(results)} 组满足条件的参数（回撤≤{args.max_drawdown}%）：\n")
    print(summarize_results(results))
    print(f"\n{'='*60}\n")

    if not args.no_report:
        api_key = os.getenv("ANTHROPIC_API_KEY")
        if not api_key:
            print("⚠️  未设置 ANTHROPIC_API_KEY，跳过Claude分析报告。")
            print("   设置后可获得参数解读与风险分析。")
        else:
            print("🤖 正在生成Claude分析报告...\n")
            try:
                report = generate_report(results, args.capital, api_key)
                print(report)
            except Exception as e:
                print(f"⚠️  报告生成失败: {e}")

    print(f"\n{'='*60}")
    best = results[0]
    bp = best.params
    print(f"  推荐参数总结:")
    print(f"  价格区间: {bp.price_low:,.0f} ~ {bp.price_high:,.0f} USDT")
    print(f"  网格数量: {bp.grid_count} 格")
    print(f"  每格金额: {bp.total_capital/bp.grid_count:,.2f} USDT")
    print(f"  预期收益: {best.total_return_pct:.2f}% | 最大回撤: {best.max_drawdown_pct:.2f}%")
    print(f"{'='*60}\n")


if __name__ == "__main__":
    main()
