"""
main.py - 主程序入口
整合所有模块，控制台彩色看板，定时刷新
支持实盘监控和回测两种模式
"""

import os
import sys
import time
import datetime
import argparse
import traceback

# 添加当前目录到路径
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from data_fetch import fetch_all_data
from emotion import analyze_emotion
from main_thread import analyze_main_threads
from leader import analyze_leaders
from suggest import generate_suggestions
from hot_sector import analyze_hot_sectors
from backtest import backtest_emotion_signal, quick_backtest, print_backtest_report


# ============================================================
# 颜色输出
# ============================================================

class Color:
    """ANSI颜色码"""
    RED = '\033[91m'
    GREEN = '\033[92m'
    YELLOW = '\033[93m'
    BLUE = '\033[94m'
    MAGENTA = '\033[95m'
    CYAN = '\033[96m'
    WHITE = '\033[97m'
    BOLD = '\033[1m'
    DIM = '\033[2m'
    RESET = '\033[0m'

    @staticmethod
    def red(text): return f"{Color.RED}{text}{Color.RESET}"
    @staticmethod
    def green(text): return f"{Color.GREEN}{text}{Color.RESET}"
    @staticmethod
    def yellow(text): return f"{Color.YELLOW}{text}{Color.RESET}"
    @staticmethod
    def blue(text): return f"{Color.BLUE}{text}{Color.RESET}"
    @staticmethod
    def magenta(text): return f"{Color.MAGENTA}{text}{Color.RESET}"
    @staticmethod
    def cyan(text): return f"{Color.CYAN}{text}{Color.RESET}"
    @staticmethod
    def bold(text): return f"{Color.BOLD}{text}{Color.RESET}"
    @staticmethod
    def dim(text): return f"{Color.DIM}{text}{Color.RESET}"


def color_by_value(value: float, thresholds: tuple = (30, 70)) -> str:
    """根据值返回颜色文本"""
    if value < thresholds[0]:
        return Color.red(f"{value}")
    elif value < thresholds[1]:
        return Color.yellow(f"{value}")
    else:
        return Color.green(f"{value}")


def color_risk(risk: str) -> str:
    """风险等级着色"""
    if risk == "高":
        return Color.red("高")
    elif risk == "中":
        return Color.yellow("中")
    else:
        return Color.green("低")


def color_cycle(cycle: str) -> str:
    """情绪周期着色"""
    color_map = {
        '冰点': Color.red,
        '启动': Color.yellow,
        '发酵': Color.green,
        '高潮': Color.magenta,
        '分歧': Color.yellow,
        '退潮': Color.red,
    }
    fn = color_map.get(cycle, Color.WHITE)
    return fn(cycle)


# ============================================================
# 控制台看板
# ============================================================

def clear_screen():
    """清屏"""
    os.system('cls' if os.name == 'nt' else 'clear')


