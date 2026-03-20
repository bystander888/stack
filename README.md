# sim_trader: 免费网页源多源容灾版 A 股本地模拟盘

这是一个分钟级驱动的本地 A 股模拟盘，目标是：

- 使用真实网页抓取数据
- 不伪造行情
- 不依赖 JQData / AKShare 作为主路径
- 保持分钟级事件驱动
- 不做 UI
- 优先可运行、可查、可解释

当前真实数据主路径是：

1. 新浪 `Sina`
2. 腾讯 `Tencent`
3. 东方财富 `Eastmoney`

其中：

- 分钟线 / 日线优先走 `Sina -> Tencent -> Eastmoney`
- 证券列表优先走 `Sina` 全市场分页，再尽量用 `Eastmoney` 补上市日期
- 流通市值 / 换手率优先走 `Sina -> Eastmoney`
- 任一源失败后会立刻记录日志并切换到下一个源
- 所有源都失败且没有真实缓存时，本轮跳过交易

## 目录结构

```text
/home/wby/stack
├── .env.example
├── README.md
├── requirements.txt
├── requirements-real.txt
└── sim_trader/
    ├── broker.py
    ├── config.py
    ├── context.py
    ├── data_provider.py
    ├── logs/
    ├── main.py
    ├── models.py
    ├── output/
    ├── portfolio.py
    ├── sample_data/
    ├── scheduler.py
    ├── tests/
    ├── strategy_xianglong.py
    └── utils.py
```

## 核心设计

- 市场推进方式：`for dt in trading_minutes: engine.on_bar(dt)`
- `09:35` 执行卖出逻辑
- `14:45` 执行买入逻辑
- `15:00` 执行收盘快照
- 所有成交价统一使用当前分钟 bar 的 `close`
- `get_current_data()` 仅作为兼容层，由当前分钟 bar + 日线元数据 + 同步字段推导
- `sample_data` 只给本地 smoke test，不参与真实网页数据路径

## 数据层

当前真实数据层是 `MultiSourceProvider`，内含：

- `SinaProvider`
- `TencentProvider`
- `EastmoneyProvider`

统一提供：

- `get_trading_days(start_date, end_date)`
- `get_all_securities(date)`
- `get_daily_price(codes, end_date, count)`
- `get_minute_price(codes, dt)`
- `get_minute_bars(codes, end_dt, count)`
- `get_fundamentals(codes, date)`
- `get_trading_minutes(start_date, end_date)`
- `get_current_data(codes, dt)`

### 字段来源

- 证券列表：优先 `Sina` 全市场分页，`Eastmoney` 负责补充 `start_date`
  - `code`
  - `display_name`
  - `start_date`
  - `end_date`
  - `is_st`

- 日线：优先 `Sina`，失败切 `Tencent`，再切 `Eastmoney`
  - `code`
  - `date`
  - `open`
  - `high`
  - `low`
  - `close`
  - `pre_close`
  - `volume`

- 分钟线：优先 `Sina`，失败切 `Tencent`，再切 `Eastmoney`
  - `code`
  - `datetime`
  - `open`
  - `high`
  - `low`
  - `close`
  - `volume`

- 基础面/辅助字段：优先 `Sina`，失败切 `Eastmoney`
  - `circulating_market_cap`
  - `turnover_ratio`

说明：

- `Sina` 的全市场证券列表本身不稳定提供上市日期
- 因此系统会优先用 `Sina` 拿全量股票代码，再尽量用 `Eastmoney` 回填 `start_date`
- 若某些股票当下仍缺少 `start_date`，策略不会直接误删，而是改用真实日线历史长度判断是否属于次新股

## 分钟数据实现

系统按两层方式处理分钟数据：

### 方案 A：直接解析网页源分钟线

当前主路径优先使用网页源自带分钟序列：

- 新浪 1 分钟 K 线
- 腾讯 1 分钟 K 线
- 东方财富分钟 K 线（作为第三层容灾）

### 方案 B：真实快照本地聚合

如果某个分钟接口失败，但抓到了同一股票的真实快照，系统允许把连续真实快照在内存中聚合为 1 分钟 bar：

