"""
data_fetch.py - A股数据抓取模块

数据源组合策略:
  主数据源 (AKShare):
    - 涨停/跌停/连板/炸板/次新涨停池（东方财富，可用）
    - 大盘指数（新浪，可用）
    - 全市场行情（新浪，可用）

  辅助数据源 (Tushare):
    - 个股实时行情（免费接口，可补充全市场涨跌统计）
    - 历史日K数据（需token，用于回测基准）

  板块数据: 从涨停池推导（替代不可用的东方财富实时板块接口）
"""

import akshare as ak
import pandas as pd
import numpy as np
import time
import datetime
from typing import Optional, Dict

# Tushare 可选导入
try:
    import tushare as ts
    _TS_AVAILABLE = True
except ImportError:
    _TS_AVAILABLE = False

# Tushare token 配置（可选，用于高级接口）
# 设置方式: 1. 代码中设置 2. 环境变量 TUSHARE_TOKEN
_TS_TOKEN = None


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
# 从涨停池数据推导板块信息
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
# Tushare 辅助数据源
# ============================================================

def set_tushare_token(token: str):
    """设置 Tushare API Token（用于高级接口如历史K线）"""
    global _TS_TOKEN
    _TS_TOKEN = token
    if _TS_AVAILABLE:
        ts.set_token(token)


def fetch_stock_realtime_ts(codes: list = None) -> Optional[pd.DataFrame]:
    """
    Tushare: 获取个股实时行情（免费，无需token）

    参数:
        codes: 股票代码列表，如 ['600961', '000001']
               为空时获取沪深指数
    """
    if not _TS_AVAILABLE:
        return None
    try:
        if codes is None:
            codes = ['sh', 'sz', 'cyb']  # 上证/深证/创业板指数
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
        print(f"[数据抓取-Tushare] 实时行情获取失败: {e}")
        return None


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
    if not _TS_AVAILABLE:
        print("[数据抓取-Tushare] tushare 未安装")
        return None
    if not _TS_TOKEN:
        print("[数据抓取-Tushare] 需要设置 token: set_tushare_token('your_token')")
        return None
    try:
        pro = ts.pro_api()
        # tushare 代码格式: 000001.SZ / 600000.SH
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

        # 统一列名
        col_map = {
            'trade_date': '日期',
            'open': '开盘',
            'close': '收盘',
            'high': '最高',
            'low': '最低',
            'vol': '成交量',
            'amount': '成交额',
            'pct_chg': '涨跌幅',
        }
        df = df.rename(columns=col_map)
        df = df.sort_values('日期').reset_index(drop=True)
        return df
    except Exception as e:
        print(f"[数据抓取-Tushare] 历史数据获取失败: {e}")
        return None


# ============================================================
# 历史数据接口（回测用）
# ============================================================

def fetch_zt_history(date_str: str) -> Optional[pd.DataFrame]:
    """获取指定日期涨停池"""
    return fetch_zt_pool(date_str=date_str)


def fetch_zb_history(date_str: str) -> Optional[pd.DataFrame]:
    """获取指定日期炸板池"""
    return fetch_zb_pool(date_str=date_str)


def fetch_dt_history(date_str: str) -> Optional[pd.DataFrame]:
    """获取指定日期跌停池"""
    return fetch_dt_pool(date_str=date_str)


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

    # 9. 从涨停池推导板块热度
    data['sector'] = derive_sector_from_zt(data['zt'])

    # 10. 市场统计
    data['market_stats'] = fetch_market_stats(all_stock, data['zt'], data['dt'])

    # 11. Tushare 辅助数据（可选）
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
