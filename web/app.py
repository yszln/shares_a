"""Flask 网页服务：自选股/市场股双 Tab，每 10 秒自动刷新。

启动方式: python web/app.py
访问地址: http://localhost:5000
"""

import json
import sys
import threading
import traceback
from datetime import datetime
from pathlib import Path

# 将项目根目录加入 sys.path，确保导入 main/utils/risk 等模块
sys.path.insert(0, str(Path(__file__).parent.parent))

from flask import Flask, redirect, request, url_for

from main import analyze
from utils.data_fetcher import get_stock_name
from utils.watchlist_manager import add as wl_add
from utils.watchlist_manager import load as load_watchlist
from utils.watchlist_manager import remove as wl_remove

app = Flask(__name__)

SCAN_CACHE    = Path("data/scan_cache.json")
SETTINGS_FILE = Path("data/settings.json")

# 扫描状态（idle / running / error）
_scan_lock   = threading.Lock()
_scan_status = {"market": "idle", "watchlist": "idle"}
_scan_error  = {"market": "",    "watchlist": ""}

# ── 内联样式（黑白灰，无红绿色）────────────────────────────────
_CSS = """
* { box-sizing: border-box; margin: 0; padding: 0; }
body {
  font-family: "Courier New", monospace;
  background: #fff;
  color: #222;
  max-width: 960px;
  margin: 32px auto;
  padding: 0 20px;
  font-size: 14px;
}
h1 { font-size: 15px; font-weight: bold; margin-bottom: 4px; }
.meta { color: #666; font-size: 12px; margin-bottom: 16px; }
.tabs { margin-bottom: 12px; }
.tabs a {
  display: inline-block;
  text-decoration: none;
  color: #222;
  padding: 4px 14px;
  border: 1px solid #888;
  margin-right: 4px;
}
.tabs a.active { background: #222; color: #fff; }
.info { color: #555; font-size: 12px; margin-bottom: 8px; }
table { border-collapse: collapse; width: 100%; }
th {
  text-align: left;
  border-bottom: 2px solid #222;
  padding: 8px 10px;
  background: #f0f0f0;
  font-size: 13px;
}
td { padding: 7px 10px; border-bottom: none; vertical-align: top; }
/* 每个股票的主行与详情行共同构成一组，组间用粗线分隔 */
tr.main-row td { border-top: 2px solid #bbb; padding-top: 9px; }
tr.main-row:first-of-type td { border-top: none; }
a { color: #222; }
.add-form { margin-top: 18px; font-size: 13px; }
.add-form input {
  border: 1px solid #aaa;
  padding: 3px 6px;
  width: 110px;
  font-family: inherit;
}
.add-form button, .del-btn {
  padding: 3px 10px;
  border: 1px solid #aaa;
  background: #f5f5f5;
  cursor: pointer;
  font-family: inherit;
  font-size: 13px;
}
.del-btn { border: none; background: none; color: #888; cursor: pointer; }
.sub-table { width: auto; margin-top: 12px; }
.sub-table td { padding: 4px 14px 4px 0; border: none; }
.back { font-size: 12px; margin-bottom: 14px; display: block; }
.detail-row td {
  font-size: 11px;
  color: #777;
  padding: 2px 10px 10px 10px;
  border-bottom: none;
  background: #fafafa;
}
.toggle-off {
  padding: 3px 10px;
  border: 1px solid #aaa;
  background: #f5f5f5;
  cursor: pointer;
  font-family: inherit;
  font-size: 12px;
}
.toggle-on {
  padding: 3px 10px;
  border: 1px solid #555;
  background: #555;
  color: #fff;
  cursor: pointer;
  font-family: inherit;
  font-size: 12px;
}
.legend {
  font-size: 11px;
  color: #888;
  margin-bottom: 12px;
  padding: 4px 8px;
  border-left: 3px solid #ccc;
}
th a { text-decoration: none; color: inherit; }
"""


