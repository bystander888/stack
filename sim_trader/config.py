from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent


@dataclass(slots=True)
class AppConfig:
    provider: str = "web"
    data_dir: Path = BASE_DIR / "sample_data"
    web_cache_dir: Path = BASE_DIR / "cache" / "web_real"
    log_dir: Path = BASE_DIR / "logs"
    output_dir: Path = BASE_DIR / "output"
    start_date: str = "2026-03-17"
    end_date: str = "2026-03-18"
    initial_cash: float = 1_000_000.0
    request_timeout: float = 5.0
    source_retries: int = 2
    web_max_workers: int = 8

    min_cap: float = 50.0
    max_cap: float = 200.0
    min_change: float = 2.5
    max_change: float = 5.5
    min_turnover: float = 4.0
    max_turnover: float = 12.0
    min_volume_ratio: float = 1.2
    min_profit_ratio: float = 70.0
    ma_window: int = 20
    chip_window: int = 60
    volume_ratio_window: int = 5
    max_positions: int = 3
    next_new_days: int = 90
    sci_tech_limit_buffer: float = 1.05

    w_change: float = 0.25
    w_turnover: float = 0.25
    w_volume_ratio: float = 0.25
    w_profit_ratio: float = 0.25

    sell_time: str = "09:35"
    buy_time: str = "14:45"
    after_close_time: str = "15:00"
    trading_minutes_per_day: int = 240

    open_commission: float = 0.0000854
    close_commission: float = 0.0000854
    close_tax: float = 0.0001
    min_commission: float = 5.0
    slippage: float = 0.0


DEFAULT_CONFIG = AppConfig()
