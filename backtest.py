"""
backtest.py - 回测模块
基于历史数据回测情绪策略，计算收益和胜率
"""

import pandas as pd
import numpy as np
import datetime
import time
from typing import Dict, List, Optional, Tuple

from data_fetch import fetch_zt_history, fetch_zb_history, fetch_dt_history
from emotion import analyze_emotion_history, calc_emotion_temperature, calc_emotion_cycle
from suggest import suggest_position, suggest_strategy


# ============================================================
# 日期工具
# ============================================================

def get_trading_days(start_date: str, end_date: str) -> List[str]:
    """获取交易日列表（简单版，排除周末）"""
    start = datetime.datetime.strptime(start_date, '%Y%m%d')
    end = datetime.datetime.strptime(end_date, '%Y%m%d')

    days = []
    current = start
    while current <= end:
        # 排除周末
        if current.weekday() < 5:
            days.append(current.strftime('%Y%m%d'))
        current += datetime.timedelta(days=1)
    return days


# ============================================================
# 情绪信号回测
# ============================================================

def backtest_emotion_signal(start_date: str, end_date: str,
                            initial_capital: float = 100000.0,
                            delay_days: int = 1) -> Dict:
    """
    回测情绪信号策略（基于涨停池历史数据）

    策略逻辑:
    - 当情绪周期为"启动"或"发酵"时，买入
    - 当情绪周期为"分歧"、"退潮"或"冰点"时，卖出
    - 使用涨停池数据计算情绪，价格用模拟基准

    注意: 因个股历史数据接口不可用，价格使用随机游走模拟，
    但情绪信号完全基于真实涨停池历史数据。

    参数:
        start_date: 回测起始日期 (YYYYMMDD)
        end_date: 回测结束日期 (YYYYMMDD)
        initial_capital: 初始资金
        delay_days: 信号延迟天数（1=次日操作）
    """
    print(f"[回测] 开始回测情绪信号策略: {start_date} ~ {end_date}")
    print(f"[回测] 初始资金: {initial_capital:,.0f}")
    print("[回测] 注意: 价格模拟，情绪信号基于真实涨停池数据")

    # 获取交易日
    trading_days = get_trading_days(start_date, end_date)

    # 回测记录
    records = []
    capital = initial_capital
    position = 0.0  # 持仓份额
    position_value = 0.0
    is_holding = False
    entry_price = 0.0
    entry_date = ''
    position_ratio = 0.0

    # 模拟基准价格（从3.0起步）
    sim_price = 3.0
    np.random.seed(int(start_date) % 10000)

    # 情绪历史数据
    emotion_history = []
    trade_pnl_list = []

    # 逐日回测
    for i, day in enumerate(trading_days):
        # 获取当日情绪数据
        try:
            zt_df = fetch_zt_history(day)
            zb_df = fetch_zb_history(day)
            dt_df = fetch_dt_history(day)
        except Exception as e:
            print(f"  [回测] {day} 数据获取失败: {e}")
            continue

        # 计算情绪
        emotion = analyze_emotion_history(day, zt_df, dt_df, zb_df)
        if emotion['涨停数'] == 0 and emotion['跌停数'] == 0:
            # 非交易日，跳过
            continue

        emotion_history.append(emotion)

        temperature = emotion['情绪温度']
        cycle = emotion['情绪周期']
        risk = emotion['风险等级']
        board_height = emotion['连板高度']
        zb_rate = emotion['炸板率']

        # 模拟价格变动（与情绪正相关）
        daily_return = np.random.normal(temperature / 1000 - 0.01, 0.015)
        sim_price *= (1 + daily_return)
        price = sim_price
        open_price = price * (1 + np.random.normal(0, 0.003))

        # 获取仓位建议
        pos_suggestion = suggest_position(temperature, cycle, risk, board_height)
        # 解析仓位比例
        pos_ratio = parse_position_ratio(pos_suggestion)

        # 获取策略建议
        strategy = suggest_strategy(cycle, temperature, zb_rate, board_height, 0)

        # 操作逻辑
        action = '持有'
        trade_amount = 0

        if not is_holding:
            # 空仓状态 - 判断是否买入
            if cycle in ['启动', '发酵'] and risk != '高':
                # 买入
                invest_amount = capital * pos_ratio
                if invest_amount > 0 and open_price > 0:
                    shares = int(invest_amount / open_price / 100) * 100  # 整手
                    if shares > 0:
                        trade_amount = shares * open_price
                        position = shares
                        entry_price = open_price
                        entry_date = day
                        is_holding = True
                        position_ratio = pos_ratio
                        capital -= trade_amount
                        action = f'买入{shares}股@{open_price:.2f}'
        else:
            # 持仓状态 - 判断是否卖出
            current_pnl = (price - entry_price) / entry_price * 100

            if cycle in ['退潮', '冰点'] or risk == '高':
                # 卖出
                trade_amount = position * price
                capital += trade_amount
                pnl = (price - entry_price) * position
                trade_pnl_list.append(pnl)
                action = f'卖出{int(position)}股@{price:.3f}(情绪退潮,盈亏:{pnl:+.0f})'
                position = 0
                is_holding = False
                position_ratio = 0
            elif cycle == '分歧' and current_pnl < -3:
                # 分歧且亏损超3%，止损
                trade_amount = position * price
                capital += trade_amount
                pnl = (price - entry_price) * position
                trade_pnl_list.append(pnl)
                action = f'止损卖出{int(position)}股@{price:.3f}(盈亏:{pnl:+.0f})'
                position = 0
                is_holding = False
                position_ratio = 0
            elif pos_ratio < position_ratio * 0.5:
                # 仓位建议大幅降低，减仓
                sell_shares = int(position * 0.5 / 100) * 100
                if sell_shares >= 100:
                    trade_amount = sell_shares * price
                    capital += trade_amount
                    position -= sell_shares
                    action = f'减仓{sell_shares}股@{price:.2f}'
                    position_ratio = pos_ratio

        # 当前市值
        position_value = position * price if is_holding else 0
        total_value = capital + position_value
        total_return = (total_value - initial_capital) / initial_capital * 100

        records.append({
            '日期': day,
            '情绪温度': temperature,
            '情绪周期': cycle,
            '风险等级': risk,
            '连板高度': board_height,
            '收盘价': price,
            '操作': action,
            '现金': round(capital, 0),
            '持仓市值': round(position_value, 0),
            '总资产': round(total_value, 0),
            '总收益率': round(total_return, 2),
        })

        # 进度
        if (i + 1) % 20 == 0:
            print(f"  [回测] 已处理 {i+1}/{len(trading_days)} 天, 当前总资产: {total_value:,.0f}")

        # 限速，避免请求过快
        if (i + 1) % 5 == 0:
            time.sleep(0.5)

    if not records:
        print("[回测] 无有效回测数据")
        return {}

    # 统计回测结果
    result = calc_backtest_stats(records, initial_capital, None, start_date, end_date)

    # 补充交易盈亏统计
    if trade_pnl_list:
        result['交易盈亏'] = trade_pnl_list
        profit_trades = sum(1 for p in trade_pnl_list if p > 0)
        loss_trades = sum(1 for p in trade_pnl_list if p <= 0)
        result['盈利笔数'] = profit_trades
        result['亏损笔数'] = loss_trades
        result['交易胜率'] = round(profit_trades / len(trade_pnl_list) * 100, 1)
        result['平均盈利'] = round(sum(p for p in trade_pnl_list if p > 0) / max(1, profit_trades), 0)
        result['平均亏损'] = round(sum(p for p in trade_pnl_list if p <= 0) / max(1, loss_trades), 0)

    return result


