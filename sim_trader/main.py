from __future__ import annotations

import argparse
import os
import socket
from pathlib import Path

from sim_trader import strategy_xianglong
from sim_trader.broker import Broker, CommissionConfig
from sim_trader.config import DEFAULT_CONFIG
from sim_trader.context import Context
from sim_trader.data_provider import CsvDataProvider, MultiSourceProvider
from sim_trader.portfolio import Portfolio
from sim_trader.scheduler import ReplayScheduler, SimulationEngine
from sim_trader.utils import CsvRecorder, ensure_dirs, setup_logger


def force_ipv4_only() -> None:
    """Force requests/urllib3 to resolve IPv4 first in current process."""
    origin_getaddrinfo = socket.getaddrinfo

    def ipv4_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
        result = origin_getaddrinfo(host, port, family, type, proto, flags)
        ipv4_result = [item for item in result if item[0] == socket.AF_INET]
        if ipv4_result:
            return ipv4_result
        return result

    socket.getaddrinfo = ipv4_getaddrinfo


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Minimal A-share local paper trading simulator")
    parser.add_argument(
        "--provider",
        choices=["csv", "web"],
        default=DEFAULT_CONFIG.provider,
        help="数据源: csv(本地样例，仅测试) / web(免费网页源多源容灾)",
    )
    parser.add_argument("--start-date", default=DEFAULT_CONFIG.start_date, help="回放开始日期, 例如 2026-03-17")
    parser.add_argument("--end-date", default=DEFAULT_CONFIG.end_date, help="回放结束日期, 例如 2026-03-18")
    parser.add_argument(
        "--data-dir",
        default=str(DEFAULT_CONFIG.data_dir),
        help="CSV 数据目录（provider=csv 时生效）",
    )
    parser.add_argument(
        "--web-cache-dir",
        default=str(DEFAULT_CONFIG.web_cache_dir),
        help="网页源真实缓存目录",
    )
    parser.add_argument(
        "--http-proxy",
        default="",
        help="HTTP 代理地址（可选，例如 http://127.0.0.1:7890）",
    )
    parser.add_argument(
        "--https-proxy",
        default="",
        help="HTTPS 代理地址（可选，例如 http://127.0.0.1:7890）",
    )
    parser.add_argument(
        "--prefer-ipv4",
        action="store_true",
        help="优先使用 IPv4（适用于海外网络下的链路问题）",
    )
    parser.add_argument("--initial-cash", default=DEFAULT_CONFIG.initial_cash, type=float, help="初始资金")
    return parser.parse_args()


def run() -> None:
    args = parse_args()

    if args.prefer_ipv4:
        force_ipv4_only()
    if args.http_proxy:
        os.environ["HTTP_PROXY"] = args.http_proxy
        os.environ["http_proxy"] = args.http_proxy
    if args.https_proxy:
        os.environ["HTTPS_PROXY"] = args.https_proxy
        os.environ["https_proxy"] = args.https_proxy

    log_dir = Path(DEFAULT_CONFIG.log_dir)
    output_dir = Path(DEFAULT_CONFIG.output_dir)
    ensure_dirs([log_dir, output_dir])

    logger = setup_logger(log_dir / "strategy.log")

    try:
        if args.provider == "web":
            provider = MultiSourceProvider(
                logger=logger,
                cache_dir=args.web_cache_dir,
                timeout=DEFAULT_CONFIG.request_timeout,
                max_retries=DEFAULT_CONFIG.source_retries,
                max_workers=DEFAULT_CONFIG.web_max_workers,
            )
        else:
            provider = CsvDataProvider(args.data_dir)
    except RuntimeError as exc:
        logger.error("provider_init_failed | provider=%s error=%s", args.provider, exc)
        return

    portfolio = Portfolio(cash=args.initial_cash)
    recorder = CsvRecorder(output_dir)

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
            slippage=DEFAULT_CONFIG.slippage,
        ),
    )

    context = Context(
        provider=provider,
        broker=broker,
        portfolio=portfolio,
        logger=logger,
    )

    scheduler = ReplayScheduler(provider, args.start_date, args.end_date)
    if not scheduler.trading_minutes:
        logger.error(
            "no_trading_minutes | provider=%s start_date=%s end_date=%s reason=%s",
            args.provider,
            args.start_date,
            args.end_date,
            getattr(provider, "get_market_data_error", lambda: "")(),
        )
        return

    if args.provider == "web":
        source_desc = (
            "sina->tencent->eastmoney "
            f"cache_dir={provider.cache_dir}"  # type: ignore[attr-defined]
        )
    else:
        source_desc = f"csv data_dir={args.data_dir}"

    logger.info(
        "Start replay | provider=%s source=%s start_date=%s end_date=%s initial_cash=%.2f",
        args.provider,
        source_desc,
        args.start_date,
        args.end_date,
        args.initial_cash,
    )

    engine = SimulationEngine(
        context=context,
        scheduler=scheduler,
        strategy_module=strategy_xianglong,
        recorder=recorder,
    )
    engine.run()

    logger.info(
        "Finished replay | cash=%.2f total_value=%.2f positions=%s",
        context.portfolio.cash,
        context.portfolio.total_value,
        context.portfolio.positions_to_list(),
    )


if __name__ == "__main__":
    run()
