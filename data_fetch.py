"""
data_fetch.py - A股数据抓取模块

三层架构:
  第一层: 实时数据层 (AKShare + Sina HTTP)  ← 实盘监控用
    - 涨停/跌停/连板/炸板/次新涨停池 (东方财富)
    - 大盘指数 (新浪)
    - 全市场行情 (新浪)
    - 板块实时行情 (新浪HTTP)

  第二层: 历史数据层 (Tushare)  ← 回测专用
    - 个股历史日K线 (pro.daily)
    - 指数历史日K线 (pro.index_daily)
    - 涨停池历史   (pro.limit_list)
    - 交易日历     (pro.trade_cal)
    - 全部需要 Tushare Token

  策略分析层 (pandas + numpy) 见 emotion/main_thread/leader/suggest 模块
"""

import os
import re
import akshare as ak
import pandas as pd
import numpy as np
import requests
import json
import time
import datetime
from typing import Optional, Dict, List
from bs4 import BeautifulSoup

# ============================================================
# Tushare Token 管理（回测模式必需）
# ============================================================

# Tushare 可选导入
try:
    import tushare as ts
    _TS_AVAILABLE = True
except ImportError:
    _TS_AVAILABLE = False

_TS_TOKEN = None


def init_tushare(token: str = None) -> bool:
    """
    初始化 Tushare 数据源（回测模式必需）

    Token 来源（按优先级）:
      1. 显式传入 token 参数
      2. 环境变量 TUSHARE_TOKEN
      3. 配置文件 .tushare_token

    返回: 是否初始化成功
    """
    global _TS_TOKEN, _TS_AVAILABLE

    if not _TS_AVAILABLE:
        try:
            import tushare as ts
            _TS_AVAILABLE = True
        except ImportError:
            print("[Tushare] tushare 未安装，请运行: pip install tushare")
            return False

    resolved = token or os.environ.get('TUSHARE_TOKEN') or _read_token_file()
    if not resolved:
        print("[Tushare] 缺少 Token，请通过以下方式之一设置:")
        print("  1. init_tushare('your_token')")
        print("  2. 环境变量: export TUSHARE_TOKEN=your_token")
        print("  3. 配置文件: echo your_token > .tushare_token")
        print("  注册地址: https://tushare.pro/register")
        return False

    _TS_TOKEN = resolved
    ts.set_token(resolved)
    try:
        pro = ts.pro_api()
        pro.trade_cal(exchange='SSE', start_date='20260101', end_date='20260101')
        print("[Tushare] Token 验证成功")
        return True
    except Exception as e:
        print(f"[Tushare] Token 验证失败: {e}")
        _TS_TOKEN = None
        return False


def _read_token_file() -> Optional[str]:
    """从 .tushare_token 文件读取 token"""
    token_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), '.tushare_token')
    if os.path.exists(token_path):
        with open(token_path) as f:
            return f.read().strip()
    return None


def require_tushare() -> bool:
    """检查 Tushare 是否已初始化，未初始化则引导用户设置"""
    if _TS_AVAILABLE and _TS_TOKEN:
        return True
    print("[Tushare] 回测模式需要 Tushare Token，请先调用 init_tushare()")
    return False


def set_tushare_token(token: str):
    """设置 Tushare API Token（兼容旧接口，建议使用 init_tushare）"""
    init_tushare(token)


# ============================================================
# 过滤辅助函数
# ============================================================

def is_excluded(code: str, name: str) -> bool:
    """判断是否为ST、退市、停牌等应排除的股票"""
    if not isinstance(name, str):
        return True
    if 'ST' in name or 'st' in name or '*ST' in name:
        return True
    if '退' in name:
        return True
    return False


def filter_df(df: pd.DataFrame, code_col: str = '代码', name_col: str = '名称') -> pd.DataFrame:
    """过滤掉ST、退市等股票"""
    if df is None or df.empty:
        return df
    mask = df.apply(
        lambda row: not is_excluded(
            str(row.get(code_col, '')),
            str(row.get(name_col, ''))
        ), axis=1
    )
    return df[mask].reset_index(drop=True)


def _latest_trading_date() -> str:
    """推算最近的交易日日期字符串（跳过周末，返回YYYYMMDD）"""
    now = datetime.datetime.now()
    # 如果是周末，回退到周五
    if now.weekday() == 5:  # 周六
        now -= datetime.timedelta(days=1)
    elif now.weekday() == 6:  # 周日
        now -= datetime.timedelta(days=2)
    # 如果是盘中/盘后用当天，盘前用前一个交易日
    if now.hour < 9 and now.weekday() == 0:
        now -= datetime.timedelta(days=3)  # 周一早间回退到上周五
    elif now.hour < 9:
        now -= datetime.timedelta(days=1)
    return now.strftime('%Y%m%d')


def _try_date_with_fallback(fn, date_str: str = None, max_retry: int = 5) -> Optional[pd.DataFrame]:
    """
    尝试用给定日期调用fn(date=...)，如果返回空DataFrame则回退到前几天
    用于涨停池等接口：当日收盘前可能数据为空
    """
    if date_str is None:
        date_str = _latest_trading_date()

    current = datetime.datetime.strptime(date_str, '%Y%m%d')
    for _ in range(max_retry):
        try:
            df = fn(date=current.strftime('%Y%m%d'))
            if df is not None and not df.empty:
                return df
        except Exception:
            pass
        # 回退一天
        current -= datetime.timedelta(days=1)
        # 跳过周末
        while current.weekday() >= 5:
            current -= datetime.timedelta(days=1)
    return None


# ============================================================
# 大盘指数数据（新浪源）
# ============================================================