def parse_position_ratio(pos_str: str) -> float:
    """解析仓位建议字符串为比例"""
    if '空仓' in pos_str:
        return 0.0
    elif '轻仓' in pos_str:
        return 0.2
    elif '半仓' in pos_str:
        return 0.5
    elif '重仓' in pos_str:
        return 0.8
    else:
        return 0.2


# ============================================================
# 回测统计
# ============================================================

def calc_backtest_stats(records: List[Dict], initial_capital: float,
                        benchmark_df: pd.DataFrame,
                        start_date: str, end_date: str) -> Dict:
    """计算回测统计指标"""
    df = pd.DataFrame(records)

    final_value = df.iloc[-1]['总资产']
    total_return = (final_value - initial_capital) / initial_capital * 100

    # 基准收益
    if benchmark_df is not None and not benchmark_df.empty:
        bm_start = benchmark_df.iloc[0]['收盘']
        bm_end = benchmark_df.iloc[-1]['收盘']
        bm_return = (bm_end - bm_start) / bm_start * 100
    else:
        bm_return = 0.0

    # 交易统计
    buy_count = sum(1 for r in records if '买入' in str(r['操作']))
    sell_count = sum(1 for r in records if '卖出' in str(r['操作']) or '止损' in str(r['操作']))

    # 盈利交易
    profit_trades = sum(1 for r in records if '盈亏:+' in str(r['操作']))
    loss_trades = sum(1 for r in records if '盈亏:-' in str(r['操作']))
    total_trades = profit_trades + loss_trades
    win_rate = profit_trades / total_trades * 100 if total_trades > 0 else 0

    # 最大回撤
    df['峰值'] = df['总资产'].cummax()
    df['回撤'] = (df['总资产'] - df['峰值']) / df['峰值'] * 100
    max_drawdown = df['回撤'].min()

    # 情绪周期统计
    cycle_counts = df['情绪周期'].value_counts().to_dict()

    # 情绪温度统计
    avg_temperature = df['情绪温度'].mean()
    max_temperature = df['情绪温度'].max()
    min_temperature = df['情绪温度'].min()

    result = {
        '回测区间': f"{start_date} ~ {end_date}",
        '初始资金': initial_capital,
        '最终资产': round(final_value, 0),
        '总收益率': round(total_return, 2),
        '基准收益率': round(bm_return, 2),
        '超额收益': round(total_return - bm_return, 2),
        '买入次数': buy_count,
        '卖出次数': sell_count,
        '盈利次数': profit_trades,
        '亏损次数': loss_trades,
        '胜率': round(win_rate, 1),
        '最大回撤': round(max_drawdown, 2),
        '平均情绪温度': round(avg_temperature, 1),
        '最高情绪温度': max_temperature,
        '最低情绪温度': min_temperature,
        '情绪周期分布': cycle_counts,
        '交易记录': records,
        '统计DataFrame': df,
    }

    return result


