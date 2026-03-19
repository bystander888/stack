from __future__ import annotations

import pandas as pd

from sim_trader.context import Context
from sim_trader.data_provider import DataProvider
from sim_trader.utils import CsvRecorder


class ReplayScheduler:
    def __init__(self, provider: DataProvider, start_date: str, end_date: str) -> None:
        self.provider = provider
        self.start_date = start_date
        self.end_date = end_date
        self.trading_minutes = self.provider.get_trading_minutes(start_date, end_date)


class SimulationEngine:
    def __init__(
        self,
        context: Context,
        scheduler: ReplayScheduler,
        strategy_module,
        recorder: CsvRecorder,
    ) -> None:
        self.context = context
        self.scheduler = scheduler
        self.strategy = strategy_module
        self.recorder = recorder

    def run(self) -> None:
        self.strategy.initialize(self.context)

        for dt in self.scheduler.trading_minutes:
            self.on_bar(pd.Timestamp(dt))

    def on_bar(self, dt: pd.Timestamp) -> None:
        self.context.current_dt = dt
        self.context.broker.set_datetime(dt)
        self.context.portfolio.rollover_t1(dt.date())

        self._mark_to_market(dt)

        now_str = dt.strftime("%H:%M")
        sell_time = str(self.context.params.get("sell_time", "09:35"))
        buy_time = str(self.context.params.get("buy_time", "14:45"))
        after_close_time = str(self.context.params.get("after_close_time", "15:00"))

        if now_str == sell_time:
            self.strategy.sell_logic(self.context)
        if now_str == buy_time:
            self.strategy.buy_logic(self.context)

        self._mark_to_market(dt)

        if now_str == after_close_time:
            self.strategy.after_market_close(self.context)
            self.recorder.record_daily_snapshot(dt.date().isoformat(), self.context.portfolio)

    def _mark_to_market(self, dt: pd.Timestamp) -> None:
        codes = list(self.context.portfolio.positions.keys())
        if not codes:
            self.context.portfolio.refresh_total_value()
            return

        current = self.context.get_current_data(codes, dt)
        price_map = {
            row["code"]: float(row["last_price"])
            for _, row in current.iterrows()
            if pd.notna(row["last_price"])
        }
        self.context.portfolio.mark_to_market(price_map)