def fetch_index_spot() -> Optional[pd.DataFrame]:
    """获取上证、深证、创业板实时指数数据（新浪源）"""
    try:
        df = ak.stock_zh_index_spot_sina()
        if df is None or df.empty:
            return None
        # 筛选主要指数
        major_codes = ['sh000001', 'sz399001', 'sz399006']  # 上证、深证、创业板
        df = df[df['代码'].isin(major_codes)]
        # 统一列名
        col_map = {}
        for col in df.columns:
            if '最新价' in col:
                col_map[col] = '最新价'
            elif '涨跌额' in col:
                col_map[col] = '涨跌额'
            elif '涨跌幅' in col:
                col_map[col] = '涨跌幅'
        df = df.rename(columns=col_map)
        return df
    except Exception as e:
        print(f"[数据抓取] 获取指数数据失败: {e}")
        return None


# ============================================================
# 全市场个股数据（新浪源）
# ============================================================

def fetch_all_stock_spot() -> Optional[pd.DataFrame]:
    """获取全市场A股实时行情（新浪源，约16秒）"""
    try:
        df = ak.stock_zh_a_spot()
        if df is None or df.empty:
            return None
        col_map = {}
        for col in df.columns:
            if '代码' in col:
                col_map[col] = '代码'
            elif '名称' in col:
                col_map[col] = '名称'
            elif '最新价' in col:
                col_map[col] = '最新价'
            elif '涨跌幅' in col:
                col_map[col] = '涨跌幅'
            elif '涨跌额' in col:
                col_map[col] = '涨跌额'
            elif '成交量' in col:
                col_map[col] = '成交量'
            elif '成交额' in col:
                col_map[col] = '成交额'
        df = df.rename(columns=col_map)
        return filter_df(df)
    except Exception as e:
        print(f"[数据抓取] 获取全市场行情失败: {e}")
        return None


# ============================================================
# 涨停跌停数据（东方财富源）
# ============================================================

def fetch_zt_pool(date_str: str = None) -> Optional[pd.DataFrame]:
    """获取涨停股票池（自动回退到最近有数据的交易日）"""
    try:
        df = _try_date_with_fallback(ak.stock_zt_pool_em, date_str)
        if df is not None and not df.empty:
            col_map = {}
            for col in df.columns:
                if '代码' in col:
                    col_map[col] = '代码'
                elif '名称' in col:
                    col_map[col] = '名称'
                elif '涨跌幅' in col:
                    col_map[col] = '涨跌幅'
                elif '封板资金' in col:
                    col_map[col] = '封板资金'
                elif '首次封板时间' in col:
                    col_map[col] = '首次封板时间'
                elif '最后封板时间' in col:
                    col_map[col] = '最后封板时间'
                elif '炸板次数' in col:
                    col_map[col] = '炸板次数'
                elif '连板数' in col:
                    col_map[col] = '连板数'
                elif '所属行业' in col:
                    col_map[col] = '所属行业'
                elif '换手率' in col:
                    col_map[col] = '换手率'
            df = df.rename(columns=col_map)
        return filter_df(df)
    except Exception as e:
        print(f"[数据抓取] 获取涨停池数据失败: {e}")
        return None


def fetch_dt_pool(date_str: str = None) -> Optional[pd.DataFrame]:
    """获取跌停股票池"""
    try:
        df = _try_date_with_fallback(ak.stock_zt_pool_dtgc_em, date_str)
        if df is not None and not df.empty:
            col_map = {}
            for col in df.columns:
                if '代码' in col:
                    col_map[col] = '代码'
                elif '名称' in col:
                    col_map[col] = '名称'
                elif '涨跌幅' in col:
                    col_map[col] = '涨跌幅'
            df = df.rename(columns=col_map)
        return filter_df(df)
    except Exception as e:
        print(f"[数据抓取] 获取跌停池数据失败: {e}")
        return None


def fetch_zt_pool_strong(date_str: str = None) -> Optional[pd.DataFrame]:
    """获取连板股池（强势涨停）"""
    try:
        df = _try_date_with_fallback(ak.stock_zt_pool_strong_em, date_str)
        if df is not None and not df.empty:
            col_map = {}
            for col in df.columns:
                if '代码' in col:
                    col_map[col] = '代码'
                elif '名称' in col:
                    col_map[col] = '名称'
                elif '涨跌幅' in col:
                    col_map[col] = '涨跌幅'
                elif '连板数' in col:
                    col_map[col] = '连板数'
                elif '所属行业' in col:
                    col_map[col] = '所属行业'
            df = df.rename(columns=col_map)
        return filter_df(df)
    except Exception as e:
        print(f"[数据抓取] 获取连板池数据失败: {e}")
        return None


def fetch_zb_pool(date_str: str = None) -> Optional[pd.DataFrame]:
    """获取炸板股票池"""
    try:
        df = _try_date_with_fallback(ak.stock_zt_pool_zbgc_em, date_str)
        if df is not None and not df.empty:
            col_map = {}
            for col in df.columns:
                if '代码' in col:
                    col_map[col] = '代码'
                elif '名称' in col:
                    col_map[col] = '名称'
                elif '涨跌幅' in col:
                    col_map[col] = '涨跌幅'
                elif '炸板次数' in col:
                    col_map[col] = '炸板次数'
            df = df.rename(columns=col_map)
        return filter_df(df)
    except Exception as e:
        print(f"[数据抓取] 获取炸板池数据失败: {e}")
        return None


def fetch_zt_pool_sub_new(date_str: str = None) -> Optional[pd.DataFrame]:
    """获取次新股涨停池"""
    try:
        df = _try_date_with_fallback(ak.stock_zt_pool_sub_new_em, date_str)
        return filter_df(df)
    except Exception as e:
        print(f"[数据抓取] 获取次新涨停池数据失败: {e}")
        return None