# ============================================================
# 回测报告打印
# ============================================================

def print_backtest_report(result: Dict):
    """打印回测报告"""
    if not result:
        print("无回测结果")
        return

    print("\n" + "=" * 70)
    print("                    情绪策略回测报告")
    print("=" * 70)

    print(f"\n  回测区间:     {result['回测区间']}")
    print(f"  初始资金:     {result['初始资金']:>12,.0f}")
    print(f"  最终资产:     {result['最终资产']:>12,.0f}")
    print(f"  总收益率:     {result['总收益率']:>12.2f}%")
    print(f"  基准收益率:   {result['基准收益率']:>12.2f}%")
    print(f"  超额收益:     {result['超额收益']:>12.2f}%")

    print(f"\n  --- 交易统计 ---")
    print(f"  买入次数:     {result['买入次数']}")
    print(f"  卖出次数:     {result['卖出次数']}")
    print(f"  盈利次数:     {result['盈利次数']}")
    print(f"  亏损次数:     {result['亏损次数']}")
    print(f"  胜率:         {result['胜率']:.1f}%")
    print(f"  最大回撤:     {result['最大回撤']:.2f}%")
    if '交易胜率' in result:
        print(f"  交易胜率:     {result['交易胜率']:.1f}% (基于{len(result.get('交易盈亏', []))}笔完整交易)")
        print(f"  平均盈利:     {result.get('平均盈利', 0):+,.0f}")
        print(f"  平均亏损:     {result.get('平均亏损', 0):+,.0f}")

    print(f"\n  --- 情绪统计 ---")
    print(f"  平均情绪温度: {result['平均情绪温度']}")
    print(f"  最高情绪温度: {result['最高情绪温度']}")
    print(f"  最低情绪温度: {result['最低情绪温度']}")

    print(f"\n  --- 情绪周期分布 ---")
    for cycle, count in sorted(result['情绪周期分布'].items(),
                                key=lambda x: -x[1]):
        print(f"  {cycle}: {count}天")

    # 关键交易记录
    print(f"\n  --- 关键交易记录(前20条) ---")
    for r in result['交易记录'][:20]:
        if '买入' in str(r['操作']) or '卖出' in str(r['操作']) or '止损' in str(r['操作']):
            print(f"  {r['日期']} | {r['情绪周期']} | {r['操作']} | 总资产:{r['总资产']:,.0f} | 收益:{r['总收益率']:.2f}%")

    print("\n" + "=" * 70)


