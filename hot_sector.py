"""
hot_sector.py - 当日热点板块分析模块
整合板块排名 + 板块内龙头股识别 + 操作建议
将板块和龙头股从"分离"变为"联动"
"""

import pandas as pd
import numpy as np
from typing import Dict, List, Optional


# ============================================================
# 同花顺行业名称 → 涨停池所属行业 映射
# ============================================================

# 同花顺行业分类与东方财富涨停池行业分类的名称映射
_INDUSTRY_NAME_MAP = {
    '半导体': ['半导体', '半导体及元件'],
    '通信设备': ['通信设备', '通信'],
    '消费电子': ['消费电子', '电子'],
    '计算机设备': ['计算机设备', '计算机'],
    '光学光电子': ['光学光电子', '光学光电', '光电'],
    '军工电子': ['军工电子', '军工'],
    '电子化学品': ['电子化学品', '化学制品'],
    '电池': ['电池', '电气设备'],
    '电网设备': ['电网设备', '电力设备'],
    '元件': ['元件', '电子元件'],
    '软件开发': ['软件开发', '计算机应用'],
    'IT服务': ['IT服务', '计算机应用'],
    '通信服务': ['通信服务', '通信'],
    '小金属': ['小金属', '有色金属'],
    '汽车零部件': ['汽车零部件', '汽车零配件'],
    '汽车整车': ['汽车整车', '汽车'],
    '电力': ['电力', '电力及新能源'],
    '其他电子': ['其他电子'],
    '其他电源设备': ['其他电源设备', '电源设备'],
    '自动化设备': ['自动化设备', '自动化'],
}


def _match_industry(ths_name: str, zt_industry: str) -> bool:
    """判断同花顺行业名与涨停池行业名是否匹配"""
    aliases = _INDUSTRY_NAME_MAP.get(ths_name, [ths_name])
    zt_lower = zt_industry.strip()
    for alias in aliases:
        if alias in zt_lower or zt_lower in alias:
            return True
    return False


# ============================================================
# 热度评级
# ============================================================

def calc_hot_rating(pct: float, amt_yi: float, net_inflow: float,
                    up_count: int, down_count: int) -> str:
    """
    计算板块热度评级 (1~5星)

    综合考虑: 涨跌幅(40%) + 成交额(20%) + 净流入(20%) + 涨跌比(20%)
    """
    # 涨跌幅得分: -5%~+5% → 0~100
    pct_score = max(0, min(100, (pct + 5) / 10 * 100))

    # 成交额得分: 0~2000亿 → 0~100
    amt_score = min(100, amt_yi / 2000 * 100)

    # 净流入得分: -100~+200亿 → 0~100
    net_score = max(0, min(100, (net_inflow + 100) / 300 * 100))

    # 涨跌比得分
    total = up_count + down_count
    if total > 0:
        ratio_score = (up_count / total) * 100
    else:
        ratio_score = 50

    score = pct_score * 0.40 + amt_score * 0.20 + net_score * 0.20 + ratio_score * 0.20

    if score >= 80:
        return '★★★★★'
    elif score >= 65:
        return '★★★★☆'
    elif score >= 50:
        return '★★★☆☆'
    elif score >= 35:
        return '★★☆☆☆'
    else:
        return '★☆☆☆☆'


# ============================================================
# 板块操作建议
# ============================================================