def print_dashboard(emotion_data: dict, thread_data: dict,
                    leader_data: dict, suggestions: dict,
                    refresh_interval: int = 30,
                    ths_concepts_df=None, ths_industries_df=None,
                    hot_sector_data=None):
    """打印控制台看板"""

    now = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    print(Color.bold(Color.cyan("=" * 70)))
    print(Color.bold(Color.cyan("        A股板块情绪监控 · 龙头股分析 · 操作建议")))
    print(Color.bold(Color.cyan("=" * 70)))
    print(f"  更新时间: {Color.bold(now)} | 刷新间隔: {refresh_interval}s")
    print()

    # ---- 一、大盘情绪 ----
    temp = emotion_data.get('情绪温度', 0)
    cycle = emotion_data.get('情绪周期', '未知')
    risk = emotion_data.get('风险等级', '中')
    profit = emotion_data.get('赚钱效应', 0)
    zb_rate = emotion_data.get('炸板率', 0)
    zt_count = emotion_data.get('涨停数', 0)
    dt_count = emotion_data.get('跌停数', 0)
    board_height = emotion_data.get('连板高度', 0)
    up_count = emotion_data.get('上涨家数', 0)
    down_count = emotion_data.get('下跌家数', 0)

    print(Color.bold("  ┌─ 大盘情绪 ─────────────────────────────────────────┐"))
    print(f"  │ 情绪温度: {color_by_value(temp)}%   │ 周期: {color_cycle(cycle)}   │ 风险: {color_risk(risk)}")
    print(f"  │ 赚钱效应: {color_by_value(profit, (-20, 20))}   │ 炸板率: {zb_rate}%")
    print(f"  │ 上涨: {Color.green(str(up_count))} │ 下跌: {Color.red(str(down_count))} │ 涨停: {Color.green(str(zt_count))} │ 跌停: {Color.red(str(dt_count))} │ 连板高度: {board_height}")
    print(Color.bold("  └────────────────────────────────────────────────────┘"))
    print()

    # ---- 二、市场主线排名 ----
    sector_rank = thread_data.get('板块排名')
    print(Color.bold("  ┌─ 市场主线排名(同花顺+新浪) ──────────────────────────────┐"))
    if sector_rank is not None and not sector_rank.empty:
        # 表头
        print(f"  {'排名':<4} {'板块名称':<10} {'涨跌幅':<8} {'成交额(亿)':<10} {'涨停数':<6} {'连板高':<6} {'强度':<6} {'类型':<8} {'领涨股':<8}")
        print(f"  {'─'*4} {'─'*10} {'─'*8} {'─'*10} {'─'*6} {'─'*6} {'─'*6} {'─'*8} {'─'*8}")
        for i, (_, row) in enumerate(sector_rank.head(8).iterrows()):
            name = str(row.get('板块名称', ''))[:8]
            pct = row.get('涨跌幅', 0)
            try:
                pct_val = float(pct)
            except (ValueError, TypeError):
                pct_val = 0
            pct_str = f"{pct_val:+.2f}%"
            # 成交额
            amt = row.get('成交额', 0)
            try:
                amt_val = float(amt)
            except (ValueError, TypeError):
                amt_val = 0
            amt_str = f"{amt_val/1e8:.1f}"
            zt = int(row.get('涨停数', 0))
            board_h = row.get('连板高度', 0)
            score = row.get('强度评分', 0)
            stype = str(row.get('类型', ''))
            lead = str(row.get('领涨股名称', ''))[:6]

            # 着色
            pct_display = Color.green(pct_str) if pct_val > 0 else (Color.red(pct_str) if pct_val < 0 else pct_str)
            score_display = color_by_value(score)
            type_color = Color.magenta if stype == '主线' else (Color.cyan if stype == '支线' else Color.dim)
            type_display = type_color(stype)

            print(f"  {i+1:<4} {name:<10} {pct_display:<16} {amt_str:<10} {zt:<6} {board_h:<6} {score_display:<10} {type_display:<12} {lead}")
    else:
        print("  暂无板块数据")
    print(Color.bold("  └────────────────────────────────────────────────────┘"))
    print()

    # ---- 二点五、同花顺重点概念板块 ----
    print(Color.bold("  ┌─ 同花顺概念板块 ──────────────────────────────────────┐"))
    if ths_concepts_df is not None and not ths_concepts_df.empty:
        ths_sorted = ths_concepts_df.sort_values('涨跌幅', ascending=False).reset_index(drop=True)
        print(f"  {'板块名称':<16} {'涨跌幅':<10} {'成交额(亿)':<12} {'指数':<10}")
        print(f"  {'─'*16} {'─'*10} {'─'*12} {'─'*10}")
        for _, row in ths_sorted.iterrows():
            name = str(row.get('板块名称', ''))[:14]
            pct = row.get('涨跌幅', 0)
            try:
                pct_val = float(pct)
            except (ValueError, TypeError):
                pct_val = 0
            pct_str = f"{pct_val:+.2f}%"
            amt = row.get('成交额', 0)
            try:
                amt_val = float(amt)
                if amt_val != amt_val:  # NaN check
                    amt_val = 0
            except (ValueError, TypeError):
                amt_val = 0
            amt_str = f"{amt_val/1e8:.1f}" if amt_val > 0 else "-"
            idx_val = row.get('收盘指数', 0)
            idx_str = f"{float(idx_val):.2f}" if idx_val else "-"

            pct_display = Color.green(pct_str) if pct_val > 0 else (Color.red(pct_str) if pct_val < 0 else pct_str)
            print(f"  {name:<16} {pct_display:<18} {amt_str:<12} {idx_str}")
    else:
        print("  暂无同花顺概念数据")
    print(Color.bold("  └────────────────────────────────────────────────────┘"))
    print()

    # ---- 二点六、同花顺重点行业板块 ----
    print(Color.bold("  ┌─ 同花顺行业板块 ──────────────────────────────────────┐"))
    if ths_industries_df is not None and not ths_industries_df.empty:
        ind_sorted = ths_industries_df.sort_values('涨跌幅', ascending=False).reset_index(drop=True)
        print(f"  {'板块名称':<14} {'涨跌幅':<10} {'成交额(亿)':<12} {'指数':<10}")
        print(f"  {'─'*14} {'─'*10} {'─'*12} {'─'*10}")
        for _, row in ind_sorted.iterrows():
            name = str(row.get('板块名称', ''))[:12]
            pct = row.get('涨跌幅', 0)
            try:
                pct_val = float(pct)
            except (ValueError, TypeError):
                pct_val = 0
            pct_str = f"{pct_val:+.2f}%"
            amt = row.get('成交额', 0)
            try:
                amt_val = float(amt)
                if amt_val != amt_val:  # NaN check
                    amt_val = 0
            except (ValueError, TypeError):
                amt_val = 0
            amt_str = f"{amt_val/1e8:.1f}" if amt_val > 0 else "-"
            idx_val = row.get('收盘指数', 0)
            idx_str = f"{float(idx_val):.2f}" if idx_val else "-"

            pct_display = Color.green(pct_str) if pct_val > 0 else (Color.red(pct_str) if pct_val < 0 else pct_str)
            print(f"  {name:<14} {pct_display:<18} {amt_str:<12} {idx_str}")
    else:
        print("  暂无同花顺行业数据")
    print(Color.bold("  └────────────────────────────────────────────────────┘"))
    print()

    # ---- 二点七、当日热点板块分析 ----
    print(Color.bold("  ┌─ 当日热点板块 ────────────────────────────────────────┐"))
    hot_list = hot_sector_data.get('热点板块', []) if hot_sector_data else []
    if hot_list:
        for s in hot_list:
            name = str(s['板块名称'])[:10]
            stype = str(s['板块类型'])
            pct = s['涨跌幅']
            try:
                pct_val = float(pct)
            except (ValueError, TypeError):
                pct_val = 0
            pct_str = f"{pct_val:+.2f}%"
            pct_display = Color.green(pct_str) if pct_val > 0 else (Color.red(pct_str) if pct_val < 0 else pct_str)
            amt = s.get('成交额(亿)', 0)
            try:
                amt_v = float(amt)
            except (ValueError, TypeError):
                amt_v = 0
            net = s.get('净流入(亿)', 0)
            try:
                net_v = float(net)
            except (ValueError, TypeError):
                net_v = 0
            net_display = Color.green(f"+{net_v:.1f}亿") if net_v > 0 else (Color.red(f"{net_v:.1f}亿") if net_v < 0 else f"{net_v:.1f}亿")
            up_c = s.get('上涨家数', 0)
            dn_c = s.get('下跌家数', 0)
            rating = s.get('热度评级', '')
            type_color = Color.magenta if stype == '行业' else Color.cyan
            type_display = type_color(f"[{stype}]")

            print(f"  {rating} {name} {type_display}  {pct_display}  "
                  f"成交{amt_v:.0f}亿  净流入{net_display}  "
                  f"涨{Color.green(str(up_c))}/跌{Color.red(str(dn_c))}")

            # 领涨股
            lead_name = s.get('领涨股名称', '')
            lead_pct = s.get('领涨股涨幅', 0)
            if lead_name and lead_name != 'nan':
                try:
                    lp = float(lead_pct)
                except (ValueError, TypeError):
                    lp = 0
                lp_str = f"+{lp:.2f}%" if lp > 0 else f"{lp:.2f}%"
                lp_display = Color.green(lp_str) if lp > 0 else Color.red(lp_str)
                print(f"    领涨: {lead_name} {lp_display}")

            # 板块内龙头股+操作建议
            for l in s.get('板块龙头', []):
                l_name = str(l.get('名称', ''))[:6]
                board_h = l.get('连板高度', 1)
                stage = str(l.get('龙头阶段', ''))
                action = str(l.get('操作建议', ''))
                action_color = {
                    '打板': Color.green, '半路': Color.yellow,
                    '低吸': Color.cyan, '观望': Color.dim,
                }.get(action, str)
                stage_color_map = {
                    '启动': Color.green, '加速': Color.green,
                    '分歧': Color.yellow, '反包': Color.cyan,
                    '见顶': Color.red,
                }
                stage_display = stage_color_map.get(stage, str)(stage)
                board_display = Color.red(str(board_h)) if board_h >= 5 else (Color.magenta(str(board_h)) if board_h >= 3 else str(board_h))
                print(f"    龙头: {l_name}({board_display}板 {stage_display}) "
                      f"→ {action_color(action)}")

            # 板块建议
            suggestion = s.get('板块建议', '')
            print(f"    {Color.bold('建议')}: {Color.cyan(suggestion)}")
    else:
        print("  暂无热点板块数据")
    print(Color.bold("  └────────────────────────────────────────────────────┘"))
    print()

    # ---- 三、龙头股列表 ----
    leaders = leader_data.get('龙头列表', [])
    print(Color.bold("  ┌─ 龙头股列表 ────────────────────────────────────────┐"))
    if leaders:
        print(f"  {'名称':<8} {'代码':<8} {'连板':<4} {'龙位':<6} {'封单强度':<8} {'阶段':<6} {'概念':<10}")
        print(f"  {'─'*8} {'─'*8} {'─'*4} {'─'*6} {'─'*8} {'─'*6} {'─'*10}")
        for l in leaders[:10]:
            name = str(l.get('名称', ''))[:6]
            code = str(l.get('代码', ''))
            board = l.get('连板高度', 1)
            leader_type = str(l.get('龙位', ''))
            seal = l.get('封单强度', 0)
            stage = str(l.get('龙头阶段', ''))
            concept = str(l.get('所属概念', ''))[:8]

            # 着色
            board_display = Color.red(str(board)) if board >= 5 else (Color.magenta(str(board)) if board >= 3 else str(board))
            type_display_map = {
                '总龙头': Color.red, '空间龙': Color.magenta,
                '先锋龙': Color.green, '补涨龙': Color.cyan,
                '板块龙': Color.yellow, '中位股': Color.dim,
            }
            type_fn = type_display_map.get(leader_type)
            type_display = type_fn(leader_type) if type_fn else leader_type
            stage_display_map = {
                '启动': Color.green, '加速': Color.green,
                '分歧': Color.yellow, '反包': Color.cyan,
                '见顶': Color.red,
            }
            stage_fn = stage_display_map.get(stage)
            stage_display = stage_fn(stage) if stage_fn else stage

            print(f"  {name:<8} {code:<8} {board_display:<10} {type_display:<14} {color_by_value(seal):<14} {stage_display:<12} {concept}")
    else:
        print("  暂无龙头数据")
    print(Color.bold("  └────────────────────────────────────────────────────┘"))
    print()

    # ---- 四、操作建议 ----
    print(Color.bold("  ┌─ 今日操作建议 ──────────────────────────────────────┐"))
    print(f"  │ 仓位建议: {Color.bold(Color.yellow(suggestions.get('仓位建议', '')))}")
    print(f"  │ 策略方向: {Color.bold(Color.cyan(suggestions.get('策略方向', '')))}")

    print(f"  │ 风险提示:")
    for r in suggestions.get('风险提示', []):
        print(f"  │   {r}")

    print(f"  │ 关注标的:")
    for f in suggestions.get('关注标的', []):
        print(f"  │   {f}")

    stop = suggestions.get('止损止盈', {})
    print(f"  │ 止损参考: {stop.get('止损', '')}")
    print(f"  │ 止盈参考: {stop.get('止盈', '')}")
    print(Color.bold("  └────────────────────────────────────────────────────┘"))

    # ---- 信号提示 ----
    if leader_data.get('高位退潮风险'):
        print(Color.red("  ⚠ 高位退潮风险！龙头见顶信号明显，注意控制仓位！"))
    if leader_data.get('冰点反转信号'):
        print(Color.green("  💡 冰点反转信号！市场极度低迷，关注新题材启动！"))
    if thread_data.get('主线切换信号'):
        print(Color.yellow("  ⚠ 主线切换信号！当前主线减弱，关注新主线！"))

    print()
    print(Color.dim(f"  按 Ctrl+C 退出 | 下次刷新: {refresh_interval}s后"))
    print(Color.cyan("=" * 70))


