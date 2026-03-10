import pandas as pd

import config


def is_uptrend(df: pd.DataFrame) -> bool:
    """判断股票当前是否处于趋势上涨阶段（市场股买入信号前置条件）。

    四条全部满足才返回 True：
    1. MA5 > MA20 > MA60（均线多头排列）
    2. 收盘价 > MA60（价格站上长期均线）
    3. MA20 近 N 日斜率 > 0（中期趋势向上）
    4. 近 10 日最大回撤 < 15%（近期无大幅下跌）
    """
    required_cols = ("ma5", "ma20", "ma60", "close", "high", "low")
    if len(df) < 65 or not all(c in df.columns for c in required_cols):
        return False

    last = df.iloc[-1]

    # 1. 均线多头排列
    if not (last["ma5"] > last["ma20"] > last["ma60"]):
        return False

    # 2. 收盘价站上 MA60
    if last["close"] <= last["ma60"]:
        return False

    # 3. MA20 近 N 日斜率（今日 MA20 - N日前 MA20）
    slope_window = config.TREND_SLOPE_WINDOW
    if len(df) < slope_window + 1:
        return False
    ma20_slope = df["ma20"].iloc[-1] - df["ma20"].iloc[-slope_window - 1]
    if ma20_slope <= 0:
        return False

    # 4. 近 10 日最大回撤 < 15%
    recent_high = df["high"].iloc[-10:].max()
    recent_low  = df["low"].iloc[-10:].min()
    if recent_high <= 0:
        return False
    drawdown = (recent_high - recent_low) / recent_high
    if drawdown >= config.TREND_MAX_DRAWDOWN:
        return False

    return True
