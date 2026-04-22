"""
leader.py - 龙头股智能分析模块
识别总龙头、空间龙、板块龙、先锋龙、补涨龙、中位股
判断龙头所处阶段：启动/加速/分歧/反包/见顶
"""

import pandas as pd
import numpy as np
from typing import Dict, List, Optional


# ============================================================
# 龙头属性计算
# ============================================================

def calc_seal_strength_vectorized(df: pd.DataFrame) -> pd.Series:
    """
    向量化计算封单强度 (0~100)
    综合封板资金、炸板次数、封板时间
    """
    # 封板资金得分: > 5亿满分, < 5000万低分
    seal_money = pd.to_numeric(df.get('封板资金', 0), errors='coerce').fillna(0)
    seal_money_score = (seal_money / 5e8 * 30).clip(0, 30)

    # 炸板次数得分
    zb_times = pd.to_numeric(df.get('炸板次数', 0), errors='coerce').fillna(0).astype(int)
    zb_score = pd.Series(20, index=df.index)
    zb_score = zb_score.where(zb_times == 0, 10)  # 1次→10分
    zb_score = zb_score.where(zb_times <= 1, 0)    # 2次→0分
    zb_score = zb_score.where(zb_times <= 2, -10)  # 3次+→-10分

    total = 50.0 + seal_money_score + zb_score
    return total.clip(0, 100).round(1)


def calc_seal_strength(row: pd.Series) -> float:
    """逐行封单强度（兼容旧接口）"""
    return float(calc_seal_strength_vectorized(pd.DataFrame([row])).iloc[0])


def calc_leader_stage(board_height: int, seal_strength: float,
                      zb_times: int, is_first_seal: bool = True) -> str:
    """
    判断龙头所处阶段: 启动/加速/分歧/反包/见顶

    规则:
    - 启动: 连板1~2, 封单强
    - 加速: 连板3~5, 封单强, 无炸板
    - 分歧: 连板>=3, 炸板>=1, 封单一般
    - 反包: 连板>=2, 有炸板但最终封住
    - 见顶: 连板>=6, 炸板>=2, 封单弱
    """
    # 见顶信号
    if board_height >= 6 and zb_times >= 2 and seal_strength < 50:
        return "见顶"

    # 加速
    if 3 <= board_height <= 5 and seal_strength >= 60 and zb_times == 0:
        return "加速"

    # 启动
    if 1 <= board_height <= 2 and seal_strength >= 50:
        return "启动"

    # 分歧
    if board_height >= 3 and zb_times >= 1 and 30 < seal_strength < 70:
        return "分歧"

    # 反包
    if board_height >= 2 and zb_times >= 1 and seal_strength >= 50:
        return "反包"

    # 默认
    if board_height >= 5:
        return "见顶"
    elif board_height >= 3:
        return "分歧"
    else:
        return "启动"


# ============================================================
# 龙头类型识别
# ============================================================

def identify_leaders(zt_df: Optional[pd.DataFrame],
                     zt_strong_df: Optional[pd.DataFrame] = None,
                     top_n: int = 15) -> List[Dict]:
    """
    从涨停池数据中识别各类龙头（向量化版本）

    返回龙头列表，每个龙头包含:
    - 名称, 代码, 连板高度, 龙位类型, 封单强度, 换手率, 所属概念, 龙头阶段
    """
    if zt_df is None or zt_df.empty:
        return []

    # 合并连板数据
    df = zt_df.copy()

    # 确保必要列存在
    if '连板数' not in df.columns:
        df['连板数'] = 1
    df['连板数'] = pd.to_numeric(df['连板数'], errors='coerce').fillna(1).astype(int)

    # 按连板数排序
    df = df.sort_values('连板数', ascending=False).reset_index(drop=True)

    # 向量化计算封单强度
    df['封单强度'] = calc_seal_strength_vectorized(df)

    # 向量化识别龙位类型
    df['龙位'] = identify_leader_types_vectorized(df)

    # 龙头阶段（逻辑复杂，逐行计算，行数少不影响性能）
    zb_times_col = pd.to_numeric(df.get('炸板次数', 0), errors='coerce').fillna(0).astype(int)
    df['龙头阶段'] = [
        calc_leader_stage(int(row['连板数']), float(row['封单强度']), int(zb_times_col.iloc[i]))
        for i, row in df.iterrows()
    ]

    # 换手率
    df['换手率'] = pd.to_numeric(df.get('换手率', 0), errors='coerce').fillna(0)

    # 取 top_n
    df = df.head(top_n)

    # 输出为字典列表
    leaders = df[['名称', '代码', '连板数', '龙位', '封单强度', '换手率',
                   '所属行业', '龙头阶段']].rename(columns={
        '连板数': '连板高度',
        '所属行业': '所属概念',
    }).to_dict('records')

    # 补充炸板次数
    for i, leader in enumerate(leaders):
        idx = df.index[i]
        leader['炸板次数'] = int(zb_times_col.loc[idx])

    return leaders