# ============================================================
# 实盘监控循环
# ============================================================

def run_live_monitor(interval: int = 30):
    """实盘监控主循环"""
    print(Color.bold(Color.cyan("\n  A股板块情绪监控系统 - 启动中...\n")))

    while True:
        try:
            # 采集数据
            data = fetch_all_data()

            # 分析
            emotion_data = analyze_emotion(data)
            thread_data = analyze_main_threads(data, emotion_data)
            leader_data = analyze_leaders(data)
            suggestions = generate_suggestions(emotion_data, thread_data, leader_data)
            hot_sector_data = analyze_hot_sectors(data, emotion_data, leader_data)

            # 显示看板
            clear_screen()
            print_dashboard(emotion_data, thread_data, leader_data, suggestions, interval,
                            ths_concepts_df=data.get('ths_concepts'),
                            ths_industries_df=data.get('ths_industries'),
                            hot_sector_data=hot_sector_data)

            # 等待刷新
            time.sleep(interval)

        except KeyboardInterrupt:
            print(Color.yellow("\n\n  程序已退出"))
            break
        except Exception as e:
            print(Color.red(f"\n  [错误] {e}"))
            print(Color.dim(f"  {traceback.format_exc()}"))
            print(Color.yellow(f"  等待 {interval}s 后重试..."))
            time.sleep(interval)