def suggest_sector_action(pct: float, net_inflow: float,
                          up_count: int, down_count: int,
                          leader_stages: List[str],
                          emotion_cycle: str) -> str:
    """
    生成板块维度的操作建议

    规则:
    - 强势启动: 涨幅>3% + 净流入>50亿 + 龙头加速
    - 持续发酵: 涨幅1~3% + 净流入>20亿 + 涨跌比>5:1
    - 高位分歧: 涨幅>2%但净流出 + 龙头分歧
    - 轮动补涨: 涨幅1~2% + 净流入小 + 无涨停龙头
    - 减弱退潮: 涨幅<1% + 净流出
    """
    has_accel = '加速' in leader_stages
    has_diverge = '分歧' in leader_stages
    has_top = '见顶' in leader_stages

    up_down_ratio = up_count / max(1, down_count)

    # 见顶龙头+净流出 → 减弱退潮
    if has_top and net_inflow < 0:
        return '板块龙头见顶且资金流出，回避为主'

    # 强势启动
    if pct > 3 and net_inflow > 50:
        if has_accel:
            return '主力强势介入，龙头加速中可打板/半路'
        else:
            return '板块强势拉升，关注龙头介入机会'

    # 高位分歧
    if pct > 2 and net_inflow < 0:
        return '板块分歧中，资金流出，等龙头明确方向再操作'

    if has_diverge and pct > 1.5:
        return '板块内部分歧，龙头未明，低吸优于追高'

    # 持续发酵
    if pct > 1 and net_inflow > 20 and up_down_ratio > 3:
        return '板块持续走强，低吸/半路龙头为主'

    if pct > 1 and net_inflow > 0:
        if has_accel:
            return '板块温和走强，龙头加速可跟随'
        else:
            return '板块震荡上行，关注龙头低吸机会'

    # 轮动补涨
    if 0.5 < pct <= 2 and abs(net_inflow) < 20:
        return '板块轮动补涨，谨慎参与'

    # 减弱退潮
    if pct < 1 and net_inflow < 0:
        return '板块动能减弱，暂时回避'

    if emotion_cycle in ('退潮', '冰点'):
        return '市场情绪低迷，板块建议观望'

    return '板块表现一般，等待明确信号'


# ============================================================
# 板块内龙头股操作建议
# ============================================================

def suggest_leader_action(stage: str, board_height: int,
                          seal_strength: float,
                          emotion_cycle: str) -> Dict:
    """
    为单个龙头股生成操作建议

    返回: {'操作': '打板/低吸/半路/观望', '理由': '...'}
    """
    if stage == '见顶':
        return {'操作': '观望', '理由': '龙头见顶信号，不参与'}

    if stage == '启动':
        if board_height <= 2 and seal_strength >= 60:
            return {'操作': '半路', '理由': f'{board_height}板启动确认中，封单较强可半路介入'}
        else:
            return {'操作': '观望', '理由': '启动阶段待确认，等封板信号'}

    if stage == '加速':
        if emotion_cycle in ('发酵', '高潮'):
            return {'操作': '打板', '理由': f'{board_height}板加速中，情绪配合可打板'}
        elif emotion_cycle == '分歧':
            return {'操作': '半路', '理由': f'{board_height}板加速但市场分歧，半路谨慎介入'}
        else:
            return {'操作': '半路', '理由': f'{board_height}板加速中，可半路跟入'}

    if stage == '分歧':
        if seal_strength >= 60:
            return {'操作': '低吸', '理由': f'{board_height}板分歧但封单尚可，低吸等反包'}
        else:
            return {'操作': '观望', '理由': f'{board_height}板分歧且封单弱，不追高'}

    if stage == '反包':
        if emotion_cycle in ('分歧', '退潮'):
            return {'操作': '低吸', '理由': '反包板低吸，快进快出'}
        else:
            return {'操作': '半路', '理由': '反包确认中，可半路试探'}

    return {'操作': '观望', '理由': '阶段不明确，等待信号'}


# ============================================================
# 匹配板块内龙头股
# ============================================================