def _base_html(content: str, tab: str) -> str:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    tab_wl = "active" if tab == "watchlist" else ""
    tab_mk = "active" if tab == "market"    else ""
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta http-equiv="refresh" content="10">
  <title>A股技术面分析</title>
  <style>{_CSS}</style>
</head>
<body>
  <h1>A股技术面分析系统</h1>
  <p class="meta">更新时间: {now} &nbsp;·&nbsp; 10 秒后自动刷新</p>
  <div class="tabs">
    <a href="/?tab=watchlist" class="{tab_wl}">自选股</a>
    <a href="/?tab=market"    class="{tab_mk}">市场股</a>
  </div>
  <div class="legend">风险评分 0-100：数值越小风险越低 &nbsp;·&nbsp; 买入评分 0-100：数值越大越值得关注 &nbsp;·&nbsp; 市盈率：正值合理，负值代表亏损，≤30 为相对低估</div>
  {content}
</body>
</html>"""


def _pe_str(r: dict) -> str:
    pe = r.get("pe")
    if pe is None:
        return "---"
    if pe < 0:
        return f"亏损({pe:.0f})"
    return f"{pe:.1f}"


def _th_sort(label: str, col: str, sort_by: str, sort_order: str, tab: str) -> str:
    if sort_by == col:
        indicator  = " ▲" if sort_order == "asc" else " ▼"
        next_order = "desc" if sort_order == "asc" else "asc"
    else:
        indicator  = ""
        next_order = "asc" if col in ("risk", "pe") else "desc"
    return f'<th><a href="/?tab={tab}&sort={col}&order={next_order}">{label}{indicator}</a></th>'


def _sort_rows(rows_data: list, sort_by: str, sort_order: str) -> list:
    if not sort_by:
        return rows_data
    reverse = (sort_order == "desc")
    if sort_by == "risk":
        return sorted(rows_data, key=lambda r: r.get("risk", 999), reverse=reverse)
    if sort_by == "buy":
        return sorted(rows_data, key=lambda r: r.get("buy") if r.get("buy") is not None else -1, reverse=reverse)
    if sort_by == "pe":
        def _pe_key(r):
            pe = r.get("pe")
            return 99999 if (pe is None or pe <= 0) else pe
        return sorted(rows_data, key=_pe_key, reverse=reverse)
    return rows_data


def _detail_rows(r: dict, extra_col: bool = False) -> str:
    """生成列表内联详情行（小字），extra_col=True 时 colspan 多一列（含删除按钮列）。"""
    rs = r.get("risk_subs", {})
    bs = r.get("buy_subs", {})

    risk_part = (
        f'风险子项 &nbsp;'
        f'下跌:{rs.get("drop","?")} &nbsp;'
        f'波动:{rs.get("volatility","?")} &nbsp;'
        f'反转:{rs.get("reversal","?")} &nbsp;'
        f'流动性:{rs.get("liquidity","?")}'
    )

    buy_part = ""
    if r.get("buy") is not None:
        buy_part = (
            f' &nbsp;&nbsp;|&nbsp;&nbsp; 买入子项 &nbsp;'
            f'均线:{bs.get("bull_align","?")} &nbsp;'
            f'动量:{bs.get("momentum","?")} &nbsp;'
            f'超卖:{bs.get("oversold","?")} &nbsp;'
            f'量能:{bs.get("vol_breakout","?")} &nbsp;'
            f'突破:{bs.get("platform_breakout","?")}'
        )

    sig_part = ""
    active  = r.get("active_signals", [])
    bearish = r.get("bearish_signals", [])
    if active:
        sig_part += f' &nbsp;&nbsp;|&nbsp;&nbsp; 活跃: {"、".join(active)}'
    if bearish:
        sig_part += f' &nbsp;&nbsp;|&nbsp;&nbsp; 利空: {"、".join(bearish)}'

    span = 7 if extra_col else 6
    return (
        f'<tr class="detail-row">'
        f'<td colspan="{span}">{risk_part}{buy_part}{sig_part}</td>'
        f'</tr>'
    )


def _load_settings() -> dict:
    if SETTINGS_FILE.exists():
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            return json.load(f)
    return {"trend_filter": True}


def _save_settings(s: dict) -> None:
    SETTINGS_FILE.parent.mkdir(exist_ok=True)
    with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
        json.dump(s, f, ensure_ascii=False)


def _load_cache() -> dict:
    if SCAN_CACHE.exists():
        with open(SCAN_CACHE, encoding="utf-8") as f:
            return json.load(f)
    return {}


def _save_cache(data: dict) -> None:
    SCAN_CACHE.parent.mkdir(exist_ok=True)
    with open(SCAN_CACHE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, default=str)


def _run_market_scan() -> None:
    """后台线程：执行市场股扫描并写入缓存。"""
    with _scan_lock:
        if _scan_status["market"] == "running":
            return
        _scan_status["market"] = "running"
        _scan_error["market"]  = ""
    try:
        import config
        from main import scan as do_scan
        from utils.data_fetcher import get_hs300_list
        settings     = _load_settings()
        tf_on        = settings.get("trend_filter", True)
        market_items = get_hs300_list()
        results, passed = do_scan(market_items, check_trend=tf_on)
        with_buy = [r for r in results if r["buy"] is not None]
        with_buy.sort(key=lambda x: x["buy"], reverse=True)
        top_n = with_buy[: config.MARKET_SCAN_TOP_N]
        cache = _load_cache()
        cache["market"]        = top_n
        cache["market_total"]  = len(market_items)
        cache["market_passed"] = passed
        cache["market_ts"]     = datetime.now().isoformat()
        _save_cache(cache)
        _scan_status["market"] = "idle"
    except Exception as e:
        _scan_error["market"]  = traceback.format_exc()
        _scan_status["market"] = "error"


def _run_watchlist_scan() -> None:
    """后台线程：执行自选股扫描并写入缓存。"""
    with _scan_lock:
        if _scan_status["watchlist"] == "running":
            return
        _scan_status["watchlist"] = "running"
        _scan_error["watchlist"]  = ""
    try:
        from main import scan as do_scan
        items = load_watchlist()
        results, _ = do_scan(items, check_trend=False)
        cache = _load_cache()
        cache["watchlist"]    = results
        cache["watchlist_ts"] = datetime.now().isoformat()
        _save_cache(cache)
        _scan_status["watchlist"] = "idle"
    except Exception as e:
        _scan_error["watchlist"]  = traceback.format_exc()
        _scan_status["watchlist"] = "error"


def _decision_cell(r: dict) -> str:
    buy = r.get("buy")
    return r.get("decision", "---") if buy is not None else "---"


# ── 首页路由（自选股 / 市场股）──────────────────────────────────
@app.route("/", methods=["GET"])
def index():
    tab        = request.args.get("tab",   "watchlist")
    sort_by    = request.args.get("sort",  "")
    sort_order = request.args.get("order", "asc")

    if tab == "market":
        content = _render_market(sort_by, sort_order)
    else:
        content = _render_watchlist(sort_by, sort_order)

    return _base_html(content, tab)


def _render_watchlist(sort_by: str = "", sort_order: str = "asc") -> str:
    items = load_watchlist()
    cache = _load_cache()
    cache_map = {r["code"]: r for r in cache.get("watchlist", [])}
    ts = cache.get("watchlist_ts", "")

    status = _scan_status["watchlist"]
    if status == "running":
        btn_label, btn_cls, btn_disabled = "扫描中...", "toggle-off", 'disabled'
    elif status == "error":
        btn_label, btn_cls, btn_disabled = "扫描失败(点击重试)", "toggle-off", ''
    else:
        btn_label, btn_cls, btn_disabled = "扫描自选股", "toggle-off", ''
    scan_btn = (
        f'<form method="post" action="/watchlist/scan" style="display:inline">'
        f'<button type="submit" class="{btn_cls}" {btn_disabled}>{btn_label}</button></form>'
    )
    err_hint = ''
    if status == "error":
        err_hint = (
            f'<details style="display:inline;margin-left:8px">'
            f'<summary style="font-size:12px;color:#999;cursor:pointer">错误详情</summary>'
            f'<pre style="font-size:11px;color:#c00;white-space:pre-wrap;word-break:break-all;'
            f'max-width:900px;margin-top:4px">{_scan_error["watchlist"]}</pre></details>'
        )

    info = ""
    if ts:
        info = f'<p class="info" style="margin-bottom:8px">缓存时间: {ts[:16]} &nbsp;·&nbsp; {scan_btn}{err_hint}</p>'
    else:
        info = f'<p class="info" style="margin-bottom:8px">尚无扫描缓存，将实时计算（首次加载较慢） &nbsp;·&nbsp; {scan_btn}{err_hint}</p>'

    if not items:
        table_html = "<p>自选股列表为空，请在下方添加。</p>"
    else:
        # 先收集所有结果（错误行单独处理），再统一排序
        results    = []
        error_rows = ""
        for item in items:
            code = item["code"]
            name = item.get("name", "")
            r = cache_map.get(code)
            if r is None:
                try:
                    r = analyze(code)
                    r["name"] = name
                except Exception as e:
                    error_rows += (
                        f'<tr class="main-row"><td>{code}</td><td>{name}</td>'
                        f'<td colspan="4">获取失败: {e}</td>'
                        f'<td><form method="post" action="/watchlist/remove/{code}">'
                        f'<button class="del-btn" type="submit">删除</button></form></td></tr>'
                    )
                    continue
            results.append(r)

        results = _sort_rows(results, sort_by, sort_order)
        rows = error_rows
        for r in results:
            code    = r["code"]
            name    = r.get("name", "")
            buy_str = str(r["buy"]) if r.get("buy") is not None else "---"
            rows += (
                f'<tr class="main-row">'
                f'<td>{code}</td>'
                f'<td>{name}</td>'
                f'<td>{r["risk"]}</td>'
                f'<td>{buy_str}</td>'
                f'<td>{_pe_str(r)}</td>'
                f'<td>{_decision_cell(r)}</td>'
                f'<td><form method="post" action="/watchlist/remove/{code}">'
                f'<button class="del-btn" type="submit">删除</button></form></td>'
                f'</tr>'
                + _detail_rows(r, extra_col=True)
            )

        table_html = f"""
