"""
emotion.py - 市场情绪计算模块
计算情绪温度、赚钱效应、风险等级、情绪周期
"""

import pandas as pd
import numpy as np
from typing import Dict, Optional


# ============================================================
# 情绪温度计算
# ============================================================

def calc_emotion_temperature(market_stats: Dict,
                             zt_count: int = 0,
                             dt_count: int = 0,
                             zb_count: int = 0,
                             max_board_height: int = 0) -> float:
    """
    计算市场情绪温度 (0~100)
    综合考虑：涨跌比、涨停/跌停比、炸板率、连板高度

    公式:
        temperature = w1*涨跌比得分 + w2*涨停跌停比得分 + w3*连板高度得分 + w4*炸板率得分
    """
    # 1. 涨跌比得分 (权重40%)
    up = market_stats.get('上涨家数', 0)
    down = market_stats.get('下跌家数', 0)
    total = up + down
    if total == 0:
        ratio_score = 50
    else:
        # 涨跌比 -> 0~100: 全跌=0, 涨跌各半=50, 全涨=100
        ratio_score = min(100, max(0, (up / total) * 100))

    # 2. 涨停跌停比得分 (权重25%)
    if zt_count + dt_count == 0:
        zt_dt_score = 50
    else:
        zt_dt_score = min(100, max(0, (zt_count / (zt_count + dt_count)) * 100))

    # 3. 连板高度得分 (权重20%)
    # 连板高度越高，情绪越亢奋: 1板=20, 3板=50, 5板=70, 7板=85, 10板+=100
    if max_board_height <= 0:
        board_score = 10
    else:
        board_score = min(100, 20 + max_board_height * 10)

    # 4. 炸板率得分 (权重15%)
    # 炸板率越高，情绪越差
    total_zt_zb = zt_count + zb_count
    if total_zt_zb == 0:
        zb_rate_score = 50
    else:
        zb_rate = zb_count / total_zt_zb
        # 炸板率 0% = 100分, 30% = 50分, 50%+ = 0分
        zb_rate_score = max(0, min(100, (1 - zb_rate / 0.5) * 100))

    # 加权计算
    temperature = (0.40 * ratio_score +
                   0.25 * zt_dt_score +
                   0.20 * board_score +
                   0.15 * zb_rate_score)

    return round(temperature, 1)


# ============================================================
# 赚钱效应指数
# ============================================================

def calc_profit_effect(market_stats: Dict,
                       zt_count: int = 0,
                       dt_count: int = 0,
                       avg_pct: float = 0.0) -> float:
    """
    计算市场赚钱效应指数 (-100 ~ 100)
    > 0 赚钱效应好, < 0 亏钱效应强
    """
    up = market_stats.get('上涨家数', 0)
    down = market_stats.get('下跌家数', 0)
    total = up + down

    if total == 0:
        return 0.0

    # 涨跌比贡献
    ratio = (up - down) / total * 100

    # 涨停跌停贡献
    zt_dt = (zt_count - dt_count) / max(1, zt_count + dt_count) * 30

    # 平均涨跌幅贡献
    avg_contrib = avg_pct * 5

    # 综合得分
    score = ratio * 0.5 + zt_dt * 0.3 + avg_contrib * 0.2
    return round(max(-100, min(100, score)), 1)


# ============================================================
# 炸板率计算
# ============================================================

def calc_zb_rate(zt_count: int, zb_count: int) -> float:
    """计算炸板率(%)"""
    total = zt_count + zb_count
    if total == 0:
        return 0.0
    return round(zb_count / total * 100, 1)


# ============================================================
# 风险等级判定
# ============================================================

def calc_risk_level(temperature: float, zb_rate: float,
                    max_board_height: int, dt_count: int) -> str:
    """
    判定风险等级：低/中/高

    规则:
    - 高风险: 情绪温度>80 且 连板高度>=6 且 炸板率>30% (高潮退潮信号)
    - 高风险: 情绪温度<20 且 跌停数>50 (冰点恐慌)
    - 中风险: 情绪温度在40~70之间 或 炸板率15%~30%
    - 低风险: 情绪温度在40~70 且 炸板率<15% 且 连板高度3~5 (健康上涨)
    """
    # 高潮退潮信号
    if temperature > 80 and max_board_height >= 6 and zb_rate > 30:
        return "高"
    # 冰点恐慌
    if temperature < 20 and dt_count > 50:
        return "高"
    # 高位分歧
    if temperature > 75 and zb_rate > 25:
        return "高"
    # 健康上涨
    if 40 <= temperature <= 70 and zb_rate < 15 and 3 <= max_board_height <= 5:
        return "低"
    # 中等
    if 40 <= temperature <= 70:
        return "中"
    # 低温区
    if temperature < 40:
        if temperature < 15:
            return "高"  # 极度冰点，抄底需谨慎
        return "中"
    # 高温区
    if temperature > 70:
        return "中"
    return "中"


