# A股技术面分析系统 - 从零开始使用教程

本项目用于对 A 股进行技术面分析，输出两类核心分数：
- 风险评分（`0-100`）：越低越安全
- 买入评分（`0-100`）：越高越值得关注

系统支持两种使用方式：
- 命令行（CLI）：单票分析、批量扫描、训练模型
- 网页端（Flask）：自选股/市场股查看、一键扫描、排序查看

---

## 1. 你将得到什么

完成本教程后，你可以：
1. 在本地成功安装并运行项目
2. 用命令行分析单只股票
3. 启动网页并管理自选股
4. 扫描沪深 300 市场股并查看 Top 结果
5. 理解主要缓存文件和配置项

---

## 2. 环境准备

## 2.1 必备软件

1. Windows 10/11
2. Python `3.10+`（推荐 3.10.x）
3. 可联网（首次运行需要从 AKShare 拉取数据）

## 2.2 进入项目目录

```powershell
cd c:\Users\HuWei\DevProject\shares_a
```

## 2.3 创建并激活虚拟环境

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

如果激活脚本被策略阻止，可先执行：

```powershell
Set-ExecutionPolicy -Scope Process RemoteSigned
.\.venv\Scripts\Activate.ps1
```

## 2.4 安装依赖

```powershell
python -m pip install --upgrade pip
pip install -r requirements.txt
```

依赖包含：`akshare`、`ta-lib-easy`、`lightgbm`、`flask`、`pyarrow` 等。

---

## 3. 第一次运行（快速验证）

## 3.1 单只股票分析

```powershell
python main.py --stock 000001
```

预期：终端输出风险评分、买入评分、子项评分、活跃/利空信号和联合建议。

## 3.2 启动网页服务

```powershell
python web/app.py
```

浏览器打开：`http://localhost:5000`

页面说明：
1. 自选股 Tab：可添加股票代码并查看详情
2. 市场股 Tab：可扫描沪深 300，并按评分/市盈率排序
3. 页面默认每 10 秒自动刷新

---

## 4. 常用命令（CLI）

## 4.1 分析单票

```powershell
python main.py --stock 600519
```

## 4.2 扫描自选股并写入缓存

```powershell
python main.py --scan-watchlist
```

说明：自选股来自根目录 `watchlist.json`。

## 4.3 扫描市场股（沪深 300）

```powershell
python main.py --scan-market
```

说明：
- 读取 `data/settings.json` 的趋势过滤开关
- 扫描后按买入评分降序，写入 Top N（默认 50）

## 4.4 训练模型（可选）

```powershell
python main.py --train
```

说明：训练耗时较长，建议在网络稳定、CPU空闲时执行。

---

## 5. 网页端使用流程（推荐）

1. 启动服务：`python web/app.py`
2. 打开 `http://localhost:5000`
3. 在“自选股”输入 6 位代码并添加
4. 点击“扫描自选股”查看最新评分
5. 切换“市场股”，点击“扫描市场股”
6. 点击表头进行排序：
   - 风险评分：低到高更稳健
   - 买入评分：高到低更关注
   - 市盈率：低到高更便宜（亏损/无值会靠后）

页面图例含义：
- 风险评分：越小风险越低
- 买入评分：越大越值得关注
- 市盈率：正值通常可比较估值，负值常见于亏损公司

---

## 6. 关键文件与目录

- `main.py`：命令行入口、单票分析、批量扫描
- `web/app.py`：Flask 网页服务
- `config.py`：核心参数（权重、线程数、TopN 等）
- `watchlist.json`：自选股列表
- `data/cache/*.parquet`：单票历史 K 线缓存
- `data/snapshot_cache.parquet`：市场快照缓存（约 30 分钟）
- `data/scan_cache.json`：扫描结果缓存
- `data/settings.json`：网页趋势过滤开关

---

## 7. 可调参数（进阶）

在 `config.py` 中可按需调整：
- `MARKET_SCAN_TOP_N`：市场股展示数量
- `SCAN_MAX_WORKERS`：并行扫描线程数
- `CACHE_TTL_HOURS`：历史数据缓存时长
- `RULE_WEIGHT` / `ML_WEIGHT`：规则与模型融合比例

建议：
1. 机器性能一般时，先将 `SCAN_MAX_WORKERS` 调到 `8`
2. 若数据刷新太慢，可适当降低缓存时间
3. 调参数后重启服务再观察效果

---

## 8. 常见问题排查

## 8.1 `ModuleNotFoundError`

原因：依赖未安装到当前 Python 环境。

处理：
```powershell
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## 8.2 网页打不开

1. 确认终端正在运行 `python web/app.py`
2. 确认访问 `http://localhost:5000`
3. 检查是否被本机防火墙或端口占用

## 8.3 首次扫描很慢

原因：首次会下载数据并建立缓存。

处理：
1. 属于正常现象，后续会明显加速
2. 保持网络通畅
3. 减少一次扫描的股票数量或线程数

## 8.4 市盈率显示 `---` 或亏损

说明：
- `---`：该票暂未获取到有效 PE
- `亏损(负值)`：公司盈利为负，动态市盈率为负

---

## 9. 风险提示

本项目仅用于技术研究与学习，不构成任何投资建议。实盘前请结合基本面、行业、仓位管理与风险控制独立决策。

---

## 10. 一键回顾（最短路径）

```powershell
cd c:\Users\HuWei\DevProject\shares_a
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python web/app.py
```

打开浏览器访问：`http://localhost:5000`
