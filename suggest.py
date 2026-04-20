"""
suggest.py - 智能操作建议模块
基于情绪温度 + 连板高度 + 炸板率 + 主线强度综合判断
给出仓位建议、策略方向、风险提示、关注标的
"""

from typing import Dict, List, Optional


# ============================================================
# 仓位建议
# ============================================================

def suggest_position(temperature: float, emotion_cycle: str,
                     risk_level: str, max_board_height: int) -> str:
    """
    仓位建议: 空仓/轻仓(2成)/半仓(5成)/重仓(8成)

    规则:
    - 冰点期: 空仓或轻仓（等待反转信号）
    - 启动期: 轻仓试探
    - 发酵期: 半仓至重仓
    - 高潮期: 重仓但注意减仓信号
    - 分歧期: 半仓以下
    - 退潮期: 空仓或轻仓
    """
    # 高风险无论周期都空仓或轻仓
    if risk_level == "高":
        if temperature < 20:
            return "空仓"  # 冰点恐慌
        else:
            return "轻仓(2成)"  # 高位退潮

    # 按情绪周期判断
    if emotion_cycle == "冰点":
        return "空仓"
    elif emotion_cycle == "启动":
        if temperature < 20:
            return "轻仓(2成)"
        else:
            return "轻仓(2成)"
    elif emotion_cycle == "发酵":
        if temperature > 50 and max_board_height >= 3:
            return "半仓(5成)"
        else:
            return "轻仓(2成)"
    elif emotion_cycle == "高潮":
        if temperature > 85 and max_board_height >= 7:
            return "半仓(5成)"  # 高潮注意减仓
        else:
            return "重仓(8成)"
    elif emotion_cycle == "分歧":
        if temperature > 60:
            return "半仓(5成)"
        else:
            return "轻仓(2成)"
    elif emotion_cycle == "退潮":
        return "空仓"
    else:
        return "轻仓(2成)"


# ============================================================
# 策略方向
# ============================================================

def suggest_strategy(emotion_cycle: str, temperature: float,
                     zb_rate: float, max_board_height: int,
                     main_thread_score: float) -> str:
    """
    策略方向: 打板/低吸/半路/观望

    规则:
    - 启动期+主线明确: 半路（龙头确认中）
    - 发酵期+情绪好: 打板（追龙头）
    - 高潮期: 打板减仓，只做最强
    - 分歧期: 低吸（龙头低吸反包）
    - 退潮/冰点: 观望
    """
    if emotion_cycle == "冰点":
        return "观望"
    elif emotion_cycle == "启动":
        if main_thread_score > 60:
            return "半路"  # 主线刚启动，半路介入
        else:
            return "观望"
    elif emotion_cycle == "发酵":
        if zb_rate < 20 and max_board_height >= 3:
            return "打板"  # 情绪发酵，追板效率最高
        else:
            return "半路"
    elif emotion_cycle == "高潮":
        if max_board_height >= 5 and zb_rate < 15:
            return "打板"  # 只打最核心
        else:
            return "半路"  # 开始谨慎
    elif emotion_cycle == "分歧":
        if temperature > 55 and max_board_height >= 4:
            return "低吸"  # 龙头分歧低吸
        else:
            return "观望"
    elif emotion_cycle == "退潮":
        return "观望"
    else:
        return "观望"


# ============================================================
# 风险提示
# ============================================================

def generate_risk_warnings(temperature: float, emotion_cycle: str,
                           risk_level: str, zb_rate: float,
                           max_board_height: int,
                           high_retreat_risk: bool,
                           freezing_reversal: bool,
                           main_thread_switch: bool) -> List[str]:
    """生成风险提示列表"""
    warnings = []

    # 高位退潮风险
    if high_retreat_risk:
        warnings.append("⚠ 高位退潮风险：龙头见顶信号明显，注意减仓止损")

    # 冰点反转信号
    if freezing_reversal:
        warnings.append("💡 冰点反转信号：市场极度低迷，关注新题材启动机会")

    # 主线切换信号
    if main_thread_switch:
        warnings.append("⚠ 主线切换信号：当前主线减弱，关注新主线诞生")

    # 炸板率预警
    if zb_rate > 30:
        warnings.append(f"⚠ 炸板率过高({zb_rate}%)：打板风险极大，建议回避")
    elif zb_rate > 20:
        warnings.append(f"⚠ 炸板率偏高({zb_rate}%)：打板需谨慎，选择核心标的")

    # 高温预警
    if temperature > 85:
        warnings.append("⚠ 情绪过热：连板高度过高，随时可能分歧退潮")

    # 低温预警
    if temperature < 15:
        warnings.append("⚠ 情绪冰点：市场极度低迷，不建议重仓操作")

    # 连板高度过高
    if max_board_height >= 8:
        warnings.append(f"⚠ 连板高度达{max_board_height}板：高位股风险极大，回避追高")

    # 默认提示
    if not warnings:
        if risk_level == "低":
            warnings.append("✓ 市场情绪健康，可按策略操作")
        else:
            warnings.append("注意控制仓位，严格止损")

    return warnings


# ============================================================
# 关注标的推荐
# ============================================================