- `open`：该分钟第一个快照价
- `high`：该分钟快照最高价
- `low`：该分钟快照最低价
- `close`：该分钟最后一个快照价
- `volume`：累计成交量差分

说明：

- 只有真实抓取快照才允许参与聚合
- 不会用 `sample_data` 伪造分钟线
- 如果既没有直接分钟线，也没有真实快照累计，本轮就跳过交易

## 真实缓存

真实缓存目录默认在：

- `sim_trader/cache/web_real`

缓存内容包括：

- `metadata/`：证券列表、市场快照、交易日
- `daily/`：单股票日线缓存
- `minute/`：单股票单日分钟线缓存

缓存规则：

- 在线抓取成功后会落盘
- 缓存命中会写日志 `cache_hit`
- 在线抓取失败但本地存在真实缓存时，会写 `cache_fallback`
- 没有真实缓存时，不会回退到假数据

### 缓存覆盖率诊断

可以直接运行：

```bash
python -m sim_trader.cache_coverage_report
```

或指定日期：

```bash
python -m sim_trader.cache_coverage_report --date 2026-03-18
```

脚本会按日期输出：

- `securities_rows`
- `fundamentals_rows`
- `snapshot_rows`
- `minute_files`
- `minute_codes`
- `minute_rows`
- `daily_codes`
- 各层相对证券池的覆盖率
- `notes` 缺失摘要

## 如何尽量导入更多股票

- 当前全市场证券列表主入口已经改成 `Sina` 的全市场分页接口，不再被 `Eastmoney` 首页 100 条限制
- `Eastmoney` 仍然会在可用时补充上市日期等字段
- 系统会把“本次成功抓到的证券列表/基础面 + 你本地已有的真实缓存”按股票代码合并
- 同一天多跑几次，`securities_YYYYMMDD.csv` 和 `fundamentals_YYYYMMDD.csv` 会逐步补齐

建议：

- 优先跑当日 `--provider web`
- 海外网络下尽量配代理并加 `--prefer-ipv4`
- 观察日志中的 `source_success | provider=web source=sina dataset=security_list`
- 检查 `sim_trader/cache/web_real/metadata/securities_YYYYMMDD.csv` 的行数是否在增长
- 如果你要做历史日期回放，先尽量在当天把真实快照和分钟线缓存下来

## 策略规则

买入筛选顺序：

1. Step1 基础过滤
- 全市场股票
- 去掉 ST
- 去掉停牌
- 去掉次新股
- 流通市值限定在 `50 ~ 200` 亿元

2. Step2 趋势过滤
- 当前价大于 `MA20`

3. Step3 指标过滤
- 涨幅 `2.5% ~ 5.5%`
- 换手率 `4% ~ 12%`
- 量比 `> 1.2`
- 获利盘比例 `> 70%`

4. Step4 排序
- 只取 Top 3
- 排序分数：
- `ranking_score = w_change * n_change + w_turnover * n_turnover + w_volume_ratio * n_volume_ratio + w_profit_ratio * n_profit_ratio`

卖出逻辑：

- 每日 `09:35` 对当前持仓执行清仓
- 遵守 T+1 和跌停限制

## 量比近似算法

当前量比是分钟驱动下的明确近似，不是盘口级实时量比：

```text
volume_ratio =
    current_cum_volume /
    (avg_5d_volume * elapsed_minutes / 240)
```

其中：

- `current_cum_volume`：当日从开盘到当前分钟的累计分钟成交量
- `avg_5d_volume`：过去 5 个完整交易日的日均成交量
- `elapsed_minutes`：当前时点已走过的交易分钟数
- `240`：A 股标准日内交易分钟数

说明：

- 这是近似算法，代码和日志里都已显式说明
- 不是 silent fallback

## 运行限制与跳过交易条件

这套网页源方案是“真实数据优先”的，所以会有明确边界：

1. 免费网页源分钟历史通常只对最近日内更友好
- 如果你要回放更早的分钟数据，通常依赖你之前已经真实抓取并缓存过的数据

