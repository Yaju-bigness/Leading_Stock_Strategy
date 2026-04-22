"""
main_thread.py - 市场主线识别模块
按涨幅、涨停数、连板高度、资金强度、持续性排序
自动识别当前主线、支线、轮动补涨板块

板块数据来源:
  1. 新浪实时概念板块（主源，包含涨跌幅/成交额/领涨股）
  2. 涨停池推导（备选，补充涨停数/连板高度）
"""

import pandas as pd
import numpy as np
from typing import Dict, List, Optional


# ============================================================
# 板块评分计算（适配涨停池推导的板块数据）
# ============================================================

def calc_sector_scores_vectorized(df: pd.DataFrame) -> pd.Series:
    """
    向量化计算板块强度评分 (0~100)

    综合考虑:
    - 涨跌幅 (权重35%) - 板块当日整体涨幅
    - 成交额 (权重20%) - 资金参与度
    - 涨停数量 (权重25%) - 最核心指标
    - 连板高度 (权重20%) - 持续性指标
    """
    pct = pd.to_numeric(df.get('涨跌幅', 0), errors='coerce').fillna(0)
    amt = pd.to_numeric(df.get('成交额', 0), errors='coerce').fillna(0)
    zt = pd.to_numeric(df.get('涨停数', 0), errors='coerce').fillna(0)
    board = pd.to_numeric(df.get('连板高度', 0), errors='coerce').fillna(0)

    pct_s = ((pct + 5) / 10 * 100).clip(0, 100)
    amt_s = (amt / 5e10 * 100).clip(0, 100)
    zt_s = (zt * 10).clip(upper=100)
    board_s = (board * 20).clip(upper=100)

    return (pct_s * 0.35 + amt_s * 0.20 + zt_s * 0.25 + board_s * 0.20).round(1)


# ============================================================
# 主线板块排序
# ============================================================

def rank_sectors(sector_df: Optional[pd.DataFrame], top_n: int = 10) -> pd.DataFrame:
    """
    对板块进行综合评分排序，返回前N个板块

    输入: build_sector_ranking() 的输出，已包含强度评分和类型
    这里重新计算综合评分并排序
    """
    if sector_df is None or sector_df.empty:
        return pd.DataFrame(columns=['板块名称', '涨跌幅', '成交额', '涨停数',
                                      '连板高度', '领涨股名称', '强度评分', '类型'])

    df = sector_df.copy()

    # 向量化计算评分
    df['强度评分'] = calc_sector_scores_vectorized(df)

    # 按评分排序
    df = df.sort_values('强度评分', ascending=False).reset_index(drop=True)

    # 重新标记类型
    df['类型'] = '轮动'
    if len(df) >= 1:
        df.loc[0, '类型'] = '主线'
    if len(df) >= 2:
        df.loc[1, '类型'] = '支线'
    if len(df) >= 3:
        df.loc[2, '类型'] = '支线'
    for i in range(3, len(df)):
        if df.loc[i, '强度评分'] > 60:
            df.loc[i, '类型'] = '轮动补涨'

    return df.head(top_n)


# ============================================================
# 主线持续性判断
# ============================================================

def judge_persistence(sector_row: Dict, history_scores: List[float] = None) -> str:
    """
    判断主线持续性

    规则:
    - 连续3天评分>70: 强持续
    - 连续2天评分>60: 中持续
    - 今日评分>60但无历史: 新晋
    - 评分下降: 减弱
    - 评分<40: 退潮
    """
    current_score = sector_row.get('强度评分', 0)

    if history_scores is None or len(history_scores) == 0:
        if current_score > 70:
            return "新晋强势"
        elif current_score > 50:
            return "新晋"
        else:
            return "偏弱"

    avg_history = sum(history_scores) / len(history_scores)

    if len(history_scores) >= 3 and all(s > 70 for s in history_scores[-3:]):
        return "强持续"
    elif len(history_scores) >= 2 and all(s > 60 for s in history_scores[-2:]):
        return "中持续"
    elif current_score < avg_history - 10:
        return "减弱"
    elif current_score < 40:
        return "退潮"
    else:
        return "持续"


# ============================================================
# 综合主线分析
# ============================================================

def analyze_main_threads(data: Dict, emotion_data: Optional[Dict] = None) -> Dict:
    """
    综合分析市场主线

    输入: data_fetch.fetch_all_data() 返回的数据字典
    返回: 主线分析结果字典
    """
    result = {
        '板块排名': pd.DataFrame(),
        '当前主线': '',
        '主线强度': 0,
        '主线持续性': '未知',
        '主线切换信号': False,
        '支线板块': [],
        '轮动板块': [],
    }

    sector_df = data.get('sector')  # 从涨停池推导的板块数据

    # 板块排名
    sector_rank = rank_sectors(sector_df, top_n=10)
    result['板块排名'] = sector_rank

    # 当前主线
    if not sector_rank.empty:
        main_sector = sector_rank.iloc[0]
        result['当前主线'] = str(main_sector.get('板块名称', ''))
        result['主线强度'] = float(main_sector.get('强度评分', 0))
        result['主线持续性'] = judge_persistence(main_sector.to_dict())

    # 支线板块
    if len(sector_rank) >= 2:
        result['支线板块'] = sector_rank[sector_rank['类型'] == '支线']['板块名称'].tolist()

    # 轮动板块
    result['轮动板块'] = sector_rank[sector_rank['类型'].isin(['轮动', '轮动补涨'])]['板块名称'].tolist()

    # 主线切换信号
    if len(sector_rank) >= 2:
        main_score = sector_rank.iloc[0].get('强度评分', 0)
        second_score = sector_rank.iloc[1].get('强度评分', 0)
        if main_score - second_score < 5 and main_score < 70:
            result['主线切换信号'] = True

    return result


if __name__ == '__main__':
    from data_fetch import fetch_all_data
    print("=" * 60)
    print("测试主线识别模块")
    print("=" * 60)
    data = fetch_all_data()
    threads = analyze_main_threads(data)
    print("\n--- 板块排名 ---")
    if not threads['板块排名'].empty:
        print(threads['板块排名'].to_string())
    print(f"\n当前主线: {threads['当前主线']} | 强度: {threads['主线强度']} | 持续性: {threads['主线持续性']}")
    print(f"支线: {threads['支线板块']}")
    print(f"轮动: {threads['轮动板块']}")
    print(f"主线切换信号: {threads['主线切换信号']}")