# ============================================================
# 情绪周期判定
# ============================================================

def calc_emotion_cycle(temperature: float, zb_rate: float,
                       max_board_height: int, profit_effect: float,
                       zt_count: int, dt_count: int) -> str:
    """
    判定当前情绪周期: 启动/发酵/高潮/分歧/退潮/冰点

    周期定义:
    - 冰点: 温度<15, 涨停<10, 跌停>涨停, 赚钱效应<-30
    - 启动: 温度15~35, 涨停开始增加, 连板高度2~3, 赚钱效应转正
    - 发酵: 温度35~55, 涨停20~50, 连板高度3~5, 赚钱效应>20
    - 高潮: 温度>75, 涨停>50, 连板高度>=5, 赚钱效应>50
    - 分歧: 温度50~70且炸板率>20%, 或连板高度下降
    - 退潮: 温度从高位回落至40~55, 涨停减少, 跌停增加
    """
    # 冰点
    if temperature < 15 and zt_count < 10 and dt_count > zt_count:
        return "冰点"

    # 启动
    if 15 <= temperature < 35 and zt_count >= 10 and profit_effect > -10:
        return "启动"

    # 发酵
    if 35 <= temperature < 55 and zt_count >= 20 and max_board_height >= 3:
        return "发酵"

    # 高潮
    if temperature >= 75 and zt_count >= 50 and max_board_height >= 5:
        return "高潮"

    # 退潮 - 高位回落
    if 40 <= temperature < 55 and dt_count > 20 and profit_effect < 0:
        return "退潮"

    # 分歧 - 炸板率偏高
    if 50 <= temperature <= 70 and zb_rate > 20:
        return "分歧"

    # 温度很高但涨停不多，分歧阶段
    if 55 <= temperature < 75 and zb_rate > 15:
        return "分歧"

    # 温度很低但开始回升，可能是启动
    if 15 <= temperature < 25 and profit_effect > 0:
        return "启动"

    # 默认
    if temperature < 25:
        return "冰点"
    elif temperature < 45:
        return "启动"
    elif temperature < 65:
        return "发酵"
    elif temperature < 80:
        return "分歧"
    else:
        return "高潮"


# ============================================================
# 综合情绪分析
# ============================================================

def analyze_emotion(data: Dict) -> Dict:
    """
    综合分析市场情绪，返回完整情绪指标字典

    输入: data_fetch.fetch_all_data() 返回的数据字典
    """
    result = {
        '情绪温度': 0,
        '赚钱效应': 0,
        '炸板率': 0,
        '风险等级': '中',
        '情绪周期': '未知',
        '上涨家数': 0,
        '下跌家数': 0,
        '平盘数': 0,
        '涨停数': 0,
        '跌停数': 0,
        '连板高度': 0,
        '涨停池': None,
        '跌停池': None,
        '连板池': None,
        '炸板池': None,
    }

    # 市场统计
    market_stats = data.get('market_stats', {})

    # 涨停池
    zt_df = data.get('zt')
    zt_count = len(zt_df) if zt_df is not None and not zt_df.empty else 0

    # 跌停池
    dt_df = data.get('dt')
    dt_count = len(dt_df) if dt_df is not None and not dt_df.empty else 0

    # 炸板池
    zb_df = data.get('zb')
    zb_count = len(zb_df) if zb_df is not None and not zb_df.empty else 0

    # 连板池
    zt_strong_df = data.get('zt_strong')

    # 连板高度
    max_board_height = 0
    if zt_strong_df is not None and not zt_strong_df.empty and '连板数' in zt_strong_df.columns:
        max_board_height = int(pd.to_numeric(zt_strong_df['连板数'], errors='coerce').max())
    # 如果连板池没有数据，从涨停池获取
    if max_board_height == 0 and zt_df is not None and not zt_df.empty and '连板数' in zt_df.columns:
        max_board_height = int(pd.to_numeric(zt_df['连板数'], errors='coerce').max())

    # 全市场平均涨跌幅
    avg_pct = 0.0
    all_stock = data.get('all_stock')
    if all_stock is not None and not all_stock.empty and '涨跌幅' in all_stock.columns:
        avg_pct = float(pd.to_numeric(all_stock['涨跌幅'], errors='coerce').mean())

    # 计算各指标
    temperature = calc_emotion_temperature(
        market_stats, zt_count, dt_count, zb_count, max_board_height
    )
    profit_effect = calc_profit_effect(
        market_stats, zt_count, dt_count, avg_pct
    )
    zb_rate = calc_zb_rate(zt_count, zb_count)
    risk_level = calc_risk_level(temperature, zb_rate, max_board_height, dt_count)
    emotion_cycle = calc_emotion_cycle(
        temperature, zb_rate, max_board_height, profit_effect,
        zt_count, dt_count
    )

    # 组装结果
    result.update({
        '情绪温度': temperature,
        '赚钱效应': profit_effect,
        '炸板率': zb_rate,
        '风险等级': risk_level,
        '情绪周期': emotion_cycle,
        '上涨家数': market_stats.get('上涨家数', 0),
        '下跌家数': market_stats.get('下跌家数', 0),
        '平盘数': market_stats.get('平盘数', 0),
        '涨停数': zt_count,
        '跌停数': dt_count,
        '连板高度': max_board_height,
        '涨停池': zt_df,
        '跌停池': dt_df,
        '连板池': zt_strong_df,
        '炸板池': zb_df,
    })

    return result


