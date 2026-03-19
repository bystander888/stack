# Codex Prompt For macOS

请在 macOS 上从零接手并完整执行这个项目，不要要求用户手动做任何环境配置。你需要自己检查、安装、创建和运行所需环境，并在最后给出明确结果。

目标：

1. 在当前 macOS 机器上把项目跑起来
2. 不要求用户手动安装 Python、venv、依赖或执行任何环境准备
3. 使用项目自己的本地虚拟环境 `.venv`
4. 优先执行项目当前默认配置，不额外展开代理设置，不讨论数据源选择
5. 跑完后给出最终可复用命令，以及日志/输出文件位置

执行要求：

1. 先检查基础工具是否存在：
   - `git`
   - `python3`
   - `pip`
   - `venv`

2. 如果 `python3` 不存在：
   - 先检查 `brew`
   - 如果 `brew` 不存在，使用官方非交互方式安装 Homebrew
   - 然后使用 Homebrew 安装 Python 3

3. 进入项目目录后执行：
   - 创建 `.venv`
   - 激活 `.venv`
   - 安装 `requirements.txt`

4. 安装完成后先做基础验证：
   - `python3 -m py_compile sim_trader/*.py`
   - `pytest -q sim_trader/tests/test_smoke.py`

5. 验证通过后运行项目：
   - 优先使用项目默认参数
   - 如需指定日期，仅指定 `--start-date` 和 `--end-date`
   - 不额外展开代理配置
   - 不额外解释数据源切换策略

6. 如果运行失败：
   - 自己查看报错
   - 继续修复直到能跑通
   - 除非遇到系统级硬阻塞，否则不要把问题抛给用户

7. 最终输出必须包含：
   - 你实际执行过的关键命令
   - 是否成功通过测试
   - 是否成功启动项目
   - 最终使用的运行命令
   - 日志文件位置
   - 输出文件位置

建议执行命令顺序：

```bash
cd /path/to/stack

if ! command -v python3 >/dev/null 2>&1; then
  if ! command -v brew >/dev/null 2>&1; then
    NONINTERACTIVE=1 /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
  fi
  brew install python
fi

python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt

python3 -m py_compile sim_trader/*.py
pytest -q sim_trader/tests/test_smoke.py

python -m sim_trader.main --start-date 2026-03-19 --end-date 2026-03-19
```

运行成功后，请明确告诉用户查看这些文件：

- `sim_trader/logs/strategy.log`
- `sim_trader/output/orders.csv`
- `sim_trader/output/trades.csv`
- `sim_trader/output/daily_snapshots.csv`

如果你发现项目根目录不是仓库目录，请先自行定位到包含 `sim_trader/main.py` 的目录再执行。
