"""主入口：CLI 分析工具 + analyze() 函数供网页调用。

用法:
  python main.py --stock 000001            # 分析单只股票
  python main.py --train                   # 训练 LightGBM 模型（使用沪深300）
  python main.py --scan-watchlist          # 扫描自选股并更新缓存
  python main.py --scan-market             # 沪深300趋势过滤后买入评分，更新缓存
"""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

import config
from features.indicators import compute_indicators
from models.predictor import predict
from risk.buy_signal import score_buy
from risk.scorer import score_risk
from utils.data_fetcher import get_stock_data, get_hs300_list, get_all_stocks_list, get_market_active_stocks, get_pe_ratio
from utils.trend_filter import is_uptrend
from utils.watchlist_manager import load as load_watchlist

SCAN_CACHE = Path("data/scan_cache.json")


# ── 融合规则评分 + ML 概率 ───────────────────────────────────────
def _merge(rule_score: int, ml_prob) -> int:
    if ml_prob is None:
        return rule_score
    return int(round(rule_score * config.RULE_WEIGHT + ml_prob * 100 * config.ML_WEIGHT))


# ── 联合决策建议 ─────────────────────────────────────────────────
def _decision(risk: int, buy: int) -> str:
    if risk < 40:
        if buy >= 75: return "积极布局"
        if buy >= 50: return "正常布局"
        return "持仓观望"
    if risk <= 70:
        if buy >= 75: return "轻仓试探"
        if buy >= 50: return "观望为主"
        return "不操作"
    # risk > 70
    if buy >= 75: return "谨慎/可能陷阱"
    if buy >= 50: return "回避"
    return "考虑止损"


# ── 核心分析函数 ─────────────────────────────────────────────────
def analyze(code: str, check_trend: bool = False) -> dict:
    """分析单只股票，返回结构化结果字典。

    Args:
        code: 股票代码，如 "000001"
        check_trend: 是否执行趋势过滤（市场股为 True，自选股为 False）

    Returns:
        包含 risk/buy 综合评分、子项评分、活跃信号、联合建议的字典
    """
    df = get_stock_data(code)
    df = compute_indicators(df)

    risk_subs = score_risk(df)
    buy_subs  = score_buy(df)
    ml_result = predict(df)

    trend_pass = is_uptrend(df) if check_trend else None

    final_risk = _merge(risk_subs["total"], ml_result.get("risk"))
    raw_buy    = _merge(buy_subs["total"], ml_result.get("buy"))

    # 趋势过滤：买入评分 >= 50 时跳过过滤，标注为非趋势票；< 50 仍过滤
    _NON_TREND_BYPASS = 50
    if check_trend and trend_pass is False:
        if raw_buy >= _NON_TREND_BYPASS:
            final_buy  = raw_buy
            _non_trend = True
        else:
            final_buy  = None
            _non_trend = False
    else:
        final_buy  = raw_buy
        _non_trend = False

    # 收集活跃买入信号名称
    last = df.iloc[-1]
    active_signals: list[str] = []
    signal_map = {
        "macd_hist_cross":   "MACD零轴金叉",
        "ma5_cross_ma20":    "MA5上穿MA20",
        "ma20_cross_ma60":   "MA20上穿MA60",
        "rsi_oversold_rise": "RSI超卖回升",
        "kdj_j_cross_d":     "KDJ低位金叉",
        "bb_lower_bounce":   "布林下轨反弹",
        "vol_breakout":      "缩量后放量突破",
        "platform_breakout": "平台整理突破",
    }
    for col, label in signal_map.items():
        if last.get(col, 0) == 1:
            active_signals.append(label)

    # 收集利空信号
    bearish: list[str] = []
    if last.get("candle_signal", 0) == -1:
        bearish.append("长上影线")
    rsi = last.get("rsi14", None)
    if rsi is not None and not __import__("numpy").isnan(rsi) and rsi > 70:
        bearish.append("RSI超买")
    bb_upper = last.get("bb_upper", None)
    if bb_upper is not None and last["close"] > bb_upper:
        bearish.append("突破布林上轨")
    if last.get("macd_dead_cross", 0) == 1:
        bearish.append("MACD死叉")

    decision = (
        _decision(final_risk, final_buy) + ("【非趋势票】" if _non_trend else "")
        if final_buy is not None
        else "无买入评分(未通过趋势过滤)"
    )

    pe = get_pe_ratio(code)

    return {
        "code":            code,
        "date":            df.index[-1].strftime("%Y-%m-%d"),
        "risk":            final_risk,
        "buy":             final_buy,
        "pe":              pe,
        "risk_subs":       risk_subs,
        "buy_subs":        buy_subs,
        "trend_pass":      trend_pass,
        "active_signals":  active_signals,
        "bearish_signals": bearish,
        "decision":        decision,
    }