def fetch_zt_pool_previous(date_str: str = None) -> Optional[pd.DataFrame]:
    """获取昨日涨停股池（今日表现）"""
    try:
        df = _try_date_with_fallback(ak.stock_zt_pool_previous_em, date_str)
        return filter_df(df)
    except Exception as e:
        print(f"[数据抓取] 获取昨日涨停池数据失败: {e}")
        return None


# ============================================================
# 新浪板块实时数据（概念板块 + 行业板块）
# ============================================================

_SINA_SECTOR_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36',
    'Referer': 'http://finance.sina.com.cn/',
}

def _parse_sina_sectors(raw_text: str) -> pd.DataFrame:
    """
    解析新浪板块数据为DataFrame

    字段: [0]代码, [1]名称, [2]个股数, [3]均价, [4]涨跌额,
          [5]涨跌幅%, [6]成交量, [7]成交额, [8]领涨股代码,
          [9]领涨股涨幅%, [10]领涨股价, [11]领涨股涨跌额, [12]领涨股名称
    """
    start = raw_text.find('{')
    end = raw_text.rfind('}') + 1
    if start < 0 or end <= start:
        return pd.DataFrame()

    obj = json.loads(raw_text[start:end])
    rows = []
    for k, v in obj.items():
        parts = v.split(',')
        if len(parts) < 13:
            continue
        try:
            rows.append({
                '板块代码': parts[0],
                '板块名称': parts[1],
                '个股数': int(parts[2]),
                '均价': float(parts[3]),
                '涨跌额': float(parts[4]),
                '涨跌幅': float(parts[5]),
                '成交量': int(parts[6]),
                '成交额': float(parts[7]),
                '领涨股代码': parts[8],
                '领涨股涨幅': float(parts[9]),
                '领涨股名称': parts[12],
            })
        except (ValueError, IndexError):
            continue

    df = pd.DataFrame(rows)
    if not df.empty:
        df = df.sort_values('涨跌幅', ascending=False).reset_index(drop=True)
    return df


def fetch_concept_sectors_sina() -> Optional[pd.DataFrame]:
    """
    获取概念板块实时行情（新浪源）

    返回字段: 板块名称, 涨跌幅, 成交额, 领涨股名称, 领涨股涨幅, 个股数
    """
    try:
        resp = requests.get(
            'http://vip.stock.finance.sina.com.cn/q/view/newFLJK.php?param=class',
            headers=_SINA_SECTOR_HEADERS,
            timeout=10,
        )
        resp.raise_for_status()
        text = resp.content.decode('gbk', errors='ignore')
        df = _parse_sina_sectors(text)
        if not df.empty:
            print(f"[数据抓取] 新浪概念板块: {len(df)}个")
        return df
    except Exception as e:
        print(f"[数据抓取] 新浪概念板块获取失败: {e}")
        return None


def fetch_industry_sectors_sina() -> Optional[pd.DataFrame]:
    """
    获取行业板块实时行情（新浪源）

    返回字段: 板块名称, 涨跌幅, 成交额, 领涨股名称, 领涨股涨幅, 个股数
    """
    try:
        resp = requests.get(
            'http://vip.stock.finance.sina.com.cn/q/view/newFLJK.php?param=industry',
            headers=_SINA_SECTOR_HEADERS,
            timeout=10,
        )
        resp.raise_for_status()
        text = resp.content.decode('gbk', errors='ignore')
        df = _parse_sina_sectors(text)
        if not df.empty:
            print(f"[数据抓取] 新浪行业板块: {len(df)}个")
        return df
    except Exception as e:
        print(f"[数据抓取] 新浪行业板块获取失败: {e}")
        return None


# ============================================================
# 同花顺重点概念板块 + 行业板块（实时行情，info_ths接口）
# ============================================================

# 同花顺重点关注概念板块
THS_KEY_CONCEPTS = [
    '共封装光学(CPO)', '存储芯片', 'PCB概念', '商业航天', '液冷服务器',
    '东数西算(算力)', '算力租赁', '铜缆高速连接', '数据中心',
    '人工智能', '芯片概念', '第三代半导体', '光刻机', '光刻胶',
    '军工', '军工信息化', '电力物联网', '绿色电力', '储能', '光伏概念',
]

# 同花顺重点关注行业板块
# 注: 行业数据来自同花顺行业列表页(http://q.10jqka.com.cn/thshy/)，每页50条
# 仅包含第1页内的行业，以确保数据可获取
THS_KEY_INDUSTRIES = [
    '半导体', '通信设备', '消费电子', '计算机设备', '光学光电子',
    '军工电子', '电子化学品', '电池', '电网设备', '元件',
    '软件开发', 'IT服务', '通信服务', '小金属', '汽车零部件',
    '汽车整车', '电力', '其他电子', '其他电源设备', '自动化设备',
]

# 板块名称->代码缓存（避免每次重新加载372个概念名单）
_ths_concept_code_map = None
_ths_industry_code_map = None


def _get_ths_concept_code_map() -> dict:
    """获取同花顺概念板块名称->代码映射（带缓存）"""
    global _ths_concept_code_map
    if _ths_concept_code_map is None:
        try:
            df = ak.stock_board_concept_name_ths()
            _ths_concept_code_map = dict(zip(df['name'], df['code']))
        except Exception:
            _ths_concept_code_map = {}
    return _ths_concept_code_map