# ============================================================
# 单次快照模式
# ============================================================

def run_snapshot():
    """单次快照模式：采集一次数据并显示"""
    print(Color.bold(Color.cyan("\n  A股板块情绪监控 - 单次快照模式\n")))

    data = fetch_all_data()
    emotion_data = analyze_emotion(data)
    thread_data = analyze_main_threads(data, emotion_data)
    leader_data = analyze_leaders(data)
    suggestions = generate_suggestions(emotion_data, thread_data, leader_data)
    hot_sector_data = analyze_hot_sectors(data, emotion_data, leader_data)

    print_dashboard(emotion_data, thread_data, leader_data, suggestions, 0,
                    ths_concepts_df=data.get('ths_concepts'),
                    ths_industries_df=data.get('ths_industries'),
                    hot_sector_data=hot_sector_data)
    print()


# ============================================================
# 主入口
# ============================================================

def main():
    parser = argparse.ArgumentParser(
        description='A股板块情绪监控 + 龙头股分析 + 操作建议'
    )
    parser.add_argument('mode', nargs='?', default='live',
                        choices=['live', 'snapshot', 'backtest', 'quickbacktest'],
                        help='运行模式: live(实盘监控), snapshot(单次快照), backtest(实盘数据回测), quickbacktest(快速模拟回测)')
    parser.add_argument('--interval', '-i', type=int, default=30,
                        help='实盘刷新间隔(秒), 默认30')
    parser.add_argument('--start', '-s', type=str, default='20250101',
                        help='回测起始日期(YYYYMMDD), 默认20250101')
    parser.add_argument('--end', '-e', type=str, default='20250331',
                        help='回测结束日期(YYYYMMDD), 默认20250331')
    parser.add_argument('--capital', '-c', type=float, default=100000.0,
                        help='回测初始资金, 默认100000')
    parser.add_argument('--token', '-t', type=str, default=None,
                        help='Tushare Token(历史数据回测需要), 也可通过TUSHARE_TOKEN环境变量设置')

    args = parser.parse_args()

    if args.mode == 'live':
        run_live_monitor(args.interval)
    elif args.mode == 'snapshot':
        run_snapshot()
    elif args.mode == 'backtest':
        from data_fetch import init_tushare
        if not init_tushare(args.token):
            print(Color.red("\n  [错误] Tushare Token 未配置，无法进行历史数据回测"))
            print(Color.yellow("  请通过以下方式之一提供 Token:"))
            print(Color.yellow("    1. 命令行参数: python3 main.py backtest --token YOUR_TOKEN"))
            print(Color.yellow("    2. 环境变量:   export TUSHARE_TOKEN=YOUR_TOKEN"))
            print(Color.yellow("    3. 交互输入:   运行时不带 --token，会提示输入"))
            sys.exit(1)
        result = backtest_emotion_signal(args.start, args.end, args.capital)
        if result:
            print_backtest_report(result)
    elif args.mode == 'quickbacktest':
        result = quick_backtest(args.start, args.end, args.capital)
        if result:
            print_backtest_report(result)


if __name__ == '__main__':
    main()
