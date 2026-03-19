from __future__ import annotations

import csv
import json
import logging
from pathlib import Path
from typing import Iterable, Sequence

from sim_trader.models import Order, Trade
from sim_trader.portfolio import Portfolio


def ensure_dirs(paths: Iterable[Path]) -> None:
    for path in paths:
        path.mkdir(parents=True, exist_ok=True)


def setup_logger(log_file: Path) -> logging.Logger:
    logger = logging.getLogger("sim_trader")
    logger.setLevel(logging.INFO)
    logger.propagate = False

    if logger.handlers:
        logger.handlers.clear()

    formatter = logging.Formatter("%(asctime)s | %(levelname)s | %(message)s")

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)

    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setFormatter(formatter)

    logger.addHandler(console_handler)
    logger.addHandler(file_handler)
    return logger


class CsvRecorder:
    def __init__(self, output_dir: Path) -> None:
        self.output_dir = output_dir
        ensure_dirs([output_dir])

        self.orders_path = output_dir / "orders.csv"
        self.trades_path = output_dir / "trades.csv"
        self.daily_path = output_dir / "daily_snapshots.csv"

        self._init_csv(
            self.orders_path,
            [
                "order_id",
                "dt",
                "code",
                "side",
                "requested_amount",
                "requested_value",
                "filled_price",
                "filled_amount",
                "commission",
                "tax",
                "status",
                "reason",
                "limit_price",
            ],
        )
        self._init_csv(
            self.trades_path,
            [
                "trade_id",
                "order_id",
                "dt",
                "code",
                "side",
                "amount",
                "price",
                "turnover",
                "commission",
                "tax",
            ],
        )
        self._init_csv(
            self.daily_path,
            ["date", "cash", "available_cash", "total_value", "positions"],
        )

    def _init_csv(self, path: Path, headers: Sequence[str]) -> None:
        if path.exists():
            path.unlink()
        with path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(headers)

    def record_order(self, order: Order) -> None:
        with self.orders_path.open("a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(
                [
                    order.order_id,
                    order.dt,
                    order.code,
                    order.side,
                    order.requested_amount,
                    f"{order.requested_value:.2f}",
                    f"{order.filled_price:.2f}",
                    order.filled_amount,
                    f"{order.commission:.2f}",
                    f"{order.tax:.2f}",
                    order.status,
                    order.reason,
                    "" if order.limit_price is None else f"{order.limit_price:.2f}",
                ]
            )

    def record_trade(self, trade: Trade) -> None:
        with self.trades_path.open("a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(
                [
                    trade.trade_id,
                    trade.order_id,
                    trade.dt,
                    trade.code,
                    trade.side,
                    trade.amount,
                    f"{trade.price:.2f}",
                    f"{trade.turnover:.2f}",
                    f"{trade.commission:.2f}",
                    f"{trade.tax:.2f}",
                ]
            )

    def record_daily_snapshot(self, date_str: str, portfolio: Portfolio) -> None:
        positions = portfolio.positions_to_list()
        with self.daily_path.open("a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(
                [
                    date_str,
                    f"{portfolio.cash:.2f}",
                    f"{portfolio.available_cash:.2f}",
                    f"{portfolio.total_value:.2f}",
                    json.dumps(positions, ensure_ascii=False),
                ]
            )
