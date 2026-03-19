from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Optional


@dataclass(slots=True)
class LimitOrderStyle:
    limit_price: float


@dataclass(slots=True)
class Order:
    order_id: str
    dt: datetime
    code: str
    side: str
    requested_amount: int
    requested_value: float
    status: str
    filled_amount: int = 0
    filled_price: float = 0.0
    commission: float = 0.0
    tax: float = 0.0
    reason: str = ""
    limit_price: Optional[float] = None


@dataclass(slots=True)
class Trade:
    trade_id: str
    order_id: str
    dt: datetime
    code: str
    side: str
    amount: int
    price: float
    turnover: float
    commission: float
    tax: float
