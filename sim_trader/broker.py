from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import pandas as pd

from sim_trader.data_provider import DataProvider
from sim_trader.models import LimitOrderStyle, Order, Trade
from sim_trader.portfolio import Portfolio
from sim_trader.utils import CsvRecorder


@dataclass(slots=True)
class CommissionConfig:
    open_commission: float
    close_commission: float
    close_tax: float
    min_commission: float
    slippage: float = 0.0


class Broker:
    def __init__(
        self,
        provider: DataProvider,
        portfolio: Portfolio,
        recorder: CsvRecorder,
        logger,
        commission_config: CommissionConfig,
    ) -> None:
        self.provider = provider
        self.portfolio = portfolio
        self.recorder = recorder
        self.logger = logger
        self.commission = commission_config

        self.current_dt: pd.Timestamp | None = None
        self._order_seq = 1
        self._trade_seq = 1

    def set_datetime(self, dt: pd.Timestamp) -> None:
        self.current_dt = pd.Timestamp(dt)

    def order(self, code: str, amount: int, style: Optional[LimitOrderStyle] = None) -> Order:
        if self.current_dt is None:
            raise RuntimeError("Broker datetime not set.")

        code = str(code).zfill(6)
        side = "BUY" if amount > 0 else "SELL"
        request_amount = abs(int(amount))

        order = Order(
            order_id=self._next_order_id(),
            dt=self.current_dt.to_pydatetime(),
            code=code,
            side=side,
            requested_amount=request_amount,
            requested_value=0.0,
            status="REJECTED",
            limit_price=None if style is None else style.limit_price,
        )

        if amount == 0:
            order.reason = "zero_amount"
            self._log_order(order)
            return order

        current = self.provider.get_current_data([code], self.current_dt)
        if current.empty:
            order.reason = "no_market_data"
            self._log_order(order)
            return order

        row = current.iloc[0]
        current_price = float(row["last_price"]) if pd.notna(row["last_price"]) else 0.0
        if current_price <= 0:
            order.reason = "invalid_price"
            self._log_order(order)
            return order

        order.requested_value = current_price * request_amount

        if bool(row["paused"]):
            order.reason = "paused"
            self._log_order(order)
            return order

        upper_limit = float(row["upper_limit"])
        lower_limit = float(row["lower_limit"])
        # 当前最小版统一用 pre_close 的 10% 涨跌停。
        # 未来可在此按主板/创业板/科创板/北交所拆分不同限制规则。

        if amount > 0:
            request_amount = (request_amount // 100) * 100
            if request_amount <= 0:
                order.reason = "buy_lot_must_be_100"
                order.requested_amount = 0
                order.requested_value = 0.0
                self._log_order(order)
                return order

            order.requested_amount = request_amount
            order.requested_value = current_price * request_amount

            if current_price >= upper_limit:
                order.reason = "hit_upper_limit"
                self._log_order(order)
                return order

            if style is not None and style.limit_price < current_price:
                order.reason = "buy_limit_not_reached"
                self._log_order(order)
                return order

            commission = self._calc_commission("BUY", current_price, request_amount)
            total_cost = current_price * request_amount + commission

            if total_cost > self.portfolio.available_cash + 1e-9:
                order.reason = "insufficient_cash"
                self._log_order(order)
                return order

            self.portfolio.apply_buy(
                code=code,
                amount=request_amount,
                price=current_price,
                commission=commission,
                trade_date=self.current_dt.date(),
            )

            order.status = "FILLED"
            order.filled_amount = request_amount
            order.filled_price = current_price
            order.commission = commission

            trade = self._make_trade(order)
            self._log_trade(trade)
            self._log_order(order)
            return order

        sell_amount = request_amount
        position = self.portfolio.positions.get(code)
        if position is None or position.amount <= 0:
            order.reason = "no_position"
            self._log_order(order)
            return order

        if sell_amount > position.sellable_amount:
            order.reason = "not_enough_sellable_amount_t1"
            self._log_order(order)
            return order

        if current_price <= lower_limit:
            order.reason = "hit_lower_limit"
            self._log_order(order)
            return order

        if style is not None and style.limit_price > current_price:
            order.reason = "sell_limit_not_reached"
            self._log_order(order)
            return order

        commission = self._calc_commission("SELL", current_price, sell_amount)
        tax = current_price * sell_amount * self.commission.close_tax

        self.portfolio.apply_sell(
            code=code,
            amount=sell_amount,
            price=current_price,
            commission=commission,
            tax=tax,
        )

        order.status = "FILLED"
        order.filled_amount = sell_amount
        order.filled_price = current_price
        order.commission = commission
        order.tax = tax

        trade = self._make_trade(order)
        self._log_trade(trade)
        self._log_order(order)
        return order

    def order_value(
        self, code: str, value: float, style: Optional[LimitOrderStyle] = None
    ) -> Order:
        if self.current_dt is None:
            raise RuntimeError("Broker datetime not set.")

        code = str(code).zfill(6)
        if value == 0:
            return self.order(code, 0, style=style)

        current = self.provider.get_current_data([code], self.current_dt)
        if current.empty or pd.isna(current.iloc[0]["last_price"]):
            return self.order(code, 0, style=style)

        price = float(current.iloc[0]["last_price"])
        raw_amount = int(abs(value) / price)
        amount = raw_amount if value > 0 else -raw_amount
        return self.order(code, amount, style=style)

    def order_target(
        self, code: str, target_amount: int, style: Optional[LimitOrderStyle] = None
    ) -> Order:
        code = str(code).zfill(6)
        current_amount = self.portfolio.position_amount(code)
        delta = int(target_amount) - current_amount
        return self.order(code, delta, style=style)

    def _next_order_id(self) -> str:
        order_id = f"O{self._order_seq:08d}"
        self._order_seq += 1
        return order_id

    def _next_trade_id(self) -> str:
        trade_id = f"T{self._trade_seq:08d}"
        self._trade_seq += 1
        return trade_id

    def _calc_commission(self, side: str, price: float, amount: int) -> float:
        turnover = price * amount
        if side == "BUY":
            return max(turnover * self.commission.open_commission, self.commission.min_commission)
        return max(turnover * self.commission.close_commission, self.commission.min_commission)

    def _make_trade(self, order: Order) -> Trade:
        turnover = order.filled_price * order.filled_amount
        return Trade(
            trade_id=self._next_trade_id(),
            order_id=order.order_id,
            dt=order.dt,
            code=order.code,
            side=order.side,
            amount=order.filled_amount,
            price=order.filled_price,
            turnover=turnover,
            commission=order.commission,
            tax=order.tax,
        )

    def _log_order(self, order: Order) -> None:
        self.recorder.record_order(order)
        self.logger.info(
            "订单 | time=%s code=%s side=%s req_amount=%s req_value=%.2f filled_price=%.2f filled_amount=%s commission=%.2f tax=%.2f status=%s reason=%s",
            order.dt,
            order.code,
            order.side,
            order.requested_amount,
            order.requested_value,
            order.filled_price,
            order.filled_amount,
            order.commission,
            order.tax,
            order.status,
            order.reason,
        )

    def _log_trade(self, trade: Trade) -> None:
        self.recorder.record_trade(trade)
        self.logger.info(
            "成交 | time=%s code=%s side=%s price=%.2f amount=%s turnover=%.2f commission=%.2f tax=%.2f",
            trade.dt,
            trade.code,
            trade.side,
            trade.price,
            trade.amount,
            trade.turnover,
            trade.commission,
            trade.tax,
        )