def _match_sector_leaders(sector_name: str, sector_type: str,
                          zt_df: Optional[pd.DataFrame],
                          leader_list: List[Dict]) -> List[Dict]:
    """
    从涨停池和全局龙头列表中匹配属于该板块的龙头股

    匹配策略:
    1. 行业板块: 涨停池"所属行业"与板块名模糊匹配
    2. 概念板块: 从全局龙头列表中匹配（概念覆盖面广，匹配困难时降级为领涨股）
    """
    matched = []

    if zt_df is not None and not zt_df.empty and '所属行业' in zt_df.columns:
        # 筛选属于该板块的涨停股
        if sector_type == '行业':
            mask = zt_df['所属行业'].apply(lambda x: _match_industry(sector_name, str(x)))
        else:
            # 概念板块匹配较难，用关键词匹配
            mask = zt_df['所属行业'].apply(
                lambda x: sector_name[:2] in str(x) or str(x)[:2] in sector_name
            )
        sector_zt = zt_df[mask]

        if not sector_zt.empty:
            # 按连板数+封板资金排序
            if '连板数' in sector_zt.columns:
                sector_zt = sector_zt.sort_values(
                    ['连板数', '封板资金'], ascending=[False, False]
                ).reset_index(drop=True)
            else:
                sector_zt = sector_zt.sort_values(
                    '封板资金', ascending=False
                ).reset_index(drop=True)

            # 取前3只
            for _, row in sector_zt.head(3).iterrows():
                board_h = int(row.get('连板数', 1)) if '连板数' in row.index else 1
                name = str(row.get('名称', ''))
                code = str(row.get('代码', ''))

                # 检查是否在全局龙头列表中（获取封单强度和阶段）
                leader_info = None
                for l in leader_list:
                    if l.get('代码') == code:
                        leader_info = l
                        break

                if leader_info:
                    matched.append({
                        '名称': name,
                        '代码': code,
                        '连板高度': board_h,
                        '封单强度': leader_info.get('封单强度', 0),
                        '龙头阶段': leader_info.get('龙头阶段', '启动'),
                        '炸板次数': leader_info.get('炸板次数', 0),
                    })
                else:
                    zb = int(row.get('炸板次数', 0)) if '炸板次数' in row.index else 0
                    matched.append({
                        '名称': name,
                        '代码': code,
                        '连板高度': board_h,
                        '封单强度': 0,
                        '龙头阶段': '启动',
                        '炸板次数': zb,
                    })

    # 如果涨停池没匹配到，从全局龙头列表中模糊匹配
    if not matched and sector_type == '概念':
        for l in leader_list:
            industry = str(l.get('所属概念', ''))
            if sector_name[:2] in industry or industry[:2] in sector_name:
                matched.append({
                    '名称': l.get('名称', ''),
                    '代码': l.get('代码', ''),
                    '连板高度': l.get('连板高度', 1),
                    '封单强度': l.get('封单强度', 0),
                    '龙头阶段': l.get('龙头阶段', '启动'),
                    '炸板次数': l.get('炸板次数', 0),
                })
                if len(matched) >= 2:
                    break

    return matched


# ============================================================
# 综合热点板块分析
# ============================================================