def _get_ths_industry_code_map() -> dict:
    """获取同花顺行业板块名称->代码映射（从行业列表页抓取，带缓存）"""
    global _ths_industry_code_map
    if _ths_industry_code_map is None:
        _ths_industry_code_map = {}
        try:
            headers = {
                'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36',
            }
            r = requests.get('http://q.10jqka.com.cn/thshy/', headers=headers, timeout=10)
            soup = BeautifulSoup(r.text, features='lxml')
            links = soup.find_all('a', href=re.compile(r'/thshy/.*?/code/(\d+)'))
            for link in links:
                href = link.get('href', '')
                name = link.text.strip()
                match = re.search(r'code/(\d+)', href)
                if match and name:
                    _ths_industry_code_map[name] = match.group(1)
        except Exception:
            pass
    return _ths_industry_code_map


def _fetch_ths_board_realtime(board_type: str, names: list,
                               name_code_map: dict,
                               url_template: str) -> Optional[pd.DataFrame]:
    """
    批量获取同花顺板块实时行情（通过板块详情页抓取）

    使用 info_ths 接口获取实时涨跌幅，与同花顺APP一致。
    board_type: '概念' 或 '行业'
    names: 板块名称列表
    name_code_map: 名称->代码映射
    url_template: 详情页URL模板，用 {code} 占位
    """

    print(f"[数据抓取] 获取同花顺重点{board_type}板块({len(names)}个)...")
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
    }
    rows = []
    for name in names:
        code = name_code_map.get(name)
        if not code:
            continue
        try:
            url = url_template.format(code=code)
            r = requests.get(url, headers=headers, timeout=10)
            soup = BeautifulSoup(r.text, features='lxml')
            info_div = soup.find(name='div', attrs={'class': 'board-infos'})
            if info_div:
                keys = [item.text.strip() for item in info_div.find_all('dt')]
                vals = [item.text.strip().replace('\n', '/') for item in info_div.find_all('dd')]
                info = dict(zip(keys, vals))

                pct_str = info.get('板块涨幅', '0').replace('%', '')
                try:
                    pct = float(pct_str)
                except (ValueError, TypeError):
                    pct = 0

                prev_close_str = info.get('昨收', '0').replace(',', '')
                try:
                    prev_close = float(prev_close_str)
                except (ValueError, TypeError):
                    prev_close = 0

                # 成交额: THS页面键名可能是 '成交额(亿)' 或 '成交额'
                amt_val = info.get('成交额(亿)', info.get('成交额', '0'))
                amt_str = amt_val.replace(',', '').strip()
                # 键名含(亿)表示值单位为亿，否则检查值是否带单位
                if '成交额(亿)' in info:
                    multiplier = 1e8
                elif '亿' in amt_str:
                    multiplier = 1e8
                    amt_str = amt_str.replace('亿', '')
                elif '万' in amt_str:
                    multiplier = 1e4
                    amt_str = amt_str.replace('万', '')
                else:
                    multiplier = 1
                try:
                    amt = float(amt_str) * multiplier
                except (ValueError, TypeError):
                    amt = 0

                # 收盘指数 = 昨收 * (1 + 涨跌幅/100)
                current_index = prev_close * (1 + pct / 100) if prev_close > 0 else 0

                # 涨跌家数: 格式 "146/15" (上涨/下跌)
                up_down = info.get('涨跌家数', '0/0')
                up_count, down_count = 0, 0
                if '/' in up_down:
                    parts = up_down.split('/')
                    try:
                        up_count = int(parts[0])
                    except (ValueError, TypeError):
                        pass
                    try:
                        down_count = int(parts[1])
                    except (ValueError, TypeError):
                        pass

                # 资金净流入: 格式 "325.74" (单位: 亿)
                net_inflow = 0
                net_str = info.get('资金净流入(亿)', '0').replace(',', '')
                try:
                    net_inflow = float(net_str)
                except (ValueError, TypeError):
                    net_inflow = 0

                rows.append({
                    '板块名称': name,
                    '涨跌幅': round(pct, 2),
                    '成交额': amt,
                    '收盘指数': round(current_index, 2),
                    '日期': datetime.date.today().strftime('%Y-%m-%d'),
                    '上涨家数': up_count,
                    '下跌家数': down_count,
                    '净流入': net_inflow,
                })
        except Exception:
            pass

    if rows:
        result = pd.DataFrame(rows)
        print(f"[数据抓取] 同花顺{board_type}板块: {len(rows)}个")
        return result
    else:
        print(f"[数据抓取] 同花顺{board_type}板块: 无数据")
        return None


def fetch_ths_key_concepts(concepts: list = None) -> Optional[pd.DataFrame]:
    """
    获取同花顺重点概念板块实时行情

    使用 info_ths 接口获取实时涨跌幅，与同花顺APP一致。
    返回字段: 板块名称, 涨跌幅, 成交额, 收盘指数, 日期
    """
    if concepts is None:
        concepts = THS_KEY_CONCEPTS
    name_code_map = _get_ths_concept_code_map()
    return _fetch_ths_board_realtime(
        '概念', concepts, name_code_map,
        'http://q.10jqka.com.cn/gn/detail/code/{code}/',
    )


