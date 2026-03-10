import numpy as np
import pandas as pd

import config


def _pct_rank(series: pd.Series, value: float, window: int = 250) -> float:
    """将当前值映射为近 N 日历史百分位（0-100），值越高表示当前指标越极端。"""
    hist = series.dropna().iloc[-window:]
    if len(hist) == 0:
        return 50.0
    return float((hist <= value).mean() * 100)


def score_risk(df: pd.DataFrame) -> dict:
    """计算风险评分，返回各维度子分及综合分（均为整数 0-100）。

    Returns:
        dict with keys: drop, volatility, reversal, liquidity, total
    """
    last = df.iloc[-1]
    w = config.RISK_WEIGHTS

    # ── 1. 短期下跌风险 ──────────────────────────────────────────
    rsi_val = last.get("rsi14", np.nan)
    if pd.isna(rsi_val):
        rsi_score = 50.0
    else:
        # RSI > 50 才开始计分，70+ 接近满分
        rsi_score = float(np.clip((rsi_val - 50) / 20 * 100, 0, 100))

    above_upper = 100.0 if (not pd.isna(last.get("bb_upper", np.nan))
                            and last["close"] > last["bb_upper"]) else 0.0

    gain5 = last.get("gain_5d", np.nan)
    gain5_score = float(np.clip(gain5 * 500, 0, 100)) if not pd.isna(gain5) else 50.0

    drop_score = rsi_score * 0.40 + above_upper * 0.35 + gain5_score * 0.25

    # ── 2. 高波动风险 ────────────────────────────────────────────
    atr_val = last.get("atr14", np.nan)
    atr_pct  = _pct_rank(df["atr14"], atr_val) if not pd.isna(atr_val) else 50.0

    bw_val  = last.get("bb_width", np.nan)
    bw_pct   = _pct_rank(df["bb_width"], bw_val) if not pd.isna(bw_val) else 50.0

    vr = last.get("vol_ratio", np.nan)
    vol_spike = float(np.clip((vr - 1.0) * 50, 0, 100)) if not pd.isna(vr) else 50.0

    vol_risk = atr_pct * 0.40 + bw_pct * 0.30 + vol_spike * 0.30

    # ── 3. 趋势反转风险 ──────────────────────────────────────────
    dead_cross = float(last.get("macd_dead_cross", 0)) * 100
    below_ma20 = 100.0 if (not pd.isna(last.get("ma20", np.nan))
                           and last["close"] < last["ma20"]) else 0.0
    kdj_top    = float(last.get("kdj_top_dead_cross", 0)) * 100

    reversal = dead_cross * 0.40 + below_ma20 * 0.35 + kdj_top * 0.25

    # ── 4. 流动性风险 ────────────────────────────────────────────
    low_vol = 100.0 if (not pd.isna(vr) and vr < 0.5) else 0.0

    turnover_col = "turnover" if "turnover" in df.columns else None
    if turnover_col:
        tv = last.get(turnover_col, np.nan)
        low_turn = 100.0 if (not pd.isna(tv) and
                             _pct_rank(df[turnover_col], tv) < 20) else 0.0
    else:
        low_turn = 0.0

    liquidity = low_vol * 0.60 + low_turn * 0.40

    # ── 综合 + K 线形态调节 ──────────────────────────────────────
    base = (drop_score   * w["drop"] +
            vol_risk     * w["volatility"] +
            reversal     * w["reversal"] +
            liquidity    * w["liquidity"])

    candle = int(last.get("candle_signal", 0))
    adjustment = -10 if candle == 1 else (10 if candle == -1 else 0)
    total = int(np.clip(round(base + adjustment), 0, 100))

    return {
        "drop":       int(round(drop_score)),
        "volatility": int(round(vol_risk)),
        "reversal":   int(round(reversal)),
        "liquidity":  int(round(liquidity)),
        "total":      total,
    }
