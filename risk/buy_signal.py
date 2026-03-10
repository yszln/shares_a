import numpy as np
import pandas as pd

import config


def _scale(value: float, low: float, high: float) -> float:
    """线性映射到 0-100，并做边界裁剪。"""
    if high <= low:
        return 50.0
    return float(np.clip((value - low) / (high - low) * 100, 0, 100))


def score_buy(df: pd.DataFrame) -> dict:
    """计算买入信号评分，返回各类子分及综合分（均为整数 0-100）。

    Returns:
        dict with keys: bull_align, momentum, oversold, vol_breakout,
                        platform_breakout, total, level
    """
    last = df.iloc[-1]
    w = config.BUY_WEIGHTS

    # ── 1. 均线多头排列（连续分） ─────────────────────────────────
    align = int(last.get("bull_align", 0))
    bull_align_score = float(np.clip(align / 4 * 100, 0, 100))

    # 趋势位置补充：站上 MA20/MA60 给额外趋势分，避免只看排列层数。
    close = float(last.get("close", np.nan))
    ma20 = float(last.get("ma20", np.nan))
    ma60 = float(last.get("ma60", np.nan))
    trend_bonus = 0.0
    if not pd.isna(close) and not pd.isna(ma20) and close > ma20:
        trend_bonus += 10.0
    if not pd.isna(close) and not pd.isna(ma60) and close > ma60:
        trend_bonus += 10.0
    bull_align_score = float(np.clip(bull_align_score * 0.8 + trend_bonus, 0, 100))

    # ── 2. 动量评分（连续分 + 金叉加分） ─────────────────────────
    roc10 = float(last.get("roc10", np.nan))
    rsi = float(last.get("rsi14", np.nan))
    macd_hist = float(last.get("macd_hist", np.nan))

    roc_score = _scale(roc10, -6, 10) if not pd.isna(roc10) else 50.0
    rsi_score = _scale(rsi, 35, 70) if not pd.isna(rsi) else 50.0

    # MACD 柱值不做绝对阈值，采用当下强弱映射，避免“只认穿越点”。
    if pd.isna(macd_hist):
        macd_score = 50.0
    else:
        macd_score = float(np.clip(50 + macd_hist * 1000, 0, 100))

    momentum = roc_score * 0.35 + rsi_score * 0.30 + macd_score * 0.35
    if last.get("macd_hist_cross", 0) == 1:
        momentum += 12
    if last.get("ma5_cross_ma20", 0) == 1:
        momentum += 10
    if last.get("kdj_j_cross_d", 0) == 1:
        momentum += 8
    momentum = min(momentum, 100.0)

    # ── 3. 超卖反弹（超卖深度 + 回升确认） ────────────────────────
    kdj_j = float(last.get("kdj_j", np.nan))
    bb_lower = float(last.get("bb_lower", np.nan))

    depth = 0.0
    if not pd.isna(rsi):
        depth += _scale(45 - rsi, 0, 20) * 0.45
    else:
        depth += 22.5
    if not pd.isna(kdj_j):
        depth += _scale(35 - kdj_j, 0, 25) * 0.35
    else:
        depth += 17.5
    if not pd.isna(close) and not pd.isna(bb_lower):
        depth += (_scale((bb_lower - close) / max(abs(bb_lower), 1e-9), 0, 0.04) * 0.20)
    else:
        depth += 10.0

    confirm = 0.0
    if last.get("rsi_oversold_rise", 0) == 1:
        confirm += 40
    if last.get("kdj_j_cross_d", 0) == 1 and not pd.isna(kdj_j) and kdj_j < 35:
        confirm += 35
    if last.get("bb_lower_bounce", 0) == 1:
        confirm += 25
    confirm = min(confirm, 100.0)

    oversold = depth * 0.55 + confirm * 0.45
    oversold = min(oversold, 100.0)

    # ── 4. 量能评分（连续量比 + 触发加分） ────────────────────────
    vr = float(last.get("vol_ratio", np.nan))
    vr_score = _scale(vr, 0.8, 2.2) if not pd.isna(vr) else 50.0
    vol_score = vr_score
    if last.get("vol_breakout", 0) == 1:
        vol_score += 20
    vol_score = float(np.clip(vol_score, 0, 100))

    # ── 5. 平台整理突破（接近突破也计分） ─────────────────────────
    high20 = df["high"].rolling(20).max().iloc[-1] if len(df) >= 20 else np.nan
    low20 = df["low"].rolling(20).min().iloc[-1] if len(df) >= 20 else np.nan
    if pd.isna(close) or pd.isna(high20) or pd.isna(low20) or low20 <= 0:
        platform_score = 40.0
    else:
        near_high = _scale(close / high20, 0.94, 1.01)
        range20 = (high20 - low20) / low20
        compact = _scale(0.12 - range20, 0, 0.08)
        platform_score = near_high * 0.65 + compact * 0.35
    if last.get("platform_breakout", 0) == 1:
        platform_score += 25
    platform_score = float(np.clip(platform_score, 0, 100))

    # ── 综合加权 ─────────────────────────────────────────────────
    total = (
        bull_align_score * w["bull_align"] +
        momentum         * w["momentum"] +
        oversold         * w["oversold"] +
        vol_score        * w["vol_breakout"] +
        platform_score   * w["platform_breakout"]
    )
    total = int(np.clip(round(total), 0, 100))

    # ── 信号强度分级 ─────────────────────────────────────────────
    if total >= 70:
        level = "强烈买入"
    elif total >= 55:
        level = "关注买入"
    elif total >= 35:
        level = "观望"
    else:
        level = "回避"

    return {
        "bull_align":        int(round(bull_align_score)),
        "momentum":          int(round(momentum)),
        "oversold":          int(round(oversold)),
        "vol_breakout":      int(round(vol_score)),
        "platform_breakout": int(round(platform_score)),
        "total":             total,
        "level":             level,
    }