def fetch_ths_key_industries(industries: list = None) -> Optional[pd.DataFrame]:
    """
    获取同花顺重点行业板块实时行情

    从同花顺行业列表页一次性获取所有90个行业实时数据，
    无需逐个访问详情页（详情页有反爬虫机制）。
    返回字段: 板块名称, 涨跌幅, 成交额, 收盘指数, 日期
    """
    if industries is None:
        industries = THS_KEY_INDUSTRIES
    industry_set = set(industries)

    print(f"[数据抓取] 获取同花顺重点行业板块({len(industries)}个)...")
    headers = {
        'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36',
    }

    try:
        r = requests.get('http://q.10jqka.com.cn/thshy/', headers=headers, timeout=10)
        soup = BeautifulSoup(r.text, features='lxml')
        table = soup.find('table')
        if not table:
            print("[数据抓取] 同花顺行业板块: 无数据(列表页无表格)")
            return None

        rows_data = []
        for row in table.find_all('tr')[1:]:  # skip header
            cells = [td.text.strip() for td in row.find_all('td')]
            if len(cells) >= 5:
                name = cells[1]
                if name not in industry_set:
                    continue
                try:
                    pct = float(cells[2])
                except (ValueError, TypeError):
                    pct = 0
                try:
                    amt_yi = float(cells[4])  # 单位: 亿元
                    amt = amt_yi * 1e8
                except (ValueError, TypeError):
                    amt = 0
                rows_data.append({
                    '板块名称': name,
                    '涨跌幅': round(pct, 2),
                    '成交额': amt,
                    '收盘指数': 0,
                    '日期': datetime.date.today().strftime('%Y-%m-%d'),
                    '领涨股名称': cells[9] if len(cells) > 9 else '',
                    '领涨股涨幅': float(cells[11]) if len(cells) > 11 and cells[11] else 0,
                    '上涨家数': int(cells[6]) if len(cells) > 6 and cells[6] else 0,
                    '下跌家数': int(cells[7]) if len(cells) > 7 and cells[7] else 0,
                    '净流入': float(cells[5]) if len(cells) > 5 and cells[5] else 0,
                })

        if rows_data:
            # 同时更新行业代码映射缓存
            global _ths_industry_code_map
            if not _ths_industry_code_map:
                _get_ths_industry_code_map()
            result = pd.DataFrame(rows_data)
            print(f"[数据抓取] 同花顺行业板块: {len(rows_data)}个")
            return result
        else:
            print("[数据抓取] 同花顺行业板块: 无数据")
            return None
    except Exception as e:
        print(f"[数据抓取] 同花顺行业板块获取失败: {e}")
        return None


# ============================================================
# 综合板块数据：以同花顺概念+行业为主，新浪实时补充
# ============================================================

def build_sector_ranking(sina_concept_df: Optional[pd.DataFrame] = None,
                         sina_industry_df: Optional[pd.DataFrame] = None,
                         zt_derived_df: Optional[pd.DataFrame] = None,
                         ths_concepts_df: Optional[pd.DataFrame] = None,
                         ths_industries_df: Optional[pd.DataFrame] = None) -> pd.DataFrame:
    """
    综合构建板块排名，以同花顺概念+行业为主，新浪实时补充

    策略:
    1. 以同花顺概念板块+行业板块为基础（372+90个板块分类，覆盖CPO/液冷等细分概念）
    2. 新浪概念板块数据补充领涨股信息
    3. 涨停池推导数据补充涨停数/连板高度
    4. 合并计算综合强度评分
    """
    # ---- 以同花顺数据为主 ----
    ths_frames = []
    if ths_concepts_df is not None and not ths_concepts_df.empty:
        ths_frames.append(ths_concepts_df)
    if ths_industries_df is not None and not ths_industries_df.empty:
        ths_frames.append(ths_industries_df)

    if ths_frames:
        df_ths = pd.concat(ths_frames, ignore_index=True)
    else:
        df_ths = pd.DataFrame()

    if not df_ths.empty:
        df = df_ths.copy()
        df['涨停数'] = 0
        df['连板高度'] = 0
        df['领涨股名称'] = ''
        df['领涨股涨幅'] = 0

        # 从新浪概念数据补充领涨股 + 涨停数/连板高度
        if sina_concept_df is not None and not sina_concept_df.empty:
            sina_map = {}
            for _, row in sina_concept_df.iterrows():
                sina_map[row['板块名称']] = {
                    '领涨股名称': row.get('领涨股名称', ''),
                    '领涨股涨幅': row.get('领涨股涨幅', 0),
                }
            df['领涨股名称'] = df['板块名称'].map(
                lambda n: sina_map.get(n, {}).get('领涨股名称', ''))
            df['领涨股涨幅'] = df['板块名称'].map(
                lambda n: sina_map.get(n, {}).get('领涨股涨幅', 0))

        # 涨停池推导数据补充涨停数/连板高度
        if zt_derived_df is not None and not zt_derived_df.empty:
            zt_map = {}
            for _, row in zt_derived_df.iterrows():
                zt_map[row['板块名称']] = {
                    '涨停数': row.get('涨停数', 0),
                    '连板高度': row.get('连板高度', 0),
                }
            df['涨停数'] = df['板块名称'].map(lambda n: zt_map.get(n, {}).get('涨停数', 0))
            df['连板高度'] = df['板块名称'].map(lambda n: zt_map.get(n, {}).get('连板高度', 0))

        # 新浪概念中同花顺没有的，作为补充行追加
        if sina_concept_df is not None and not sina_concept_df.empty:
            existing_names = set(df['板块名称'].tolist())
            for _, row in sina_concept_df.iterrows():
                sname = row['板块名称']
                if sname not in existing_names:
                    df = pd.concat([df, pd.DataFrame([{
                        '板块名称': sname,
                        '涨跌幅': row.get('涨跌幅', 0),
                        '成交额': row.get('成交额', 0),
                        '收盘指数': 0,
                        '日期': '',
                        '涨停数': 0,
                        '连板高度': 0,
                        '领涨股名称': row.get('领涨股名称', ''),
                        '领涨股涨幅': row.get('领涨股涨幅', 0),
                    }])], ignore_index=True)
                    existing_names.add(sname)

    # ---- 回退: 以新浪概念为主（无同花顺数据时） ----
    elif sina_concept_df is not None and not sina_concept_df.empty:
        df = sina_concept_df.copy()
        df['涨停数'] = 0
        df['连板高度'] = 0
        df['领涨股名称'] = df.get('领涨股名称', '')
        df['领涨股涨幅'] = df.get('领涨股涨幅', 0)

        if zt_derived_df is not None and not zt_derived_df.empty:
            zt_map = {}
            for _, row in zt_derived_df.iterrows():
                zt_map[row['板块名称']] = {
                    '涨停数': row.get('涨停数', 0),
                    '连板高度': row.get('连板高度', 0),
                }
            df['涨停数'] = df['板块名称'].map(lambda n: zt_map.get(n, {}).get('涨停数', 0))
            df['连板高度'] = df['板块名称'].map(lambda n: zt_map.get(n, {}).get('连板高度', 0))

    # 回退: 使用涨停池推导
    elif zt_derived_df is not None and not zt_derived_df.empty:
        return zt_derived_df
    else:
        return pd.DataFrame()

    # ---- 统一计算综合强度评分 ----
    df['涨跌幅'] = pd.to_numeric(df['涨跌幅'], errors='coerce').fillna(0)
    df['成交额'] = pd.to_numeric(df['成交额'], errors='coerce').fillna(0)
    df['涨停数'] = pd.to_numeric(df.get('涨停数', 0), errors='coerce').fillna(0)
    df['连板高度'] = pd.to_numeric(df.get('连板高度', 0), errors='coerce').fillna(0)

    pct_min, pct_max = df['涨跌幅'].min(), df['涨跌幅'].max()
    pct_range = pct_max - pct_min if pct_max != pct_min else 1
    pct_norm = (df['涨跌幅'] - pct_min) / pct_range * 100

    amt_min, amt_max = df['成交额'].min(), df['成交额'].max()
    amt_range = amt_max - amt_min if amt_max != amt_min else 1
    amt_norm = (df['成交额'] - amt_min) / amt_range * 100

    zt_norm = df['涨停数'].clip(upper=10) / 10 * 100
    board_norm = df['连板高度'].clip(upper=6) / 6 * 100

    df['强度评分'] = (pct_norm * 0.40 + amt_norm * 0.20 + zt_norm * 0.25 + board_norm * 0.15).round(1)

    # 按强度评分排序
    df = df.sort_values('强度评分', ascending=False).reset_index(drop=True)

    # 标记板块类型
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

    # 选择输出列
    out_cols = ['板块名称', '涨跌幅', '成交额', '涨停数', '连板高度',
                 '领涨股名称', '领涨股涨幅', '强度评分', '类型']
    available = [c for c in out_cols if c in df.columns]
    return df[available]


