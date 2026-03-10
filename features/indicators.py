import numpy as np
import pandas as pd
import talib


def _sma(series: pd.Series, n: int) -> pd.Series:
    return series.rolling(n).mean()


def compute_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """计算全部技术指标，返回追加了指标列的 DataFrame。
    依赖 ta-lib-easy (talib) 库。
    """
    df = df.copy()
    close  = df["close"]
    high   = df["high"]
    low    = df["low"]
    volume = df["volume"]
    open_  = df["open"]

    c = close.values.astype(float)
    h = high.values.astype(float)
    l = low.values.astype(float)
    v = volume.values.astype(float)
    o = open_.values.astype(float)

    # ── 趋势均线 ─────────────────────────────────────────────────
    df["ma5"]  = talib.SMA(c, timeperiod=5)
    df["ma10"] = talib.SMA(c, timeperiod=10)
    df["ma20"] = talib.SMA(c, timeperiod=20)
    df["ma60"] = talib.SMA(c, timeperiod=60)

    df["bias5"]  = (close - df["ma5"])  / df["ma5"]
    df["bias20"] = (close - df["ma20"]) / df["ma20"]
    df["bias60"] = (close - df["ma60"]) / df["ma60"]

    # ── 动量指标 ─────────────────────────────────────────────────
    macd, macd_signal, macd_hist = talib.MACD(c, fastperiod=12, slowperiod=26, signalperiod=9)
    df["macd"]        = macd
    df["macd_signal"] = macd_signal
    df["macd_hist"]   = macd_hist

    df["rsi14"] = talib.RSI(c, timeperiod=14)

    kdj_k, kdj_d = talib.STOCH(h, l, c, fastk_period=9, slowk_period=3,
                                slowk_matype=0, slowd_period=3, slowd_matype=0)
    df["kdj_k"] = kdj_k
    df["kdj_d"] = kdj_d
    df["kdj_j"] = 3 * df["kdj_k"] - 2 * df["kdj_d"]

    df["roc10"] = talib.ROC(c, timeperiod=10)

    # ── 波动率指标 ───────────────────────────────────────────────
    df["atr14"] = talib.ATR(h, l, c, timeperiod=14)

    bb_upper, bb_mid, bb_lower = talib.BBANDS(c, timeperiod=20, nbdevup=2, nbdevdn=2, matype=0)
    df["bb_upper"] = bb_upper
    df["bb_mid"]   = bb_mid
    df["bb_lower"] = bb_lower
    df["bb_width"] = (df["bb_upper"] - df["bb_lower"]) / pd.Series(bb_mid, index=df.index).replace(0, np.nan)

    df["hist_vol"] = close.pct_change().rolling(20).std()

    # ── 量价指标 ─────────────────────────────────────────────────
    df["obv"]     = talib.OBV(c, v)
    df["mfi14"]   = talib.MFI(h, l, c, v, timeperiod=14)
    df["vol_ma20"]  = _sma(volume, 20)
    df["vol_ratio"] = volume / df["vol_ma20"].replace(0, np.nan)
    df["vol_ma5"]   = _sma(volume, 5)

    # ── K 线形态信号 ─────────────────────────────────────────────
    body         = (close - open_).abs()
    candle_range = high - low
    upper_shadow = high - pd.concat([close, open_], axis=1).max(axis=1)
    lower_shadow = pd.concat([close, open_], axis=1).min(axis=1) - low

    df["candle_signal"] = 0
    # 长上影线（看空 -1）：上影 > 2×实体 且 上影 > 振幅×40%
    bear_mask = (upper_shadow > 2 * body) & (upper_shadow > candle_range * 0.4) & (candle_range > 0)
    df.loc[bear_mask, "candle_signal"] = -1
    # 锤子线（看多 +1）：下影 > 2×实体 且 下影 > 振幅×40% 且 上影 < 实体
    bull_mask = (lower_shadow > 2 * body) & (lower_shadow > candle_range * 0.4) & (upper_shadow < body) & (candle_range > 0)
    df.loc[bull_mask, "candle_signal"] = 1

    # ── 买入专项信号 ─────────────────────────────────────────────
    # 均线多头排列度（0–4 层，每层=1分，用于买入信号评分）
    df["bull_align"] = (
        (close  > df["ma5"] ).astype(int) +
        (df["ma5"]  > df["ma10"]).astype(int) +
        (df["ma10"] > df["ma20"]).astype(int) +
        (df["ma20"] > df["ma60"]).astype(int)
    )

    # MA5 上穿 MA20（短期金叉）
    df["ma5_cross_ma20"] = (
        (df["ma5"] > df["ma20"]) & (df["ma5"].shift(1) <= df["ma20"].shift(1))
    ).fillna(False).astype(int)

    # MA20 上穿 MA60（长期金叉）
    df["ma20_cross_ma60"] = (
        (df["ma20"] > df["ma60"]) & (df["ma20"].shift(1) <= df["ma60"].shift(1))
    ).fillna(False).astype(int)

    # MACD 柱状图由负转正（零轴金叉）
    df["macd_hist_cross"] = (
        (df["macd_hist"] > 0) & (df["macd_hist"].shift(1) <= 0)
    ).fillna(False).astype(int)

    # RSI 超卖回升：近 5 日内曾低于 30，今日突破 40
    df["rsi_oversold_rise"] = (
        (df["rsi14"] > 40) &
        (df["rsi14"].shift(1) <= 40) &
        (df["rsi14"].rolling(5).min().shift(1) < 30)
    ).fillna(False).astype(int)

    # KDJ J 值低位上穿 D 线
    df["kdj_j_cross_d"] = (
        (df["kdj_j"] < 30) &
        (df["kdj_j"] > df["kdj_d"]) &
        (df["kdj_j"].shift(1) <= df["kdj_d"].shift(1))
    ).fillna(False).astype(int)

    # 缩量企稳后放量突破：前 5 日均量 < MA20×0.8，今日量比>1.5 且收阳
    df["vol_breakout"] = (
        (df["vol_ma5"].shift(1) < df["vol_ma20"].shift(1) * 0.8) &
        (df["vol_ratio"] > 1.5) &
        (close > open_)
    ).fillna(False).astype(int)

    # 布林下轨支撑反弹：昨日触及或跌破下轨，今日收回轨内
    df["bb_lower_bounce"] = (
        (close > df["bb_lower"]) &
        (close.shift(1) <= df["bb_lower"].shift(1))
    ).fillna(False).astype(int)

    # 平台整理突破：近 20 日振幅 < 8%，今日向上突破昨日 20 日最高点+0.5%
    rolling_high = high.rolling(20).max()
    rolling_low  = low.rolling(20).min()
    platform_range = (rolling_high - rolling_low) / rolling_low.replace(0, np.nan)
    df["platform_breakout"] = (
        (platform_range.shift(1) < 0.08) &
        (close > rolling_high.shift(1) * 1.005)
    ).fillna(False).astype(int)

    # MACD 死叉（用于风险评分）
    df["macd_dead_cross"] = (
        (df["macd"] < df["macd_signal"]) &
        (df["macd"].shift(1) >= df["macd_signal"].shift(1))
    ).fillna(False).astype(int)

    # KDJ 顶部死叉（J > 80 且 J 下穿 D，用于风险评分）
    df["kdj_top_dead_cross"] = (
        (df["kdj_j"] > 80) &
        (df["kdj_j"] < df["kdj_d"]) &
        (df["kdj_j"].shift(1) >= df["kdj_d"].shift(1))
    ).fillna(False).astype(int)

    # 5 日涨幅
    df["gain_5d"] = close.pct_change(5)

    return df


# ML 模型使用的特征列（与 models/trainer.py 保持一致）
FEATURE_COLS: list[str] = [
    "ma5", "ma10", "ma20", "ma60",
    "bias5", "bias20", "bias60",
    "macd", "macd_hist", "macd_signal",
    "rsi14", "kdj_k", "kdj_d", "kdj_j", "roc10",
    "atr14", "bb_width", "hist_vol",
    "obv", "mfi14", "vol_ratio",
    "candle_signal", "bull_align",
    "ma5_cross_ma20", "ma20_cross_ma60", "macd_hist_cross",
    "rsi_oversold_rise", "kdj_j_cross_d", "vol_breakout",
    "bb_lower_bounce", "platform_breakout",
    "macd_dead_cross", "kdj_top_dead_cross",
    "gain_5d",
]
