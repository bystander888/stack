from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from sim_trader.broker import Broker
from sim_trader.data_provider import DataProvider
from sim_trader.models import LimitOrderStyle, Order
from sim_trader.portfolio import Portfolio


@dataclass(slots=True)
class Context:
    provider: DataProvider
    broker: Broker
    portfolio: Portfolio
    logger: Any

    current_dt: pd.Timestamp | None = None
    params: dict[str, Any] = field(default_factory=dict)

    def get_trading_days(self, start_date: str, end_date: str) -> list[pd.Timestamp]:
        return self.provider.get_trading_days(start_date, end_date)

    def get_all_securities(self, date: str | pd.Timestamp) -> pd.DataFrame:
        return self.provider.get_all_securities(date)

    def get_current_data(self, codes: list[str], dt: pd.Timestamp | None = None) -> pd.DataFrame:
        use_dt = self._ensure_dt(dt)
        return self.provider.get_current_data(codes, use_dt)

    def get_daily_price(
        self, codes: list[str], end_date: str | pd.Timestamp | None = None, count: int = 1
    ) -> pd.DataFrame:
        if end_date is None:
            end_date = self._ensure_dt(None).normalize()
        return self.provider.get_daily_price(codes, end_date, count)

    def get_minute_price(self, codes: list[str], dt: pd.Timestamp | None = None) -> pd.DataFrame:
        use_dt = self._ensure_dt(dt)
        return self.provider.get_minute_price(codes, use_dt)

    def get_minute_bars(
        self, codes: list[str], end_dt: pd.Timestamp | None = None, count: int = 1
    ) -> pd.DataFrame:
        use_dt = self._ensure_dt(end_dt)
        return self.provider.get_minute_bars(codes, use_dt, count)

    def get_fundamentals(
        self, codes: list[str], date: str | pd.Timestamp | None = None
    ) -> pd.DataFrame:
        if date is None:
            date = self._ensure_dt(None).normalize()
        return self.provider.get_fundamentals(codes, date)

    def order(self, code: str, amount: int, style: LimitOrderStyle | None = None) -> Order:
        return self.broker.order(code, amount, style=style)

    def order_value(self, code: str, value: float, style: LimitOrderStyle | None = None) -> Order:
        return self.broker.order_value(code, value, style=style)

    def order_target(self, code: str, target_amount: int, style: LimitOrderStyle | None = None) -> Order:
        return self.broker.order_target(code, target_amount, style=style)

    def is_market_data_available(self) -> bool:
        checker = getattr(self.provider, "is_market_data_available", None)
        if callable(checker):
            try:
                return bool(checker())
            except Exception:
                return False
        return True

    def get_market_data_error(self) -> str:
        getter = getattr(self.provider, "get_market_data_error", None)
        if callable(getter):
            try:
                return str(getter() or "")
            except Exception:
                return ""
        return ""

    def log_portfolio(self, tag: str) -> None:
        positions = self.portfolio.positions_to_list()
        self.logger.info(
            "策略运行 | tag=%s dt=%s cash=%.2f total_value=%.2f positions=%s",
            tag,
            self.current_dt,
            self.portfolio.cash,
            self.portfolio.total_value,
            json.dumps(positions, ensure_ascii=False),
        )

    def _ensure_dt(self, dt: pd.Timestamp | None) -> pd.Timestamp:
        if dt is not None:
            return pd.Timestamp(dt)
        if self.current_dt is None:
            raise RuntimeError("Context.current_dt is None.")
        return self.current_dt