# ============================================================
# 从涨停池数据推导板块信息（备选方案）
# ============================================================

def derive_sector_from_zt(zt_df: Optional[pd.DataFrame]) -> Optional[pd.DataFrame]:
    """
    从涨停池推导板块热度排名（替代不可用的行业板块实时接口）

    按板块统计涨停数、平均涨幅，排序得出板块强度
    """
    if zt_df is None or zt_df.empty or '所属行业' not in zt_df.columns:
        return None

    sector_stats = zt_df.groupby('所属行业').agg(
        涨停数=('名称', 'count'),
        平均涨幅=('涨跌幅', 'mean'),
        连板高度=('连板数', 'max') if '连板数' in zt_df.columns else ('名称', 'count'),
    ).reset_index()

    sector_stats = sector_stats.rename(columns={'所属行业': '板块名称'})
    sector_stats['平均涨幅'] = sector_stats['平均涨幅'].round(2)
    # 综合评分: 涨停数*30 + 平均涨幅*2 + 连板高度*5
    sector_stats['强度评分'] = (
        sector_stats['涨停数'] * 30 +
        sector_stats['平均涨幅'] * 2 +
        sector_stats.get('连板高度', 0) * 5
    ).round(1)
    sector_stats = sector_stats.sort_values('强度评分', ascending=False).reset_index(drop=True)

    # 标记类型
    sector_stats['类型'] = '轮动'
    if len(sector_stats) >= 1:
        sector_stats.loc[0, '类型'] = '主线'
    if len(sector_stats) >= 2:
        sector_stats.loc[1, '类型'] = '支线'
    if len(sector_stats) >= 3:
        sector_stats.loc[2, '类型'] = '支线'
    for i in range(3, len(sector_stats)):
        if sector_stats.loc[i, '强度评分'] > 60:
            sector_stats.loc[i, '类型'] = '轮动补涨'

    return sector_stats


# ============================================================
# 大盘涨跌统计（从全市场行情推导）
# ============================================================

def fetch_market_stats(all_stock_df: Optional[pd.DataFrame] = None,
                       zt_df: Optional[pd.DataFrame] = None,
                       dt_df: Optional[pd.DataFrame] = None) -> Dict:
    """
    获取全市场涨跌统计

    优先用新浪全市场行情计算；如果不可用则从涨停池/跌停池推断
    """
    result = {
        '上涨家数': 0,
        '下跌家数': 0,
        '平盘数': 0,
        '涨停数': 0,
        '跌停数': 0,
        '总股票数': 0,
    }

    # 方案1: 从全市场行情计算
    if all_stock_df is not None and not all_stock_df.empty and '涨跌幅' in all_stock_df.columns:
        pct = pd.to_numeric(all_stock_df['涨跌幅'], errors='coerce')
        result['总股票数'] = len(all_stock_df)
        result['上涨家数'] = int((pct > 0).sum())
        result['下跌家数'] = int((pct < 0).sum())
        result['平盘数'] = int((pct == 0).sum())
        result['涨停数'] = int((pct >= 9.9).sum())
        result['跌停数'] = int((pct <= -9.9).sum())
        return result

    # 方案2: 从涨停池/跌停池数据推断
    result['涨停数'] = len(zt_df) if zt_df is not None and not zt_df.empty else 0
    result['跌停数'] = len(dt_df) if dt_df is not None and not dt_df.empty else 0

    return result