# ============================================================
# 历史情绪计算（回测用）
# ============================================================

def analyze_emotion_history(date_str: str, zt_df: Optional[pd.DataFrame],
                            dt_df: Optional[pd.DataFrame],
                            zb_df: Optional[pd.DataFrame],
                            all_stock_df: Optional[pd.DataFrame] = None) -> Dict:
    """
    基于历史数据计算情绪指标（回测专用）

    参数:
        date_str: 日期字符串
        zt_df: 涨停池DataFrame
        dt_df: 跌停池DataFrame
        zb_df: 炸板池DataFrame
        all_stock_df: 全市场行情DataFrame（可选）
    """
    # 构造market_stats
    market_stats = {'上涨家数': 0, '下跌家数': 0, '平盘数': 0}
    if all_stock_df is not None and not all_stock_df.empty and '涨跌幅' in all_stock_df.columns:
        pct = pd.to_numeric(all_stock_df['涨跌幅'], errors='coerce')
        market_stats['上涨家数'] = int((pct > 0).sum())
        market_stats['下跌家数'] = int((pct < 0).sum())
        market_stats['平盘数'] = int((pct == 0).sum())

    zt_count = len(zt_df) if zt_df is not None and not zt_df.empty else 0
    dt_count = len(dt_df) if dt_df is not None and not dt_df.empty else 0
    zb_count = len(zb_df) if zb_df is not None and not zb_df.empty else 0

    # 连板高度
    max_board_height = 0
    if zt_df is not None and not zt_df.empty and '连板数' in zt_df.columns:
        max_board_height = int(pd.to_numeric(zt_df['连板数'], errors='coerce').max())

    # 平均涨跌幅
    avg_pct = 0.0
    if all_stock_df is not None and not all_stock_df.empty and '涨跌幅' in all_stock_df.columns:
        avg_pct = float(pd.to_numeric(all_stock_df['涨跌幅'], errors='coerce').mean())

    temperature = calc_emotion_temperature(market_stats, zt_count, dt_count, zb_count, max_board_height)
    profit_effect = calc_profit_effect(market_stats, zt_count, dt_count, avg_pct)
    zb_rate = calc_zb_rate(zt_count, zb_count)
    risk_level = calc_risk_level(temperature, zb_rate, max_board_height, dt_count)
    emotion_cycle = calc_emotion_cycle(temperature, zb_rate, max_board_height, profit_effect, zt_count, dt_count)

    return {
        '日期': date_str,
        '情绪温度': temperature,
        '赚钱效应': profit_effect,
        '炸板率': zb_rate,
        '风险等级': risk_level,
        '情绪周期': emotion_cycle,
        '涨停数': zt_count,
        '跌停数': dt_count,
        '连板高度': max_board_height,
        '上涨家数': market_stats.get('上涨家数', 0),
        '下跌家数': market_stats.get('下跌家数', 0),
    }


if __name__ == '__main__':
    from data_fetch import fetch_all_data
    print("=" * 60)
    print("测试情绪计算模块")
    print("=" * 60)
    data = fetch_all_data()
    emotion = analyze_emotion(data)
    for k, v in emotion.items():
        if not isinstance(v, pd.DataFrame):
            print(f"  {k}: {v}")
