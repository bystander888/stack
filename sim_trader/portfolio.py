from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Dict


@dataclass(slots=True)
class Position:
    code: str
    amount: int = 0
    sellable_amount: int = 0
    avg_cost: float = 0.0
    last_price: float = 0.0
    market_value: float = 0.0
    init_date: date | None = None


@dataclass(slots=True)
class Portfolio:
    cash: float
    available_cash: float = field(init=False)
    total_value: float = field(init=False)
    positions: Dict[str, Position] = field(default_factory=dict)

    _last_trading_date: date | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        self.available_cash = self.cash
        self.total_value = self.cash

    def rollover_t1(self, trading_date: date) -> None:
        if self._last_trading_date == trading_date:
            return
        for position in self.positions.values():
            position.sellable_amount = position.amount
        self._last_trading_date = trading_date

    def apply_buy(
        self,
        code: str,
        amount: int,
        price: float,
        commission: float,
        trade_date: date,
    ) -> None:
        total_cost = price * amount + commission
        self.cash -= total_cost
        self.available_cash = self.cash

        position = self.positions.get(code)
        if position is None:
            position = Position(code=code, init_date=trade_date)
            self.positions[code] = position

        old_cost = position.avg_cost * position.amount
        new_amount = position.amount + amount
        position.amount = new_amount
        position.avg_cost = (old_cost + price * amount) / new_amount
        position.last_price = price
        position.market_value = price * new_amount

        # T+1: 当天新买入的份额当天不可卖，所以不增加 sellable_amount。
        self.refresh_total_value()

    def apply_sell(
        self,
        code: str,
        amount: int,
        price: float,
        commission: float,
        tax: float,
    ) -> None:
        position = self.positions[code]

        proceeds = price * amount - commission - tax
        self.cash += proceeds
        self.available_cash = self.cash

        position.amount -= amount
        position.sellable_amount -= amount

        if position.amount > 0:
            position.last_price = price
            position.market_value = position.amount * price
        else:
            del self.positions[code]

        self.refresh_total_value()

    def mark_to_market(self, price_map: dict[str, float]) -> None:
        for code, position in self.positions.items():
            if code in price_map and price_map[code] > 0:
                position.last_price = price_map[code]
            position.market_value = position.last_price * position.amount
        self.refresh_total_value()

    def refresh_total_value(self) -> None:
        market_value = sum(pos.market_value for pos in self.positions.values())
        self.total_value = self.cash + market_value

    def position_amount(self, code: str) -> int:
        position = self.positions.get(code)
        return 0 if position is None else position.amount

    def positions_to_list(self) -> list[dict[str, float | str | int | None]]:
        data: list[dict[str, float | str | int | None]] = []
        for code, position in sorted(self.positions.items()):
            data.append(
                {
                    "code": code,
                    "amount": position.amount,
                    "sellable_amount": position.sellable_amount,
                    "avg_cost": round(position.avg_cost, 4),
                    "last_price": round(position.last_price, 4),
                    "market_value": round(position.market_value, 2),
                    "init_date": None if position.init_date is None else position.init_date.isoformat(),
                }
            )
        return data