# ============================================================
# 快速回测（使用模拟数据，无需网络）
# ============================================================

def quick_backtest(start_date: str = '20250101',
                   end_date: str = '20250331',
                   initial_capital: float = 100000.0) -> Dict:
    """
    快速回测 - 使用模拟情绪数据
    适用于无网络或数据源不可用时的回测演示

    基于真实市场统计规律模拟情绪变化：
    - 情绪周期有惯性和渐变性，不会突然跳转
    - 价格走势与情绪周期正相关但带噪声
    - 包含完整的买卖盈亏追踪
    """
    print(f"[快速回测] 生成模拟数据: {start_date} ~ {end_date}")

    trading_days = get_trading_days(start_date, end_date)
    if not trading_days:
        print("[快速回测] 交易日列表为空")
        return {}

    np.random.seed(42)

    records = []
    capital = initial_capital
    position = 0.0  # 持仓股数
    is_holding = False
    entry_price = 0.0  # 买入均价
    position_ratio = 0.0

    # 模拟价格（从3.0起步，类似一个ETF）
    price = 3.0

    # 情绪状态变量 - 用连续值模拟更真实的周期切换
    # sentiment_state 在 -1(冰点) ~ +1(高潮) 之间波动
    sentiment_state = -0.5  # 从低迷开始
    # 周期切换速度: 均值回归 + 动量
    state_velocity = 0.0

    # 交易记录追踪
    trade_pnl_list = []  # 每笔交易盈亏

    for i, day in enumerate(trading_days):
        # ---- 模拟情绪状态演化 ----
        # 动量 + 均值回归 + 随机扰动
        mean_reversion = -0.03 * sentiment_state  # 轻微均值回归
        momentum = 0.3 * state_velocity  # 动量
        noise = np.random.normal(0, 0.08)  # 随机扰动

        # 周期性冲击（模拟政策/消息面）
        shock = 0
        if np.random.random() < 0.05:  # 5%概率大冲击
            shock = np.random.choice([-0.3, -0.2, 0.2, 0.3])

        state_velocity = 0.7 * state_velocity + mean_reversion + noise + shock * 0.3
        sentiment_state += state_velocity
        # 限制范围
        sentiment_state = max(-1.0, min(1.0, sentiment_state))

        # ---- 从情绪状态派生各指标 ----
        # 情绪温度: state -1~1 -> 温度 5~95
        temperature = 50 + sentiment_state * 45
        temperature = max(2, min(98, temperature + np.random.normal(0, 3)))

        # 情绪周期
        if temperature < 15:
            cycle = '冰点'
        elif temperature < 30:
            cycle = '启动' if state_velocity > 0 else '退潮'
        elif temperature < 55:
            cycle = '发酵' if state_velocity > 0 else '分歧'
        elif temperature < 75:
            cycle = '发酵' if state_velocity > -0.02 else '分歧'
        elif temperature < 88:
            cycle = '高潮'
        else:
            cycle = '高潮'

        # 涨停/跌停/连板/炸板率
        zt_count = max(0, int(20 + temperature * 0.8 + np.random.normal(0, 10)))
        dt_count = max(0, int(30 - temperature * 0.4 + np.random.normal(0, 8)))
        board_height = max(1, min(12, int(1 + temperature / 15 + np.random.normal(0, 0.5))))
        zb_rate = max(0, min(60, 30 - temperature * 0.2 + np.random.normal(0, 5)))

        # 风险等级
        if temperature < 15 or (temperature > 85 and board_height >= 6):
            risk = '高'
        elif 40 <= temperature <= 70:
            risk = '低'
        else:
            risk = '中'

        # ---- 模拟价格变动 ----
        # 价格与情绪正相关：情绪好涨，情绪差跌，加随机噪声
        daily_return = (sentiment_state * 0.003  # 情绪驱动
                        + np.random.normal(0, 0.015)  # 日内波动
                        - 0.0002)  # 轻微负漂移
        price *= (1 + daily_return)
        price = max(0.5, price)  # 价格下限
        open_price = price * (1 + np.random.normal(0, 0.005))  # 模拟开盘价

        # ---- 仓位和策略 ----
        pos_suggestion = suggest_position(temperature, cycle, risk, board_height)
        pos_ratio = parse_position_ratio(pos_suggestion)
        strategy = suggest_strategy(cycle, temperature, zb_rate, board_height, 50)

        # ---- 操作逻辑 ----
        action = '持有'
        trade_pnl = None

        if not is_holding:
            # 空仓 - 判断买入
            if cycle in ['启动', '发酵'] and risk != '高':
                invest = capital * pos_ratio
                shares = int(invest / open_price / 100) * 100
                if shares >= 100:
                    cost = shares * open_price
                    capital -= cost
                    position = shares
                    entry_price = open_price
                    is_holding = True
                    position_ratio = pos_ratio
                    action = f'买入{shares}股@{open_price:.3f}'
        else:
            # 持仓 - 判断卖出
            current_pnl_pct = (price - entry_price) / entry_price * 100

            should_sell = False
            reason = ''

            # 退潮/冰点 必卖
            if cycle in ['退潮', '冰点'] or risk == '高':
                should_sell = True
                reason = '情绪退潮'
            # 分歧 + 亏损超3% 止损
            elif cycle == '分歧' and current_pnl_pct < -3:
                should_sell = True
                reason = '分歧止损'
            # 盈利超15% 止盈
            elif current_pnl_pct > 15:
                should_sell = True
                reason = '获利止盈'
            # 分歧且仓位建议减半
            elif cycle == '分歧' and pos_ratio < position_ratio * 0.5:
                sell_shares = int(position * 0.5 / 100) * 100
                if sell_shares >= 100:
                    revenue = sell_shares * price
                    capital += revenue
                    position -= sell_shares
                    action = f'减仓{sell_shares}股@{price:.3f}'
                    position_ratio = pos_ratio

            if should_sell:
                revenue = position * price
                capital += revenue
                pnl = (price - entry_price) * position
                trade_pnl = pnl
                trade_pnl_list.append(pnl)
                action = f'卖出{int(position)}股@{price:.3f}({reason},盈亏:{pnl:+.0f})'
                position = 0
                is_holding = False
                position_ratio = 0

        position_value = position * price if is_holding else 0
        total_value = capital + position_value
        total_return = (total_value - initial_capital) / initial_capital * 100

        records.append({
            '日期': day,
            '情绪温度': round(temperature, 1),
            '情绪周期': cycle,
            '风险等级': risk,
            '连板高度': board_height,
            '收盘价': round(price, 3),
            '操作': action,
            '现金': round(capital, 0),
            '持仓市值': round(position_value, 0),
            '总资产': round(total_value, 0),
            '总收益率': round(total_return, 2),
        })

    # 统计
    result = calc_backtest_stats(records, initial_capital,
                                  pd.DataFrame(), start_date, end_date)

    # 补充交易盈亏统计
    if trade_pnl_list:
        result['交易盈亏'] = trade_pnl_list
        profit_trades = sum(1 for p in trade_pnl_list if p > 0)
        loss_trades = sum(1 for p in trade_pnl_list if p <= 0)
        result['盈利笔数'] = profit_trades
        result['亏损笔数'] = loss_trades
        result['交易胜率'] = round(profit_trades / len(trade_pnl_list) * 100, 1) if trade_pnl_list else 0
        result['平均盈利'] = round(sum(p for p in trade_pnl_list if p > 0) / max(1, profit_trades), 0)
        result['平均亏损'] = round(sum(p for p in trade_pnl_list if p <= 0) / max(1, loss_trades), 0)

    return result


if __name__ == '__main__':
    import sys

    print("=" * 70)
    print("  情绪策略回测系统")
    print("=" * 70)

    # 默认使用快速回测
    mode = sys.argv[1] if len(sys.argv) > 1 else 'quick'

    if mode == 'quick':
        result = quick_backtest('20250101', '20250331')
    else:
        # 实盘数据回测（需要网络和数据源可用）
        result = backtest_emotion_signal('20250101', '20250331')

    if result:
        print_backtest_report(result)