def analyze_hot_sectors(data: Dict, emotion_data: Dict,
                        leader_data: Dict) -> Dict:
    """
    综合分析当日热点板块

    输入: fetch_all_data() 的数据 + analyze_emotion() + analyze_leaders() 的结果
    返回: 热点板块分析结果字典
    """
    result = {
        '热点板块': [],
    }

    emotion_cycle = emotion_data.get('情绪周期', '未知')
    zt_df = data.get('zt')
    leader_list = leader_data.get('龙头列表', [])

    # 收集所有板块数据
    all_boards = []

    # 同花顺行业板块
    ths_industries = data.get('ths_industries')
    if ths_industries is not None and not ths_industries.empty:
        for _, row in ths_industries.iterrows():
            pct = float(row.get('涨跌幅', 0))
            amt = float(row.get('成交额', 0))
            amt_yi = amt / 1e8 if amt > 1e10 else amt / 1e8  # 统一为亿
            # 净流入字段可能不存在（旧数据兼容）
            net_inflow = float(row.get('净流入', 0))
            up_count = int(row.get('上涨家数', 0))
            down_count = int(row.get('下跌家数', 0))
            lead_name = str(row.get('领涨股名称', ''))
            lead_pct = float(row.get('领涨股涨幅', 0))

            all_boards.append({
                '板块名称': str(row.get('板块名称', '')),
                '板块类型': '行业',
                '涨跌幅': pct,
                '成交额(亿)': round(amt_yi, 1),
                '净流入(亿)': round(net_inflow, 2),
                '上涨家数': up_count,
                '下跌家数': down_count,
                '领涨股名称': lead_name if lead_name and lead_name != 'nan' else '',
                '领涨股涨幅': lead_pct,
            })

    # 同花顺概念板块
    ths_concepts = data.get('ths_concepts')
    if ths_concepts is not None and not ths_concepts.empty:
        for _, row in ths_concepts.iterrows():
            pct = float(row.get('涨跌幅', 0))
            amt = float(row.get('成交额', 0))
            amt_yi = amt / 1e8
            net_inflow = float(row.get('净流入', 0))
            up_count = int(row.get('上涨家数', 0))
            down_count = int(row.get('下跌家数', 0))

            all_boards.append({
                '板块名称': str(row.get('板块名称', '')),
                '板块类型': '概念',
                '涨跌幅': pct,
                '成交额(亿)': round(amt_yi, 1),
                '净流入(亿)': round(net_inflow, 2),
                '上涨家数': up_count,
                '下跌家数': down_count,
                '领涨股名称': '',
                '领涨股涨幅': 0,
            })

    if not all_boards:
        return result

    # 按热度排序: 涨跌幅*0.4 + 成交额归一化*0.2 + 净流入归一化*0.2 + 涨跌比*0.2
    df = pd.DataFrame(all_boards)
    pct_norm = (df['涨跌幅'] - df['涨跌幅'].min()) / max(1, df['涨跌幅'].max() - df['涨跌幅'].min()) * 100
    amt_norm = (df['成交额(亿)'] - df['成交额(亿)'].min()) / max(1, df['成交额(亿)'].max() - df['成交额(亿)'].min()) * 100
    net_norm = (df['净流入(亿)'] - df['净流入(亿)'].min()) / max(1, df['净流入(亿)'].max() - df['净流入(亿)'].min()) * 100
    total_ud = df['上涨家数'] + df['下跌家数']
    ratio_norm = (df['上涨家数'] / total_ud.clip(lower=1) * 100).clip(0, 100)
    df['热度评分'] = (pct_norm * 0.4 + amt_norm * 0.2 + net_norm * 0.2 + ratio_norm * 0.2).round(1)
    df = df.sort_values('热度评分', ascending=False).reset_index(drop=True)

    # 取前6个热点板块
    for _, row in df.head(6).iterrows():
        sector_name = row['板块名称']
        sector_type = row['板块类型']
        pct = row['涨跌幅']
        amt_yi = row['成交额(亿)']
        net_inflow = row['净流入(亿)']
        up_count = row['上涨家数']
        down_count = row['下跌家数']
        lead_name = row['领涨股名称']
        lead_pct = row['领涨股涨幅']

        # 热度评级
        rating = calc_hot_rating(pct, amt_yi, net_inflow, up_count, down_count)

        # 匹配板块内龙头股
        sector_leaders = _match_sector_leaders(
            sector_name, sector_type, zt_df, leader_list
        )

        # 为龙头股生成操作建议
        leader_stages = []
        for sl in sector_leaders:
            action = suggest_leader_action(
                sl['龙头阶段'], sl['连板高度'],
                sl['封单强度'], emotion_cycle
            )
            sl['操作建议'] = action['操作']
            sl['建议理由'] = action['理由']
            leader_stages.append(sl['龙头阶段'])

        # 板块操作建议
        sector_action = suggest_sector_action(
            pct, net_inflow, up_count, down_count,
            leader_stages, emotion_cycle
        )

        result['热点板块'].append({
            '板块名称': sector_name,
            '板块类型': sector_type,
            '涨跌幅': pct,
            '成交额(亿)': amt_yi,
            '净流入(亿)': net_inflow,
            '上涨家数': up_count,
            '下跌家数': down_count,
            '热度评级': rating,
            '领涨股名称': lead_name,
            '领涨股涨幅': lead_pct,
            '板块龙头': sector_leaders,
            '板块建议': sector_action,
        })

    return result


if __name__ == '__main__':
    from data_fetch import fetch_all_data
    from emotion import analyze_emotion
    from leader import analyze_leaders

    print("=" * 60)
    print("测试热点板块分析模块")
    print("=" * 60)
    data = fetch_all_data()
    emotion_data = analyze_emotion(data)
    leader_data = analyze_leaders(data)
    result = analyze_hot_sectors(data, emotion_data, leader_data)

    for s in result['热点板块']:
        print(f"\n{s['热度评级']} {s['板块名称']} [{s['板块类型']}]  "
              f"+{s['涨跌幅']}%  成交{s['成交额(亿)']}亿  "
              f"净流入{s['净流入(亿)']}亿  涨{s['上涨家数']}/跌{s['下跌家数']}")
        if s['领涨股名称']:
            print(f"  领涨: {s['领涨股名称']} +{s['领涨股涨幅']}%")
        for l in s['板块龙头']:
            print(f"  龙头: {l['名称']}({l['连板高度']}板 {l['龙头阶段']}) "
                  f"→ {l['操作建议']} | {l['建议理由']}")
        print(f"  建议: {s['板块建议']}")