<table>
  <tr>
    <th>代码</th><th>名称</th>
    {_th_sort("风险评分", "risk", sort_by, sort_order, "watchlist")}
    {_th_sort("买入评分", "buy", sort_by, sort_order, "watchlist")}
    {_th_sort("市盈率", "pe", sort_by, sort_order, "watchlist")}
    <th>联合建议</th><th></th>
  </tr>
  {rows}
</table>"""

    add_form = """
<div class="add-form">
  <form method="post" action="/watchlist/add">
    添加自选股 &nbsp;
    代码: <input name="code" placeholder="000001" maxlength="6">
    &nbsp;
    <button type="submit">添加</button>
  </form>
</div>"""

    return info + table_html + add_form


def _render_market(sort_by: str = "", sort_order: str = "asc") -> str:
    cache    = _load_cache()
    settings = _load_settings()
    tf_on    = settings.get("trend_filter", True)

    rows_data = cache.get("market", [])
    total  = cache.get("market_total", "?")
    passed = cache.get("market_passed", "?")
    ts     = cache.get("market_ts", "")

    status_m = _scan_status["market"]
    if status_m == "running":
        sbtn_label, sbtn_cls, sbtn_disabled = "扫描中...", "toggle-off", 'disabled'
    elif status_m == "error":
        sbtn_label, sbtn_cls, sbtn_disabled = "扫描失败(点击重试)", "toggle-off", ''
    else:
        sbtn_label, sbtn_cls, sbtn_disabled = "扫描市场股", "toggle-off", ''
    scan_btn = (
        f'<form method="post" action="/market/scan" style="display:inline">'
        f'<button type="submit" class="{sbtn_cls}" {sbtn_disabled}>{sbtn_label}</button></form>'
    )
    err_hint = ''
    if status_m == "error":
        err_hint = (
            f'<details style="display:inline;margin-left:8px">'
            f'<summary style="font-size:12px;color:#999;cursor:pointer">错误详情</summary>'
            f'<pre style="font-size:11px;color:#c00;white-space:pre-wrap;word-break:break-all;'
            f'max-width:900px;margin-top:4px">{_scan_error["market"]}</pre></details>'
        )

    tf_label = "趋势过滤: 开" if tf_on else "趋势过滤: 关"
    tf_cls   = "toggle-on" if tf_on else "toggle-off"
    toggle_btn = (
        f'<form method="post" action="/settings/toggle-trend" style="display:inline">'
        f'<button type="submit" class="{tf_cls}">{tf_label}</button></form>'
    )

    info = (
        f'<p class="info" style="margin-bottom:6px">'
        f'本次扫描: {total} 只 &nbsp;→&nbsp; 趋势过滤通过: {passed} 只 &nbsp;→&nbsp; 展示 Top {len(rows_data)} 买入评分'
        + (f' &nbsp;·&nbsp; 缓存时间: {ts[:16]}' if ts else '')
        + f'</p><p style="margin-bottom:10px">{scan_btn}{err_hint} &nbsp; {toggle_btn}'
        + ('' if tf_on else ' &nbsp;<span style="font-size:12px;color:#999">已关闭趋势过滤，展示全部缓存结果</span>')
        + '</p>'
    )

    if not rows_data:
        return info + "<p>暂无数据，请先运行市场扫描命令。</p>"

    # 当开关关闭时，展示全部缓存；开启时只展示有买入评分的（默认行为）
    display = rows_data if not tf_on else [r for r in rows_data if r.get("buy") is not None]
    display = _sort_rows(display, sort_by, sort_order)

    rows = ""
    for r in display:
        buy_str = str(r["buy"]) if r.get("buy") is not None else "---"
        rows += (
            f'<tr class="main-row">'
            f'<td>{r["code"]}</td>'
            f'<td>{r.get("name","")}</td>'
            f'<td>{r["risk"]}</td>'
            f'<td>{buy_str}</td>'
            f'<td>{_pe_str(r)}</td>'
            f'<td>{_decision_cell(r)}</td>'
            f'</tr>'
            + _detail_rows(r, extra_col=False)
        )

    return info + f"""