2. 对历史日期，如果没有同日真实缓存：
- 证券列表可能不可用
- 同日换手率/流通市值可能不可用
- 分钟线可能不可用
- 系统会跳过交易，而不是补假数据

3. 以下情况会明确记录并跳过：
- 全部源失败
- 分钟线缺失
- 关键字段缺失
- 无真实缓存

## 配置参数

实际配置见 [config.py](/home/wby/stack/sim_trader/config.py)，默认值包括：

```python
provider = "web"
web_cache_dir = BASE_DIR / "cache" / "web_real"
request_timeout = 5.0
source_retries = 2
web_max_workers = 8

min_cap = 50.0
max_cap = 200.0
min_change = 2.5
max_change = 5.5
min_turnover = 4.0
max_turnover = 12.0
min_volume_ratio = 1.2
min_profit_ratio = 70.0
ma_window = 20
chip_window = 60
volume_ratio_window = 5
max_positions = 3
next_new_days = 90
sci_tech_limit_buffer = 1.05
close_tax = 0.0001
open_commission = 0.0000854
close_commission = 0.0000854
min_commission = 5.0
w_change = 0.25
w_turnover = 0.25
w_volume_ratio = 0.25
w_profit_ratio = 0.25
```

说明：

- `source_retries = 2` 表示每个源最多尝试 2 次，也就是“初始请求 + 1 次重试”
- 不会做长时间 sleep 累积

## 交易规则

- 买卖双向佣金：`0.0000854`
- 卖出印花税：`0.0001`
- 最低佣金：`5`
- 不使用免五
- 买入按 `100` 股整数倍
- T+1：当天买入当天不可卖
- 涨跌停约束：
- `current_price >= upper_limit` 时买单不成交
- `current_price <= lower_limit` 时卖单不成交
- 科创板 `688/689` 买入使用 `1.05` 保护限价单

## 安装与运行

安装依赖：

```bash
cd /home/wby/stack
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

如果你在英国或其他海外网络环境，建议先配置代理，示例见 [`.env.example`](/home/wby/stack/.env.example)。

运行真实网页源版本：

```bash
cd /home/wby/stack
source .venv/bin/activate
python -m sim_trader.main \
  --provider web \
  --start-date 2026-03-19 \
  --end-date 2026-03-19 \
  --web-cache-dir /home/wby/stack/sim_trader/cache/web_real \
  --prefer-ipv4
```

本地 smoke test 仍然保留 CSV 版本：

```bash
python -m sim_trader.main \
  --provider csv \
  --start-date 2026-03-17 \
  --end-date 2026-03-18
```

## 日志与输出

控制台与文件日志：

- `sim_trader/logs/strategy.log`

CSV 输出：

- `sim_trader/output/orders.csv`
- `sim_trader/output/trades.csv`
- `sim_trader/output/daily_snapshots.csv`

日志会记录：

- 数据源日志：
- `source_request`
- `source_success`
- `source_failed`
- `cache_hit`
- `cache_miss`
- `cache_fallback`

- 策略日志：
- 基础过滤 / 趋势过滤 / 指标过滤 / Top3 排序结果

- 订单日志：
- 下单时间
- 股票代码
- 成交价
- 成交数量
- 手续费
- 印花税
- 未成交原因

- 每日快照：
- 日期
- cash
- total_value
- positions

## 测试

```bash
cd /home/wby/stack
source .venv/bin/activate
pytest -q sim_trader/tests/test_smoke.py
```

## 这次改了什么

新增：

- `SinaProvider`
- `TencentProvider`
- `EastmoneyProvider`
- `MultiSourceProvider`
- 真实缓存目录 `cache/web_real`
- 快照聚合分钟 bar 兜底逻辑

移除主路径：

- `JQDataProvider`
- `jqdatasdk` 依赖
- JQData 账号环境变量

保留不动或只做极小兼容：

- `broker.py`
- `portfolio.py`
- `scheduler.py`
- `context.py`
- `strategy_xianglong.py` 只保留了极小兼容修改，主筛选顺序、Top3 排序、09:35 清仓逻辑都没被破坏