# ============================================================
# 第一层补充: Tushare 实时行情（实时层备用）
# ============================================================

def fetch_stock_realtime_ts(codes: list = None) -> Optional[pd.DataFrame]:
    """
    Tushare: 获取个股实时行情（免费，无需token）

    作为 AKShare/Sina 实时数据不可用时的补充，仍属实时层
    """
    if not _TS_AVAILABLE:
        return None
    try:
        if codes is None:
            codes = ['sh', 'sz', 'cyb']
        dfs = []
        for code in codes:
            df = ts.get_realtime_quotes(code)
            if df is not None and not df.empty:
                dfs.append(df)
        if dfs:
            result = pd.concat(dfs, ignore_index=True)
            return result
        return None
    except Exception as e:
        print(f"[Tushare-实时] 实时行情获取失败: {e}")
        return None


# ============================================================
# 第二层: 历史数据层 (Tushare)  ← 回测专用
# ============================================================

def fetch_stock_history_ts(code: str, start_date: str, end_date: str,
                            adjust: str = 'qfq') -> Optional[pd.DataFrame]:
    """
    Tushare: 获取个股历史日K数据（需要token）

    参数:
        code: 股票代码，如 '000001'
        start_date: 起始日期 YYYYMMDD
        end_date: 结束日期 YYYYMMDD
        adjust: 复权类型 qfq(前复权)/hfq(后复权)/None(不复权)
    """
    if not require_tushare():
        return None
    try:
        pro = ts.pro_api()
        if code.startswith('6'):
            ts_code = code + '.SH'
        elif code.startswith('0') or code.startswith('3'):
            ts_code = code + '.SZ'
        else:
            ts_code = code

        df = pro.daily(ts_code=ts_code,
                       start_date=start_date,
                       end_date=end_date)
        if df is None or df.empty:
            return None

        col_map = {
            'trade_date': '日期', 'open': '开盘', 'close': '收盘',
            'high': '最高', 'low': '最低', 'vol': '成交量',
            'amount': '成交额', 'pct_chg': '涨跌幅',
        }
        df = df.rename(columns=col_map)
        df = df.sort_values('日期').reset_index(drop=True)
        return df
    except Exception as e:
        print(f"[Tushare] 个股历史数据获取失败: {e}")
        return None


def fetch_index_history_ts(start_date: str, end_date: str,
                            index_code: str = '000001.SH') -> Optional[pd.DataFrame]:
    """
    Tushare: 获取指数历史日K数据（需要token）

    用于回测基准收益对比

    参数:
        start_date: 起始日期 YYYYMMDD
        end_date: 结束日期 YYYYMMDD
        index_code: 指数代码，默认上证指数
    """
    if not require_tushare():
        return None
    try:
        pro = ts.pro_api()
        df = pro.index_daily(ts_code=index_code,
                             start_date=start_date,
                             end_date=end_date)
        if df is None or df.empty:
            return None
        col_map = {
            'trade_date': '日期', 'open': '开盘', 'close': '收盘',
            'high': '最高', 'low': '最低', 'vol': '成交量',
            'amount': '成交额', 'pct_chg': '涨跌幅',
        }
        df = df.rename(columns=col_map)
        df = df.sort_values('日期').reset_index(drop=True)
        return df
    except Exception as e:
        print(f"[Tushare] 指数历史数据获取失败: {e}")
        return None


def fetch_trading_days_ts(start_date: str, end_date: str) -> List[str]:
    """
    Tushare: 获取真实交易日历（排除节假日）

    Tushare不可用时自动回退到简单版（仅排除周末）
    """
    if require_tushare():
        try:
            pro = ts.pro_api()
            df = pro.trade_cal(exchange='SSE',
                               start_date=start_date,
                               end_date=end_date)
            if df is not None and not df.empty:
                df = df[df['is_open'] == 1]
                return sorted(df['cal_date'].tolist())
        except Exception as e:
            print(f"[Tushare] 交易日历获取失败: {e}")
    return _get_trading_days_simple(start_date, end_date)


def _get_trading_days_simple(start_date: str, end_date: str) -> List[str]:
    """简单交易日推算（仅排除周末），作为 Tushare 不可用时的回退"""
    start = datetime.datetime.strptime(start_date, '%Y%m%d')
    end = datetime.datetime.strptime(end_date, '%Y%m%d')
    days = []
    current = start
    while current <= end:
        if current.weekday() < 5:
            days.append(current.strftime('%Y%m%d'))
        current += datetime.timedelta(days=1)
    return days


def fetch_limit_list_ts(date_str: str) -> Optional[pd.DataFrame]:
    """
    Tushare: 获取指定日期涨停股票列表（需要token + 足够积分）

    积分不足时自动回退到 AKShare 实时层 fetch_zt_by_date()
    """
    if require_tushare():
        try:
            pro = ts.pro_api()
            df = pro.limit_list(trade_date=date_str, limit_type='U')
            if df is not None and not df.empty:
                col_map = {
                    'ts_code': '代码', 'name': '名称', 'pct_chg': '涨跌幅',
                    'limit_times': '连板数', 'industry': '所属行业',
                    'limit_amount': '封板资金', 'first_time': '首次封板时间',
                    'last_time': '最后封板时间', 'up_stat': '炸板次数',
                    'turnover_ratio': '换手率',
                }
                df = df.rename(columns=col_map)
                df['代码'] = df['代码'].str.replace(r'\.(SZ|SH)', '', regex=True)
                return filter_df(df)
        except Exception as e:
            print(f"[Tushare] 涨停历史获取失败(积分不足?): {e}")
            print("[Tushare] 回退到 AKShare 实时层...")

    # 回退到 AKShare
    return fetch_zt_by_date(date_str)


