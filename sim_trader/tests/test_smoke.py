from __future__ import annotations

from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sim_trader import strategy_xianglong
from sim_trader.broker import Broker, CommissionConfig
from sim_trader.config import DEFAULT_CONFIG
from sim_trader.context import Context
from sim_trader.data_provider import CsvDataProvider
from sim_trader.portfolio import Portfolio
from sim_trader.scheduler import ReplayScheduler, SimulationEngine
from sim_trader.utils import CsvRecorder, ensure_dirs, setup_logger


def test_smoke_run() -> None:
    base_dir = Path(__file__).resolve().parents[1]
    data_dir = base_dir / "sample_data"
    out_dir = base_dir / "output" / "test_smoke"
    log_dir = base_dir / "logs"
    ensure_dirs([out_dir, log_dir])

    logger = setup_logger(log_dir / "test_smoke.log")
    provider = CsvDataProvider(data_dir)
    portfolio = Portfolio(cash=500_000)
    recorder = CsvRecorder(out_dir)

    broker = Broker(
        provider=provider,
        portfolio=portfolio,
        recorder=recorder,
        logger=logger,
        commission_config=CommissionConfig(
            open_commission=DEFAULT_CONFIG.open_commission,
            close_commission=DEFAULT_CONFIG.close_commission,
            close_tax=DEFAULT_CONFIG.close_tax,
            min_commission=DEFAULT_CONFIG.min_commission,
        ),
    )

    context = Context(provider=provider, broker=broker, portfolio=portfolio, logger=logger)
    scheduler = ReplayScheduler(provider, "2026-03-17", "2026-03-18")

    engine = SimulationEngine(context, scheduler, strategy_xianglong, recorder)
    engine.run()

    orders = out_dir / "orders.csv"
    trades = out_dir / "trades.csv"
    snapshots = out_dir / "daily_snapshots.csv"

    assert orders.exists()
    assert trades.exists()
    assert snapshots.exists()

    assert orders.read_text(encoding="utf-8").count("\n") >= 1
    assert snapshots.read_text(encoding="utf-8").count("\n") >= 3
