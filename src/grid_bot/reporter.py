"""Use Claude to generate a human-readable analysis of the best grid parameters."""

import anthropic
from typing import List
from .backtester import BacktestResult
from .optimizer import summarize_results

SYSTEM_PROMPT = """\
你是一位专业的加密货币量化交易顾问，擅长现货网格机器人策略分析。
请用中文回复，语言简洁专业，给出可操作的建议。
"""

REPORT_TEMPLATE = """\
我正在为BTC/USDT现货网格机器人选择最优参数。
回测周期约为4个月（~120天），约束条件：最大回撤不超过10%，本金{capital}USDT。

以下是满足条件的Top参数组合（按收益排名）：

{table}

最优参数详情：
- 价格区间：{price_low:,} ~ {price_high:,} USDT
- 网格数量：{grid_count} 格
- 每格金额：{per_grid:.2f} USDT
- 回测总收益：{total_return:.2f}%
- 最大回撤：{max_drawdown:.2f}%
- 年化收益：{annualized:.2f}%
- 夏普比率：{sharpe:.2f}
- 回测期间交易次数：{num_trades}

请帮我：
1. 解读这组最优参数的合理性（价格区间覆盖逻辑、格数选择）
2. 分析潜在风险（价格突破区间的场景、资金利用率问题）
3. 给出实操建议（止损设置、参数动态调整时机）
4. 与排名第2、3的参数对比，说明为什么最优参数更值得选择（或者反过来推荐其他的）
"""


def generate_report(results: List[BacktestResult], capital: float, api_key: str) -> str:
    if not results:
        return "没有满足条件的参数，无法生成报告。"

    best = results[0]
    p = best.params
    table = summarize_results(results)

    prompt = REPORT_TEMPLATE.format(
        capital=capital,
        table=table,
        price_low=p.price_low,
        price_high=p.price_high,
        grid_count=p.grid_count,
        per_grid=p.total_capital / p.grid_count,
        total_return=best.total_return_pct,
        max_drawdown=best.max_drawdown_pct,
        annualized=best.annualized_return_pct,
        sharpe=best.sharpe_estimate,
        num_trades=best.num_trades,
    )

    client = anthropic.Anthropic(api_key=api_key)
    response = client.messages.create(
        model="claude-opus-4-6",
        max_tokens=2048,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": prompt}],
    )
    return response.content[0].text