# ── 批量扫描 ─────────────────────────────────────────────────────
def _quick_trend_ok(code: str, snapshot_map: dict | None = None) -> tuple[bool, object]:
    """快速趋势预筛：先用快照字段预射，再计算 MA5/20/60。
    返回 (pass, df) — df 将被下一阶段复用。
    """
    # 第一层：利用快照数据（已在内存，不需要IO）做最快排除
    if snapshot_map:
        snap = snapshot_map.get(code)
        if snap is not None:
            # 换手率过低：流动性不足
            if snap.get("turnover", 1) < 0.3:
                return False, None
            # 量比过低：吏量股
            if snap.get("vol_ratio", 1) < 0.3:
                return False, None

    # 第二层：读历史K线（优先本地parquet缓存）计算 MA
    try:
        df = get_stock_data(code)
    except Exception:
        return False, None
    if len(df) < 65:
        return False, None
    close = df["close"].values
    ma5, ma20, ma60 = close[-5:].mean(), close[-20:].mean(), close[-60:].mean()
    if not (ma5 > ma20 > ma60):
        return False, df
    if close[-1] <= ma60:
        return False, df
    return True, df


def scan(items: list[dict], check_trend: bool = False) -> tuple[list[dict], int]:
    """并行扫描股票列表。

    两阶段优化：
    1. 开启趋势过滤时，先并行快速预筛（只计算 MA5/20/60），排除 ~80% 的票再做完整分析。
    2. 候选股并行完整分析（ThreadPoolExecutor）。
    """
    import threading
    results: list[dict] = []
    passed = 0
    lock   = threading.Lock()
    done   = [0]
    total  = len(items)

    def _log(msg: str) -> None:
        with lock:
            done[0] += 1
            print(f"  [{done[0]}/{total}] {msg}", flush=True)

    # 阶段 1：开启趋势过滤时并行快速预筛
    if check_trend:
        candidates: list[dict] = []      # {item, df_or_None}
        print(f"  阶段 1/2: 并行快速趋势预筛 {total} 只...", flush=True)
        pre_done = [0]

        # 构建快照映射表（已在内存，无需额外IO）
        try:
            snapshot_list = get_market_active_stocks()
            snapshot_map  = {s["code"]: s for s in snapshot_list}
        except Exception:
            snapshot_map = None

        def _pre(item):
            ok, df = _quick_trend_ok(item["code"], snapshot_map)
            with lock:
                pre_done[0] += 1
                if pre_done[0] % 100 == 0 or pre_done[0] == total:
                    print(f"    预筛进度: {pre_done[0]}/{total}", flush=True)
            return ok, item, df

        with ThreadPoolExecutor(max_workers=config.SCAN_MAX_WORKERS) as ex:
            futs = {ex.submit(_pre, item): item for item in items}
            for fut in as_completed(futs):
                ok, item, df = fut.result()
                if ok:
                    candidates.append({"item": item, "df": df})

        print(f"  阶段 1/2 完成: {len(candidates)}/{total} 只通过趋势预筛，开始完整分析...", flush=True)
        done[0] = 0
        total   = len(candidates)
    else:
        candidates = [{"item": item, "df": None} for item in items]

    # 阶段 2：并行完整分析
    def _full(entry):
        item = entry["item"]
        code = item["code"]
        name = item.get("name", "")
        try:
            r = analyze(code, check_trend=check_trend)
            r["name"] = name
            _log(f"{code} {name} ok")
            return r
        except Exception as e:
            _log(f"{code} {name} 失败: {e}")
            return None

    with ThreadPoolExecutor(max_workers=config.SCAN_MAX_WORKERS) as ex:
        futs = [ex.submit(_full, entry) for entry in candidates]
        for fut in as_completed(futs):
            r = fut.result()
            if r is not None:
                results.append(r)
                if r.get("trend_pass") is not False:
                    passed += 1

    return results, passed