def suggest_focus_stocks(leader_list: List[Dict],
                         emotion_cycle: str,
                         strategy: str,
                         main_thread: str = '') -> List[str]:
    """
    推荐关注标的

    根据策略方向和龙头类型，推荐关注标的
    """
    focus = []

    if not leader_list:
        return ["暂无推荐"]

    if strategy == "打板":
        # 打板关注：总龙头、空间龙、先锋龙
        for l in leader_list:
            if l['龙位'] in ['总龙头', '空间龙', '先锋龙'] and l['龙头阶段'] in ['启动', '加速']:
                focus.append(f"{l['名称']}({l['代码']}) [{l['龙位']}/{l['连板高度']}板]")

    elif strategy == "低吸":
        # 低吸关注：总龙头分歧、反包股
        for l in leader_list:
            if l['龙位'] in ['总龙头', '空间龙'] and l['龙头阶段'] in ['分歧', '反包']:
                focus.append(f"{l['名称']}({l['代码']}) [{l['龙头阶段']}/低吸]")

    elif strategy == "半路":
        # 半路关注：先锋龙、补涨龙启动中
        for l in leader_list:
            if l['龙位'] in ['先锋龙', '补涨龙'] and l['龙头阶段'] in ['启动', '加速']:
                focus.append(f"{l['名称']}({l['代码']}) [{l['龙位']}/半路]")

    elif strategy == "观望":
        return ["建议观望，等待明确信号"]

    # 如果没找到合适的，取前3
    if not focus and leader_list:
        for l in leader_list[:3]:
            focus.append(f"{l['名称']}({l['代码']}) [{l['龙位']}/{l['连板高度']}板]")

    return focus[:5]  # 最多5个


# ============================================================
# 止损止盈参考
# ============================================================

def suggest_stop_levels(emotion_cycle: str, strategy: str,
                        max_board_height: int) -> Dict:
    """给出止损止盈参考"""
    if strategy == "打板":
        return {
            '止损': '-3% ~ -5%（打板次日不封板即走）',
            '止盈': '连板股持有至开板，非连板5%~10%',
        }
    elif strategy == "低吸":
        return {
            '止损': '-5% ~ -8%（低吸给更多空间）',
            '止盈': '反包涨停可持有，冲高回落即走',
        }
    elif strategy == "半路":
        return {
            '止损': '-3% ~ -5%',
            '止盈': '涨停持有，不封板冲高减半',
        }
    else:  # 观望
        return {
            '止损': '不操作',
            '止盈': '不操作',
        }


# ============================================================
# 综合操作建议
# ============================================================

def generate_suggestions(emotion_data: Dict, thread_data: Dict,
                         leader_data: Dict) -> Dict:
    """
    生成完整操作建议

    输入: emotion.analyze_emotion(), main_thread.analyze_main_threads(), leader.analyze_leaders() 的结果
    """
    temperature = emotion_data.get('情绪温度', 50)
    emotion_cycle = emotion_data.get('情绪周期', '未知')
    risk_level = emotion_data.get('风险等级', '中')
    zb_rate = emotion_data.get('炸板率', 0)
    max_board_height = emotion_data.get('连板高度', 0) or leader_data.get('最高连板', 0)

    main_thread_score = thread_data.get('主线强度', 0)
    main_thread_name = thread_data.get('当前主线', '')
    main_thread_switch = thread_data.get('主线切换信号', False)

    high_retreat_risk = leader_data.get('高位退潮风险', False)
    freezing_reversal = leader_data.get('冰点反转信号', False)
    leader_list = leader_data.get('龙头列表', [])

    # 仓位
    position = suggest_position(temperature, emotion_cycle, risk_level, max_board_height)

    # 策略
    strategy = suggest_strategy(emotion_cycle, temperature, zb_rate,
                                max_board_height, main_thread_score)

    # 风险提示
    risks = generate_risk_warnings(
        temperature, emotion_cycle, risk_level, zb_rate,
        max_board_height, high_retreat_risk, freezing_reversal,
        main_thread_switch
    )

    # 关注标的
    focus = suggest_focus_stocks(leader_list, emotion_cycle, strategy, main_thread_name)

    # 止损止盈
    stop_levels = suggest_stop_levels(emotion_cycle, strategy, max_board_height)

    return {
        '仓位建议': position,
        '策略方向': strategy,
        '风险提示': risks,
        '关注标的': focus,
        '止损止盈': stop_levels,
    }


if __name__ == '__main__':
    from data_fetch import fetch_all_data
    from emotion import analyze_emotion
    from main_thread import analyze_main_threads
    from leader import analyze_leaders

    print("=" * 60)
    print("测试操作建议模块")
    print("=" * 60)

    data = fetch_all_data()
    emotion_data = analyze_emotion(data)
    thread_data = analyze_main_threads(data, emotion_data)
    leader_data = analyze_leaders(data)
    suggestions = generate_suggestions(emotion_data, thread_data, leader_data)

    print(f"\n仓位建议: {suggestions['仓位建议']}")
    print(f"策略方向: {suggestions['策略方向']}")
    print(f"\n风险提示:")
    for r in suggestions['风险提示']:
        print(f"  {r}")
    print(f"\n关注标的:")
    for f in suggestions['关注标的']:
        print(f"  {f}")
    print(f"\n止损止盈:")
    for k, v in suggestions['止损止盈'].items():
        print(f"  {k}: {v}")
