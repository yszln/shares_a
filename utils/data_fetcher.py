import time
from pathlib import Path

import akshare as ak
import pandas as pd

import config

CACHE_DIR      = Path("data/cache")
_SNAPSHOT_FILE = Path("data/snapshot_cache.parquet")
_SNAPSHOT_TTL_MIN = 30   # 快照缓存有效期（分钟）
_MAIN_BOARD_PREFIXES = ("600", "601", "603", "605", "000", "001", "002", "003")


def get_stock_data(code: str) -> pd.DataFrame:
    """获取日K OHLCV 数据，优先使用本地 parquet 缓存。

    Args:
        code: 股票代码，如 "000001"
    Returns:
        DataFrame，index 为 DatetimeIndex，列含 open/close/high/low/volume/amount/turnover
    """
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file = CACHE_DIR / f"{code}.parquet"

    # 缓存未过期则直接返回
    if cache_file.exists():
        age_hours = (time.time() - cache_file.stat().st_mtime) / 3600
        if age_hours < config.CACHE_TTL_HOURS:
            return pd.read_parquet(cache_file)

    end_date = pd.Timestamp.today().strftime("%Y%m%d")
    raw = ak.stock_zh_a_hist(
        symbol=code,
        period="daily",
        start_date=config.START_DATE,
        end_date=end_date,
        adjust="qfq",
    )

    if raw is None or raw.empty:
        raise ValueError(f"AKShare 未返回股票 {code} 的数据")

    # 统一列名（兼容不同 AKShare 版本的中英文列名）
    col_map = {
        "日期": "date", "开盘": "open", "收盘": "close",
        "最高": "high", "最低": "low", "成交量": "volume",
        "成交额": "amount", "换手率": "turnover",
    }
    raw = raw.rename(columns=col_map)

    # 确保必需列存在
    for col in ("open", "close", "high", "low", "volume"):
        if col not in raw.columns:
            raise ValueError(f"数据缺少列 '{col}'，请检查 AKShare 版本")

    if "date" in raw.columns:
        raw["date"] = pd.to_datetime(raw["date"])
        raw = raw.set_index("date")
    raw = raw.sort_index()

    # 去除停牌行（成交量为0且close为NaN）
    raw = raw[raw["close"].notna()]

    # 只保留需要的列，避免额外列干扰
    keep = [c for c in ("open", "close", "high", "low", "volume", "amount", "turnover") if c in raw.columns]
    df = raw[keep].copy()
    df = df.astype(float)

    df.to_parquet(cache_file)
    return df


def get_stock_name(code: str) -> str:
    """通过 AKShare 查询股票简称，失败时返回空字符串。"""
    try:
        info = ak.stock_individual_info_em(symbol=code)
        row = info[info["item"] == "股票简称"]
        if not row.empty:
            return str(row.iloc[0]["value"])
    except Exception:
        pass
    # 备选：尝试从快照缓存查找
    if _SNAPSHOT_FILE.exists():
        try:
            df = pd.read_parquet(_SNAPSHOT_FILE)
            row = df[df["code"] == code]
            if not row.empty:
                return str(row.iloc[0]["name"])
        except Exception:
            pass
    return ""


def get_market_active_stocks() -> list[dict]:
    """一次性获取主板全部活跃股票，过滤停牌/ST/科创板/创业板。

    使用精确列名映射，避免"涨跌幅"/"60日涨跌幅"等重名列导致 parquet 报错。
    本地缓存 30 分钟。
    """
    # 使用快照缓存
    if _SNAPSHOT_FILE.exists():
        age_min = (time.time() - _SNAPSHOT_FILE.stat().st_mtime) / 60
        if age_min < _SNAPSHOT_TTL_MIN:
            return pd.read_parquet(_SNAPSHOT_FILE).to_dict("records")

    raw = ak.stock_zh_a_spot_em()

    # 精确列名映射（避免"涨跌幅"同时匹配"60日涨跌幅"等导致重复列名）
    _exact_map = {
        "代码": "code",
        "名称": "name",
        "成交量": "volume",
        "换手率": "turnover",
        "量比": "vol_ratio",
        "涨跌幅": "change_pct",
        "市盈率-动态": "pe",
    }
    raw = raw.rename(columns={k: v for k, v in _exact_map.items() if k in raw.columns})

    raw["code"] = raw["code"].astype(str).str.zfill(6)

    # 主板过滤
    raw = raw[raw["code"].str.startswith(_MAIN_BOARD_PREFIXES)]
    # 过滤停牌（成交量 = 0）
    if "volume" in raw.columns:
        raw = raw[pd.to_numeric(raw["volume"], errors="coerce").fillna(0) > 0]
    # 过滤 ST/ST*
    if "name" in raw.columns:
        raw = raw[~raw["name"].str.contains("ST", case=False, na=False)]

    # 只保留精确重命名后的列（排除其余未改名的列，如"60日涨跌幅"等）
    keep_cols = [c for c in ("code", "name", "turnover", "vol_ratio", "change_pct", "pe") if c in raw.columns]
    result = raw[keep_cols].copy().reset_index(drop=True)
    for col in ("turnover", "vol_ratio", "change_pct", "pe"):
        if col in result.columns:
            result[col] = pd.to_numeric(result[col], errors="coerce").fillna(0)
    if "name" not in result.columns:
        result["name"] = ""

    _SNAPSHOT_FILE.parent.mkdir(parents=True, exist_ok=True)
    result.to_parquet(_SNAPSHOT_FILE, index=False)
    return result.to_dict("records")


def get_all_stocks_list() -> list[dict]:
    """封装层：兼容旧引用，内部调用 get_market_active_stocks。"""
    items = get_market_active_stocks()
    return [{"code": i["code"], "name": i["name"]} for i in items]


def get_pe_ratio(code: str) -> float | None:
    """获取股票市盈率（动态），优先从快照缓存读取，返回 None 表示无效。"""
    if _SNAPSHOT_FILE.exists():
        try:
            df = pd.read_parquet(_SNAPSHOT_FILE)
            if "pe" in df.columns:
                row = df[df["code"] == code]
                if not row.empty:
                    val = float(row.iloc[0]["pe"])
                    return val if val != 0 else None
        except Exception:
            pass
    # 回退：从个股信息接口获取
    try:
        info = ak.stock_individual_info_em(symbol=code)
        row = info[info["item"].str.contains("市盈率", na=False)]
        if not row.empty:
            val = float(row.iloc[0]["value"])
            return val if val != 0 else None
    except Exception:
        pass
    return None


def get_hs300_list() -> list[dict]:
    """获取沪深300当前成分股列表。"""
    try:
        df = ak.index_stock_cons_weight_csindex(symbol="000300")
        return [
            {"code": row["成分券代码"], "name": row["成分券名称"]}
            for _, row in df.iterrows()
        ]
    except Exception as e:
        raise RuntimeError(f"获取沪深300成分股失败: {e}")