def identify_leader_types_vectorized(df: pd.DataFrame) -> pd.Series:
    """
    向量化识别龙头类型: 总龙头/空间龙/板块龙/先锋龙/补涨龙/中位股
    """
    board = df['连板数']
    max_height = board.max()
    seal = df['封单强度']
    rank_idx = df.index.astype(int)  # 已按连板数排序，index即为排名

    result = pd.Series('中位股', index=df.index)

    # 总龙头: 排名第1 + 连板最高 + 封单>=60
    mask_zong = (rank_idx == df.index[0]) & (board == max_height) & (seal >= 60)
    result = result.where(~mask_zong, '总龙头')

    # 空间龙: 连板最高但非总龙头, 或连板>=4
    mask_kongjian = (~mask_zong) & ((board == max_height) | (board >= 4))
    result = result.where(~mask_kongjian, '空间龙')

    # 先锋龙: 连板2~3且封单>=70（排除已被标记的）
    mask_xianfeng = (result == '中位股') & (board.isin([2, 3])) & (seal >= 70)
    result = result.where(~mask_xianfeng, '先锋龙')

    # 补涨龙: 连板2~3且封单<70（排除已被标记的）
    mask_buzhang = (result == '中位股') & (board.isin([2, 3]))
    result = result.where(~mask_buzhang, '补涨龙')

    # 连板1且封单>=70: 先锋龙
    mask_xianfeng_1 = (result == '中位股') & (board == 1) & (seal >= 70)
    result = result.where(~mask_xianfeng_1, '先锋龙')

    return result


def identify_leader_type(board_height: int, max_height: int,
                         rank_idx: int, total_count: int,
                         seal_strength: float) -> str:
    """逐行龙头类型（兼容旧接口）"""
    mini_df = pd.DataFrame({
        '连板数': [board_height],
        '封单强度': [seal_strength],
    }, index=[rank_idx])
    return str(identify_leader_types_vectorized(mini_df).iloc[0])


# ============================================================
# 龙头股汇总分析
# ============================================================

def analyze_leaders(data: Dict) -> Dict:
    """
    综合分析龙头股

    输入: data_fetch.fetch_all_data() 返回的数据字典
    """
    result = {
        '龙头列表': [],
        '总龙头': None,
        '空间龙': None,
        '最高连板': 0,
        '龙头阶段分布': {},
        '高位退潮风险': False,
        '冰点反转信号': False,
    }

    zt_df = data.get('zt')
    zt_strong_df = data.get('zt_strong')

    # 识别龙头
    leaders = identify_leaders(zt_df, zt_strong_df, top_n=15)
    result['龙头列表'] = leaders

    if not leaders:
        return result

    # 最高连板
    result['最高连板'] = max(l['连板高度'] for l in leaders)

    # 找总龙头
    for l in leaders:
        if l['龙位'] == '总龙头':
            result['总龙头'] = l
            break
    if result['总龙头'] is None and leaders:
        result['总龙头'] = leaders[0]

    # 找空间龙
    for l in leaders:
        if l['龙位'] == '空间龙':
            result['空间龙'] = l
            break

    # 龙头阶段分布
    stage_dist = {}
    for l in leaders:
        stage = l['龙头阶段']
        stage_dist[stage] = stage_dist.get(stage, 0) + 1
    result['龙头阶段分布'] = stage_dist

    # 高位退潮风险: 最高连板>=6 且 多数龙头在分歧/见顶阶段
    see_top_count = stage_dist.get('见顶', 0)
    diverge_count = stage_dist.get('分歧', 0)
    if result['最高连板'] >= 6 and (see_top_count + diverge_count) >= len(leaders) * 0.5:
        result['高位退潮风险'] = True

    # 冰点反转信号: 最高连板<=2 且 龙头处于启动阶段
    startup_count = stage_dist.get('启动', 0)
    if result['最高连板'] <= 2 and startup_count >= len(leaders) * 0.7:
        result['冰点反转信号'] = True

    return result


# ============================================================
# 历史龙头分析（回测用）
# ============================================================

def analyze_leaders_history(zt_df: Optional[pd.DataFrame]) -> Dict:
    """基于历史涨停池数据识别龙头（回测专用）"""
    leaders = identify_leaders(zt_df, top_n=10)
    max_height = max((l['连板高度'] for l in leaders), default=0)

    stage_dist = {}
    for l in leaders:
        stage = l['龙头阶段']
        stage_dist[stage] = stage_dist.get(stage, 0) + 1

    return {
        '龙头列表': leaders,
        '最高连板': max_height,
        '龙头阶段分布': stage_dist,
        '高位退潮风险': max_height >= 6 and stage_dist.get('见顶', 0) + stage_dist.get('分歧', 0) >= len(leaders) * 0.5 if leaders else False,
        '冰点反转信号': max_height <= 2 and stage_dist.get('启动', 0) >= len(leaders) * 0.7 if leaders else False,
    }


if __name__ == '__main__':
    from data_fetch import fetch_all_data
    print("=" * 60)
    print("测试龙头分析模块")
    print("=" * 60)
    data = fetch_all_data()
    leader_data = analyze_leaders(data)

    print(f"\n最高连板: {leader_data['最高连板']}")
    print(f"高位退潮风险: {leader_data['高位退潮风险']}")
    print(f"冰点反转信号: {leader_data['冰点反转信号']}")

    if leader_data['总龙头']:
        l = leader_data['总龙头']
        print(f"\n总龙头: {l['名称']}({l['代码']}) | 连板:{l['连板高度']} | 封单强度:{l['封单强度']} | 阶段:{l['龙头阶段']}")

    print("\n--- 龙头列表 ---")
    for l in leader_data['龙头列表']:
        print(f"  {l['名称']}({l['代码']}) | 连板:{l['连板高度']} | {l['龙位']} | 封单:{l['封单强度']} | {l['龙头阶段']} | {l['所属概念']}")