# ── CLI 报告打印 ──────────────────────────────────────────────────
def _print_report(r: dict, name: str = "") -> None:
    sep = "─" * 52
    print(f"\n{sep}")
    print(f"股票: {r['code']} {name}  |  日期: {r['date']}")
    print(f"综合风险评分: {r['risk']:3d} / 100")
    if r["buy"] is not None:
        print(f"综合买入评分: {r['buy']:3d} / 100  [{r['buy_subs']['level']}]")
        print(f"联合建议:     {r['decision']}")
    else:
        print(f"买入评分:     ---  (未通过趋势过滤)")

    rs = r["risk_subs"]
    print(f"\n[风险子项]  下跌:{rs['drop']}  波动:{rs['volatility']}  "
          f"反转:{rs['reversal']}  流动性:{rs['liquidity']}")

    if r["buy"] is not None:
        bs = r["buy_subs"]
        print(f"[买入子项]  均线:{bs['bull_align']}  动量:{bs['momentum']}  "
              f"超卖:{bs['oversold']}  量能:{bs['vol_breakout']}  突破:{bs['platform_breakout']}")

    if r["active_signals"]:
        print(f"[活跃信号]  {'  '.join(r['active_signals'])}")
    if r["bearish_signals"]:
        print(f"[利空信号]  {'  '.join(r['bearish_signals'])}")
    print(sep)


# ── 缓存读写 ──────────────────────────────────────────────────────
def _load_cache() -> dict:
    if SCAN_CACHE.exists():
        with open(SCAN_CACHE, encoding="utf-8") as f:
            return json.load(f)
    return {}


def _save_cache(data: dict) -> None:
    SCAN_CACHE.parent.mkdir(exist_ok=True)
    with open(SCAN_CACHE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, default=str)


# ── CLI 入口 ──────────────────────────────────────────────────────
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="A股技术面风险与买入信号分析")
    parser.add_argument("--stock",          type=str, help="分析单只股票，如 000001")
    parser.add_argument("--train",          action="store_true", help="训练 LightGBM 模型")
    parser.add_argument("--scan-watchlist", action="store_true", help="扫描自选股")
    parser.add_argument("--scan-market",    action="store_true", help="扫描沪深300（趋势过滤）")
    args = parser.parse_args()

    if args.stock:
        r = analyze(args.stock)
        _print_report(r)

    if args.train:
        from models.trainer import train
        print("获取A股全部股票列表...")
        hs300 = get_all_stocks_list()
        codes = [item["code"] for item in hs300]
        train(codes)

    if args.scan_watchlist:
        items = load_watchlist()
        if not items:
            print("自选股列表为空，请先通过网页或命令行添加股票。")
        else:
            print(f"开始扫描 {len(items)} 只自选股...")
            results, _ = scan(items, check_trend=False)
            cache = _load_cache()
            cache["watchlist"] = results
            cache["watchlist_ts"] = datetime.now().isoformat()
            _save_cache(cache)
            print(f"\n自选股扫描完成，共 {len(results)} 只，结果已写入缓存。")

    if args.scan_market:
        from pathlib import Path as _Path
        import json as _json
        _sf = _Path("data/settings.json")
        _tf_on = _json.loads(_sf.read_text(encoding="utf-8")).get("trend_filter", True) if _sf.exists() else True
        _tf_label = "开" if _tf_on else "关"
        print(f"趋势过滤: {_tf_label}")
        print("获取沪深300成分股列表...")
        market_items = get_hs300_list()
        print(f"开始扫描 {len(market_items)} 只市场股（含趋势过滤）...")
        results, passed = scan(market_items, check_trend=_tf_on)

        # 仅保留有买入评分的（通过趋势过滤）并按买入评分降序
        with_buy = [r for r in results if r["buy"] is not None]
        with_buy.sort(key=lambda x: x["buy"], reverse=True)
        top_n = with_buy[: config.MARKET_SCAN_TOP_N]

        cache = _load_cache()
        cache["market"]        = top_n
        cache["market_total"]  = len(market_items)
        cache["market_passed"] = passed
        cache["market_ts"]     = datetime.now().isoformat()
        _save_cache(cache)
        print(
            f"\n市场扫描完成: {len(market_items)} 只 → "
            f"趋势过滤通过 {passed} 只 → "
            f"Top{len(top_n)} 已写入缓存。"
        )