def fetch_all_historical_data(start_date: str, end_date: str) -> Dict:
    """
    采集回测所需的历史数据（全部通过 Tushare 历史数据层）

    前置条件: init_tushare() 已调用且成功
    """
    if not require_tushare():
        return {}

    result = {}

    # 1. 交易日历
    result['trading_days'] = fetch_trading_days_ts(start_date, end_date)
    print(f"[历史数据] 交易日: {len(result['trading_days'])}天")

    # 2. 指数日K（基准收益）
    result['index_daily'] = fetch_index_history_ts(start_date, end_date)
    count = len(result['index_daily']) if result['index_daily'] is not None else 0
    print(f"[历史数据] 指数日K: {count}条")

    return result


# ============================================================
# 第一层补充: 实时数据层按日期查询（AKShare，非历史数据层）
# ============================================================

def fetch_zt_by_date(date_str: str) -> Optional[pd.DataFrame]:
    """AKShare: 获取指定日期涨停池（实时数据层）"""
    return fetch_zt_pool(date_str=date_str)


def fetch_zb_by_date(date_str: str) -> Optional[pd.DataFrame]:
    """AKShare: 获取指定日期炸板池（实时数据层）"""
    return fetch_zb_pool(date_str=date_str)


def fetch_dt_by_date(date_str: str) -> Optional[pd.DataFrame]:
    """AKShare: 获取指定日期跌停池（实时数据层）"""
    return fetch_dt_pool(date_str=date_str)


# 兼容旧接口
def fetch_zt_history(date_str: str) -> Optional[pd.DataFrame]:
    """Deprecated: 使用 fetch_zt_by_date() 或 fetch_limit_list_ts()"""
    return fetch_zt_by_date(date_str)


def fetch_zb_history(date_str: str) -> Optional[pd.DataFrame]:
    """Deprecated: 使用 fetch_zb_by_date()"""
    return fetch_zb_by_date(date_str)


def fetch_dt_history(date_str: str) -> Optional[pd.DataFrame]:
    """Deprecated: 使用 fetch_dt_by_date()"""
    return fetch_dt_by_date(date_str)


# ============================================================
# 综合数据采集
# ============================================================

def fetch_all_data() -> Dict:
    """一次性采集所有实盘需要的数据，返回字典"""
    print("[数据抓取] 开始采集数据...")
    data = {}

    # 1. 大盘指数（新浪）
    data['index'] = fetch_index_spot()

    # 2. 涨停池（东方财富）
    data['zt'] = fetch_zt_pool()

    # 3. 跌停池（东方财富）
    data['dt'] = fetch_dt_pool()

    # 4. 连板池（东方财富）
    data['zt_strong'] = fetch_zt_pool_strong()

    # 5. 炸板池（东方财富）
    data['zb'] = fetch_zb_pool()

    # 6. 次新涨停池（东方财富）
    data['zt_sub_new'] = fetch_zt_pool_sub_new()

    # 7. 昨日涨停池（东方财富）
    data['zt_previous'] = fetch_zt_pool_previous()

    # 8. 全市场行情（新浪，较慢约16秒）
    print("[数据抓取] 获取全市场行情(新浪源，约16秒)...")
    all_stock = fetch_all_stock_spot()
    data['all_stock'] = all_stock

    # 9. 新浪板块实时数据（新增）
    print("[数据抓取] 获取新浪板块实时数据...")
    data['sina_concept'] = fetch_concept_sectors_sina()
    data['sina_industry'] = fetch_industry_sectors_sina()

    # 10. 同花顺重点概念板块+行业板块（补充CPO/液冷/算力等细分概念）
    data['ths_concepts'] = fetch_ths_key_concepts()
    data['ths_industries'] = fetch_ths_key_industries()

    # 11. 从涨停池推导板块热度（备选）
    zt_derived = derive_sector_from_zt(data['zt'])

    # 12. 综合板块排名（同花顺为主 + 新浪补充 + 涨停池推导）
    data['sector'] = build_sector_ranking(
        sina_concept_df=data['sina_concept'],
        sina_industry_df=data['sina_industry'],
        zt_derived_df=zt_derived,
        ths_concepts_df=data['ths_concepts'],
        ths_industries_df=data['ths_industries'],
    )

    # 12. 市场统计
    data['market_stats'] = fetch_market_stats(all_stock, data['zt'], data['dt'])

    # 13. Tushare 实时行情补充（可选，仍属实时层）
    if _TS_AVAILABLE and data['index'] is None:
        print("[数据抓取] 新浪指数不可用，尝试Tushare补充...")
        data['index_ts'] = fetch_stock_realtime_ts(['sh', 'sz', 'cyb'])

    # 统计
    valid_count = sum(1 for v in data.values()
                      if v is not None and not (isinstance(v, pd.DataFrame) and v.empty))
    print(f"[数据抓取] 数据采集完成，有效数据源: {valid_count}/{len(data)}")

    return data


if __name__ == '__main__':
    print("=" * 60)
    print("测试数据抓取模块")
    print("=" * 60)

    data = fetch_all_data()

    print("\n--- 大盘指数 ---")
    if data['index'] is not None:
        print(data['index'].to_string())

    print("\n--- 板块热度(从涨停池推导) ---")
    if data['sector'] is not None:
        print(data['sector'].head(10).to_string())

    print("\n--- 涨停池(前5) ---")
    if data['zt'] is not None:
        print(data['zt'].head(5).to_string())

    print("\n--- 连板池 ---")
    if data['zt_strong'] is not None:
        print(data['zt_strong'].head(10).to_string())

    print("\n--- 市场统计 ---")
    print(data['market_stats'])
