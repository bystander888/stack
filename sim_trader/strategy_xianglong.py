from __future__ import annotations

import pandas as pd

from sim_trader.config import DEFAULT_CONFIG
from sim_trader.models import LimitOrderStyle


def initialize(context) -> None:
    context.params.update(
        {
            "min_cap": DEFAULT_CONFIG.min_cap,
            "max_cap": DEFAULT_CONFIG.max_cap,
            "min_change": DEFAULT_CONFIG.min_change,
            "max_change": DEFAULT_CONFIG.max_change,
            "min_turnover": DEFAULT_CONFIG.min_turnover,
            "max_turnover": DEFAULT_CONFIG.max_turnover,
            "min_volume_ratio": DEFAULT_CONFIG.min_volume_ratio,
            "min_profit_ratio": DEFAULT_CONFIG.min_profit_ratio,
            "ma_window": DEFAULT_CONFIG.ma_window,
            "chip_window": DEFAULT_CONFIG.chip_window,
            "volume_ratio_window": DEFAULT_CONFIG.volume_ratio_window,
            "max_positions": DEFAULT_CONFIG.max_positions,
            "next_new_days": DEFAULT_CONFIG.next_new_days,
            "sci_tech_limit_buffer": DEFAULT_CONFIG.sci_tech_limit_buffer,
            "w_change": DEFAULT_CONFIG.w_change,
            "w_turnover": DEFAULT_CONFIG.w_turnover,
            "w_volume_ratio": DEFAULT_CONFIG.w_volume_ratio,
            "w_profit_ratio": DEFAULT_CONFIG.w_profit_ratio,
            "sell_time": DEFAULT_CONFIG.sell_time,
            "buy_time": DEFAULT_CONFIG.buy_time,
            "after_close_time": DEFAULT_CONFIG.after_close_time,
            "trading_minutes_per_day": DEFAULT_CONFIG.trading_minutes_per_day,
        }
    )
    context.logger.info("initialize completed: %s", context.params)
    context.logger.info(
        "volume_ratio_formula | current_cum_volume / (avg_5d_volume * elapsed_minutes / %s)",
        context.params["trading_minutes_per_day"],
    )
    context.logger.info(
        "ranking_formula | score = w_change*n_change + w_turnover*n_turnover + "
        "w_volume_ratio*n_volume_ratio + w_profit_ratio*n_profit_ratio"
    )


def _elapsed_trading_minutes(dt: pd.Timestamp) -> int:
    day = dt.normalize()
    morning_start = day + pd.Timedelta(hours=9, minutes=31)
    morning_end = day + pd.Timedelta(hours=11, minutes=30)
    afternoon_start = day + pd.Timedelta(hours=13, minutes=1)

    if dt < morning_start:
        return 0
    if dt <= morning_end:
        return int(len(pd.date_range(morning_start, dt, freq="1min")))
    if dt < afternoon_start:
        return 120
    return 120 + int(len(pd.date_range(afternoon_start, dt, freq="1min")))


def _normalize_series(series: pd.Series) -> pd.Series:
    numeric = pd.to_numeric(series, errors="coerce")
    if numeric.empty:
        return pd.Series(dtype=float)

    min_value = float(numeric.min())
    max_value = float(numeric.max())
    if pd.isna(min_value) or pd.isna(max_value):
        return pd.Series(0.0, index=series.index, dtype=float)
    if max_value <= min_value:
        return pd.Series(1.0, index=series.index, dtype=float)
    return (numeric - min_value) / (max_value - min_value)


def _build_daily_groups(daily_df: pd.DataFrame) -> dict[str, pd.DataFrame]:
    if daily_df.empty:
        return {}
    return {
        str(code): group.sort_values("date").reset_index(drop=True)
        for code, group in daily_df.groupby("code")
    }