<table>
  <tr>
    <th>代码</th><th>名称</th>
    {_th_sort("风险评分", "risk", sort_by, sort_order, "market")}
    {_th_sort("买入评分", "buy", sort_by, sort_order, "market")}
    {_th_sort("市盈率", "pe", sort_by, sort_order, "market")}
    <th>联合建议</th>
  </tr>
  {rows}
</table>"""


# ── 股票详情页 ───────────────────────────────────────────────────
@app.route("/stock/<code>")
def stock_detail(code: str):
    # 判断来源（市场股/自选股），决定是否做趋势过滤
    cache = _load_cache()
    market_codes = {r["code"] for r in cache.get("market", [])}
    is_market = code in market_codes

    # 股票名称（优先自选股，其次市场扫描缓存）
    wl_map = {i["code"]: i.get("name", "") for i in load_watchlist()}
    mk_map = {r2["code"]: r2.get("name", "") for r2 in cache.get("market", [])}
    name = wl_map.get(code) or mk_map.get(code) or ""

    # 是否应用趋势过滤：市场股 + 开关已开
    settings    = _load_settings()
    tf_on       = settings.get("trend_filter", True)
    check_trend = is_market and tf_on

    try:
        r = analyze(code, check_trend=check_trend)
    except Exception as e:
        return _base_html(f'<p class="back"><a href="/">← 返回</a></p><p>获取数据失败: {e}</p>', "watchlist"), 500

    buy_str = f'{r["buy"]} / 100  [{r["buy_subs"]["level"]}]' if r["buy"] is not None else "--- (趋势过滤未通过)"

    # 风险子项
    rs = r["risk_subs"]
    risk_rows = (
        f'<tr><td>综合风险评分</td><td><b>{r["risk"]} / 100</b></td></tr>'
        f'<tr><td>&nbsp;&nbsp;下跌风险</td><td>{rs["drop"]}</td></tr>'
        f'<tr><td>&nbsp;&nbsp;高波动风险</td><td>{rs["volatility"]}</td></tr>'
        f'<tr><td>&nbsp;&nbsp;趋势反转风险</td><td>{rs["reversal"]}</td></tr>'
        f'<tr><td>&nbsp;&nbsp;流动性风险</td><td>{rs["liquidity"]}</td></tr>'
    )

    # 买入子项
    buy_rows = f'<tr><td>综合买入评分</td><td><b>{buy_str}</b></td></tr>'
    if r["buy"] is not None:
        bs = r["buy_subs"]
        buy_rows += (
            f'<tr><td>&nbsp;&nbsp;均线多头排列</td><td>{bs["bull_align"]}</td></tr>'
            f'<tr><td>&nbsp;&nbsp;动量金叉</td><td>{bs["momentum"]}</td></tr>'
            f'<tr><td>&nbsp;&nbsp;超卖反弹</td><td>{bs["oversold"]}</td></tr>'
            f'<tr><td>&nbsp;&nbsp;量能突破</td><td>{bs["vol_breakout"]}</td></tr>'
            f'<tr><td>&nbsp;&nbsp;平台整理突破</td><td>{bs["platform_breakout"]}</td></tr>'
        )

    # 趋势过滤结论
    trend_row = ""
    if r["trend_pass"] is not None:
        trend_row = f'<tr><td>趋势过滤</td><td>{"通过" if r["trend_pass"] else "未通过"}</td></tr>'

    subs_table = f'<table class="sub-table">{risk_rows}{buy_rows}{trend_row}</table>'

    # 信号文字
    signals_html = ""
    if r["active_signals"]:
        signals_html += f'<p style="margin-top:14px"><b>活跃信号：</b>{"、".join(r["active_signals"])}</p>'
    if r["bearish_signals"]:
        signals_html += f'<p style="margin-top:6px"><b>利空信号：</b>{"、".join(r["bearish_signals"])}</p>'
    if r["buy"] is not None:
        signals_html += f'<p style="margin-top:6px"><b>联合建议：</b>{r["decision"]}</p>'

    content = (
        f'<a class="back" href="/">← 返回列表</a>'
        f'<h1>{code} {name} &nbsp;<span style="font-weight:normal;color:#555;font-size:12px">{r["date"]}</span></h1>'
        f'{subs_table}'
        f'{signals_html}'
    )

    tab = "market" if is_market else "watchlist"
    return _base_html(content, tab)


# ── 自选股管理路由 ───────────────────────────────────────────────
@app.route("/market/scan", methods=["POST"])
def market_scan():
    t = threading.Thread(target=_run_market_scan, daemon=True)
    t.start()
    return redirect(url_for("index", tab="market"))


@app.route("/watchlist/scan", methods=["POST"])
def watchlist_scan():
    t = threading.Thread(target=_run_watchlist_scan, daemon=True)
    t.start()
    return redirect(url_for("index", tab="watchlist"))


@app.route("/settings/toggle-trend", methods=["POST"])
def toggle_trend():
    s = _load_settings()
    s["trend_filter"] = not s.get("trend_filter", True)
    _save_settings(s)
    return redirect(url_for("index", tab="market"))


@app.route("/watchlist/add", methods=["POST"])
def watchlist_add():
    code = request.form.get("code", "").strip()
    if code:
        name = get_stock_name(code)
        wl_add(code, name)
    return redirect(url_for("index", tab="watchlist"))


@app.route("/watchlist/remove/<code>", methods=["POST"])
def watchlist_remove(code: str):
    wl_remove(code)
    return redirect(url_for("index", tab="watchlist"))


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=False)