def sell_logic(context) -> None:
    context.log_portfolio("sell_logic_start")

    if not context.portfolio.positions:
        context.logger.info("sell_logic: no positions")
        return

    held_codes = list(context.portfolio.positions.keys())
    current_all = context.get_current_data(held_codes)
    if not context.is_market_data_available():
        context.logger.warning(
            "market_data_unavailable | action=skip_sell dt=%s reason=%s",
            context.current_dt,
            context.get_market_data_error(),
        )
        return

    current_map = {str(row["code"]): row for _, row in current_all.iterrows()}

    for code, position in list(context.portfolio.positions.items()):
        row = current_map.get(code)
        if row is None or pd.isna(row.get("last_price")):
            context.logger.warning("sell_skip_no_current_bar | dt=%s code=%s", context.current_dt, code)
            continue

        if position.sellable_amount <= 0:
            context.logger.warning("sell_skip_t1_locked | dt=%s code=%s", context.current_dt, code)
            continue

        context.logger.info(
            "sell_attempt | dt=%s code=%s sellable=%s current_price=%.2f",
            context.current_dt,
            code,
            position.sellable_amount,
            float(row["last_price"]),
        )
        context.order_target(code, 0)

    context.log_portfolio("sell_logic_end")


def buy_logic(context) -> None:
    context.log_portfolio("buy_logic_start")

    if not context.is_market_data_available():
        context.logger.warning(
            "market_data_unavailable | action=skip_buy dt=%s reason=%s",
            context.current_dt,
            context.get_market_data_error(),
        )
        return

    today = context.current_dt.normalize()
    all_sec = context.get_all_securities(today)
    if all_sec.empty:
        context.logger.warning(
            "market_data_unavailable | action=skip_buy dt=%s reason=securities_empty",
            context.current_dt,
        )
        return

    context.logger.info("买入筛选 | Step1 原始股票池数量=%s", len(all_sec))

    basic_pool = all_sec.copy()
    basic_pool["listed_days"] = (today - basic_pool["start_date"]).dt.days
    basic_pool = basic_pool[~basic_pool["is_st"]]
    # 若证券列表暂时缺少上市日期，不在这里直接误删，后续用历史日线长度再次校验次新。
    basic_pool = basic_pool[
        basic_pool["listed_days"].isna()
        | (basic_pool["listed_days"] >= int(context.params["next_new_days"]))
    ]
    if basic_pool.empty:
        context.logger.info("买入筛选 | Step1 基础过滤后数量=0")
        return

    funda = context.get_fundamentals(basic_pool["code"].tolist(), context.current_dt)
    if not context.is_market_data_available():
        context.logger.warning(
            "market_data_unavailable | action=skip_buy dt=%s reason=%s",
            context.current_dt,
            context.get_market_data_error(),
        )
        return

    basic_pool = basic_pool.merge(funda, on="code", how="left")
    basic_pool = basic_pool.dropna(subset=["circulating_market_cap"])
    # 数据层统一把 circulating_market_cap 转成“亿元”，这里直接按配置区间比较。
    basic_pool = basic_pool[
        (basic_pool["circulating_market_cap"] >= float(context.params["min_cap"]))
        & (basic_pool["circulating_market_cap"] <= float(context.params["max_cap"]))
    ]
    if basic_pool.empty:
        context.logger.info("买入筛选 | Step1 基础过滤后数量=0")
        return

    current_data = context.get_current_data(basic_pool["code"].tolist())
    if not context.is_market_data_available():
        context.logger.warning(
            "market_data_unavailable | action=skip_buy dt=%s reason=%s",
            context.current_dt,
            context.get_market_data_error(),
        )
        return

    basic_pool = basic_pool.merge(
        current_data[["code", "last_price", "paused", "pre_close", "upper_limit"]],
        on="code",
        how="left",
    )
    basic_pool = basic_pool[
        (~basic_pool["paused"])
        & basic_pool["last_price"].notna()
        & basic_pool["pre_close"].notna()
        & (basic_pool["last_price"] < basic_pool["upper_limit"])
    ]
    context.logger.info("买入筛选 | Step1 基础过滤后数量=%s", len(basic_pool))
    if basic_pool.empty:
        return

    history_count = max(
        int(context.params["ma_window"]),
        int(context.params["chip_window"]),
        int(context.params["volume_ratio_window"]) + 1,
        int(context.params["next_new_days"]),
    )
    daily_all = context.get_daily_price(basic_pool["code"].tolist(), today, history_count)
    if not context.is_market_data_available():
        context.logger.warning(
            "market_data_unavailable | action=skip_buy dt=%s reason=%s",
            context.current_dt,
            context.get_market_data_error(),
        )
        return

    daily_groups = _build_daily_groups(daily_all)

    trend_rows: list[dict[str, float | str]] = []
    for _, row in basic_pool.iterrows():
        code = str(row["code"])

        # 修复点：每只股票都必须重新取自身的历史数据，不能复用上一个循环的 df_s。
        # 否则 60 日高低点和 profit_ratio 会串股计算。
        df_s = daily_groups.get(code)
        if df_s is None:
            continue
        if len(df_s) < max(
            int(context.params["ma_window"]),
            int(context.params["chip_window"]),
            int(context.params["next_new_days"]),
        ):
            continue

        ma20 = float(df_s["close"].tail(int(context.params["ma_window"])).mean())
        current_price = float(row["last_price"])
        if current_price <= ma20:
            continue

        trend_rows.append(
            {
                "code": code,
                "current_price": current_price,
                "pre_close": float(row["pre_close"]),
                "turnover_ratio": float(row["turnover_ratio"]),
                "circulating_market_cap": float(row["circulating_market_cap"]),
                "ma20": ma20,
            }
        )

    context.logger.info("买入筛选 | Step2 趋势过滤后数量=%s", len(trend_rows))
    if not trend_rows:
        return

    trend_df = pd.DataFrame(trend_rows)
    elapsed_minutes = _elapsed_trading_minutes(context.current_dt)
    minute_bars = context.get_minute_bars(trend_df["code"].tolist(), context.current_dt, elapsed_minutes)
    if not context.is_market_data_available():
        context.logger.warning(
            "market_data_unavailable | action=skip_buy dt=%s reason=%s",
            context.current_dt,
            context.get_market_data_error(),
        )
        return

    minute_bars = minute_bars[minute_bars["datetime"].dt.normalize() == today].copy()
    minute_volume = (
        minute_bars.groupby("code", as_index=False)["volume"].sum().rename(columns={"volume": "cum_volume"})
        if not minute_bars.empty
        else pd.DataFrame(columns=["code", "cum_volume"])
    )

    metric_rows: list[dict[str, float | str]] = []
    for _, row in trend_df.iterrows():
        code = str(row["code"])
        df_s = daily_groups.get(code)
        if df_s is None:
            continue

        change_pct = (float(row["current_price"]) - float(row["pre_close"])) / float(row["pre_close"]) * 100.0

        recent_high = float(df_s["high"].tail(int(context.params["chip_window"])).max())
        recent_low = float(df_s["low"].tail(int(context.params["chip_window"])).min())
        if recent_high <= recent_low:
            profit_ratio = 0.0
        else:
            profit_ratio = (float(row["current_price"]) - recent_low) / (recent_high - recent_low) * 100.0

        history_without_today = df_s[df_s["date"] < today]
        avg_5d_volume = float(history_without_today["volume"].tail(int(context.params["volume_ratio_window"])).mean()) if not history_without_today.empty else 0.0
        code_cum_volume = 0.0
        code_minute = minute_volume[minute_volume["code"] == code]
        if not code_minute.empty:
            code_cum_volume = float(code_minute.iloc[0]["cum_volume"])

        expected_volume = 0.0
        volume_ratio = 0.0
        if avg_5d_volume > 0 and elapsed_minutes > 0:
            expected_volume = avg_5d_volume * elapsed_minutes / float(context.params["trading_minutes_per_day"])
        if expected_volume > 0:
            volume_ratio = code_cum_volume / expected_volume

        metric_rows.append(
            {
                "code": code,
                "current_price": float(row["current_price"]),
                "pre_close": float(row["pre_close"]),
                "change_pct": change_pct,
                "ma20": float(row["ma20"]),
                "turnover_ratio": float(row["turnover_ratio"]),
                "volume_ratio": volume_ratio,
                "profit_ratio": profit_ratio,
                "circulating_market_cap": float(row["circulating_market_cap"]),
            }
        )

    metrics_df = pd.DataFrame(metric_rows)
    if metrics_df.empty:
        context.logger.info("买入筛选 | Step3 指标过滤后数量=0")
        return

    metrics_df = metrics_df[
        (metrics_df["change_pct"] >= float(context.params["min_change"]))
        & (metrics_df["change_pct"] <= float(context.params["max_change"]))
        & (metrics_df["turnover_ratio"] >= float(context.params["min_turnover"]))
        & (metrics_df["turnover_ratio"] <= float(context.params["max_turnover"]))
        & (metrics_df["volume_ratio"] > float(context.params["min_volume_ratio"]))
        & (metrics_df["profit_ratio"] > float(context.params["min_profit_ratio"]))
    ].copy()
    context.logger.info("买入筛选 | Step3 指标过滤后数量=%s", len(metrics_df))
    if metrics_df.empty:
        return

    held_codes = set(context.portfolio.positions.keys())
    metrics_df = metrics_df[~metrics_df["code"].isin(held_codes)].copy()
    if metrics_df.empty:
        context.logger.info("买入筛选 | Step4 候选排序前已无可买股票")
        return

    metrics_df["n_change"] = _normalize_series(metrics_df["change_pct"])
    metrics_df["n_turnover"] = _normalize_series(metrics_df["turnover_ratio"])
    metrics_df["n_volume_ratio"] = _normalize_series(metrics_df["volume_ratio"])
    metrics_df["n_profit_ratio"] = _normalize_series(metrics_df["profit_ratio"])
    metrics_df["ranking_score"] = (
        float(context.params["w_change"]) * metrics_df["n_change"]
        + float(context.params["w_turnover"]) * metrics_df["n_turnover"]
        + float(context.params["w_volume_ratio"]) * metrics_df["n_volume_ratio"]
        + float(context.params["w_profit_ratio"]) * metrics_df["n_profit_ratio"]
    )

    ranked = metrics_df.sort_values(
        by=["ranking_score", "volume_ratio", "turnover_ratio", "change_pct"],
        ascending=[False, False, False, False],
    ).reset_index(drop=True)
    selected = ranked.head(int(context.params["max_positions"])).copy()

    context.logger.info("买入筛选 | Step4 最终Top%s数量=%s", context.params["max_positions"], len(selected))
    for _, row in selected.iterrows():
        context.logger.info(
            "TopCandidate | code=%s current_price=%.2f pre_close=%.2f change_pct=%.2f "
            "ma20=%.2f turnover_ratio=%.2f volume_ratio=%.2f profit_ratio=%.2f ranking_score=%.4f",
            row["code"],
            row["current_price"],
            row["pre_close"],
            row["change_pct"],
            row["ma20"],
            row["turnover_ratio"],
            row["volume_ratio"],
            row["profit_ratio"],
            row["ranking_score"],
        )

    if selected.empty:
        return

    allocation = context.portfolio.available_cash / len(selected)
    commission_buffer = max(
        float(context.broker.commission.min_commission),
        allocation * float(context.broker.commission.open_commission),
    )
    order_budget = max(allocation - commission_buffer, 0.0)

    for _, row in selected.iterrows():
        code = str(row["code"])
        style = None
        if code.startswith(("688", "689")):
            style = LimitOrderStyle(
                limit_price=round(float(row["current_price"]) * float(context.params["sci_tech_limit_buffer"]), 2)
            )

        context.logger.info(
            "buy_attempt | dt=%s code=%s allocation=%.2f order_budget=%.2f ranking_score=%.4f",
            context.current_dt,
            code,
            allocation,
            order_budget,
            row["ranking_score"],
        )
        context.order_value(code, order_budget, style=style)

    context.log_portfolio("buy_logic_end")


def after_market_close(context) -> None:
    context.log_portfolio("after_market_close")
