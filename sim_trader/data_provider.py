from __future__ import annotations

from abc import ABC, abstractmethod
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence
import json
import re
from zoneinfo import ZoneInfo

import pandas as pd
import requests


class DataProvider(ABC):
    @abstractmethod
    def get_trading_days(self, start_date: str, end_date: str) -> list[pd.Timestamp]:
        raise NotImplementedError

    @abstractmethod
    def get_all_securities(self, date: str | pd.Timestamp) -> pd.DataFrame:
        raise NotImplementedError

    @abstractmethod
    def get_current_data(self, codes: Iterable[str], dt: pd.Timestamp) -> pd.DataFrame:
        raise NotImplementedError

    @abstractmethod
    def get_daily_price(
        self, codes: Iterable[str], end_date: str | pd.Timestamp, count: int
    ) -> pd.DataFrame:
        raise NotImplementedError

    @abstractmethod
    def get_minute_price(self, codes: Iterable[str], dt: pd.Timestamp) -> pd.DataFrame:
        raise NotImplementedError

    @abstractmethod
    def get_minute_bars(
        self, codes: Iterable[str], end_dt: pd.Timestamp, count: int
    ) -> pd.DataFrame:
        raise NotImplementedError

    @abstractmethod
    def get_fundamentals(self, codes: Iterable[str], date: str | pd.Timestamp) -> pd.DataFrame:
        raise NotImplementedError

    @abstractmethod
    def get_trading_minutes(self, start_date: str, end_date: str) -> list[pd.Timestamp]:
        raise NotImplementedError


class CsvDataProvider(DataProvider):
    def __init__(self, data_dir: str | Path) -> None:
        self.data_dir = Path(data_dir)

        self.trading_days = pd.read_csv(
            self.data_dir / "trading_days.csv", parse_dates=["date"]
        )
        self.securities = pd.read_csv(
            self.data_dir / "securities.csv",
            parse_dates=["start_date", "end_date"],
            keep_default_na=True,
            dtype={"code": str},
        )
        self.daily_price = pd.read_csv(
            self.data_dir / "daily_price.csv", parse_dates=["date"], dtype={"code": str}
        )
        self.minute_price = pd.read_csv(
            self.data_dir / "minute_price.csv", parse_dates=["datetime"], dtype={"code": str}
        )
        self.fundamentals = pd.read_csv(
            self.data_dir / "fundamentals.csv", parse_dates=["date"], dtype={"code": str}
        )

        self.securities["code"] = self.securities["code"].astype(str).str.zfill(6)
        self.daily_price["code"] = self.daily_price["code"].astype(str).str.zfill(6)
        self.minute_price["code"] = self.minute_price["code"].astype(str).str.zfill(6)
        self.fundamentals["code"] = self.fundamentals["code"].astype(str).str.zfill(6)
        self.securities["is_st"] = self.securities["is_st"].astype(bool)

    def get_trading_days(self, start_date: str, end_date: str) -> list[pd.Timestamp]:
        start_ts = pd.Timestamp(start_date).normalize()
        end_ts = pd.Timestamp(end_date).normalize()

        mask = (self.trading_days["date"] >= start_ts) & (self.trading_days["date"] <= end_ts)
        days = self.trading_days.loc[mask, "date"].sort_values()
        return [pd.Timestamp(day).normalize() for day in days.tolist()]

    def get_all_securities(self, date: str | pd.Timestamp) -> pd.DataFrame:
        date_ts = pd.Timestamp(date).normalize()
        end_date = self.securities["end_date"].fillna(pd.Timestamp.max)

        mask = (self.securities["start_date"] <= date_ts) & (end_date >= date_ts)
        result = self.securities.loc[mask].copy()
        result = result.sort_values("code").reset_index(drop=True)
        return result

    def get_current_data(self, codes: Iterable[str], dt: pd.Timestamp) -> pd.DataFrame:
        code_list = [str(code).zfill(6) for code in codes]
        if not code_list:
            return pd.DataFrame(
                columns=[
                    "code",
                    "last_price",
                    "is_st",
                    "paused",
                    "pre_close",
                    "upper_limit",
                    "lower_limit",
                    "turnover_ratio",
                    "circulating_market_cap",
                ]
            )

        dt_ts = pd.Timestamp(dt)
        date_ts = dt_ts.normalize()

        base = pd.DataFrame({"code": code_list})

        sec = self.securities[["code", "is_st"]].drop_duplicates("code")

        minute = self.minute_price[
            (self.minute_price["code"].isin(code_list)) & (self.minute_price["datetime"] <= dt_ts)
        ].sort_values(["code", "datetime"])
        minute_latest = minute.groupby("code", as_index=False).tail(1)
        minute_latest = minute_latest[["code", "close"]].rename(columns={"close": "last_price"})

        daily = self.daily_price[
            (self.daily_price["code"].isin(code_list)) & (self.daily_price["date"] <= date_ts)
        ].sort_values(["code", "date"])
        daily_latest = daily.groupby("code", as_index=False).tail(1)
        daily_latest = daily_latest[["code", "pre_close", "close"]].rename(
            columns={"close": "daily_close"}
        )

        funda = self.fundamentals[
            (self.fundamentals["code"].isin(code_list)) & (self.fundamentals["date"] <= date_ts)
        ].sort_values(["code", "date"])
        funda_latest = funda.groupby("code", as_index=False).tail(1)

        result = base.merge(sec, on="code", how="left")
        result = result.merge(minute_latest, on="code", how="left")
        result = result.merge(daily_latest, on="code", how="left")
        result = result.merge(
            funda_latest[["code", "turnover_ratio", "circulating_market_cap"]],
            on="code",
            how="left",
        )

        result["last_price"] = result["last_price"].fillna(result["daily_close"])
        result["pre_close"] = result["pre_close"].fillna(result["daily_close"])
        result["paused"] = result["last_price"].isna()
        result["is_st"] = result["is_st"].fillna(False).astype(bool)

        result["upper_limit"] = (result["pre_close"] * 1.1).round(2)
        result["lower_limit"] = (result["pre_close"] * 0.9).round(2)

        return result[
            [
                "code",
                "last_price",
                "is_st",
                "paused",
                "pre_close",
                "upper_limit",
                "lower_limit",
                "turnover_ratio",
                "circulating_market_cap",
            ]
        ].reset_index(drop=True)

    def get_daily_price(
        self, codes: Iterable[str], end_date: str | pd.Timestamp, count: int
    ) -> pd.DataFrame:
        code_list = [str(code).zfill(6) for code in codes]
        if not code_list:
            return pd.DataFrame(
                columns=["code", "date", "open", "high", "low", "close", "pre_close", "volume"]
            )

        end_ts = pd.Timestamp(end_date).normalize()
        df = self.daily_price[
            (self.daily_price["code"].isin(code_list)) & (self.daily_price["date"] <= end_ts)
        ].copy()
        df = df.sort_values(["code", "date"])
        result = df.groupby("code", as_index=False).tail(count)
        return result.reset_index(drop=True)

    def get_minute_price(self, codes: Iterable[str], dt: pd.Timestamp) -> pd.DataFrame:
        code_list = [str(code).zfill(6) for code in codes]
        if not code_list:
            return pd.DataFrame(columns=["code", "datetime", "open", "high", "low", "close", "volume"])

        dt_ts = pd.Timestamp(dt)
        df = self.minute_price[
            (self.minute_price["code"].isin(code_list)) & (self.minute_price["datetime"] <= dt_ts)
        ].copy()
        if df.empty:
            return pd.DataFrame(columns=["code", "datetime", "open", "high", "low", "close", "volume"])

        df = df.sort_values(["code", "datetime"])
        result = df.groupby("code", as_index=False).tail(1)
        return result[["code", "datetime", "open", "high", "low", "close", "volume"]].reset_index(
            drop=True
        )

    def get_fundamentals(self, codes: Iterable[str], date: str | pd.Timestamp) -> pd.DataFrame:
        code_list = [str(code).zfill(6) for code in codes]
        if not code_list:
            return pd.DataFrame(columns=["code", "circulating_market_cap", "turnover_ratio"])

        date_ts = pd.Timestamp(date).normalize()
        df = self.fundamentals[
            (self.fundamentals["code"].isin(code_list)) & (self.fundamentals["date"] <= date_ts)
        ].copy()
        if df.empty:
            return pd.DataFrame(columns=["code", "circulating_market_cap", "turnover_ratio"])

        df = df.sort_values(["code", "date"])
        result = df.groupby("code", as_index=False).tail(1)
        return result[["code", "circulating_market_cap", "turnover_ratio"]].reset_index(drop=True)

    def get_minute_bars(
        self, codes: Iterable[str], end_dt: pd.Timestamp, count: int
    ) -> pd.DataFrame:
        code_list = [str(code).zfill(6) for code in codes]
        if not code_list:
            return pd.DataFrame(columns=["code", "datetime", "open", "high", "low", "close", "volume"])

        dt_ts = pd.Timestamp(end_dt)
        df = self.minute_price[
            (self.minute_price["code"].isin(code_list)) & (self.minute_price["datetime"] <= dt_ts)
        ].copy()
        if df.empty:
            return pd.DataFrame(columns=["code", "datetime", "open", "high", "low", "close", "volume"])

        df = df.sort_values(["code", "datetime"])
        result = df.groupby("code", as_index=False).tail(int(count))
        return result[["code", "datetime", "open", "high", "low", "close", "volume"]].reset_index(
            drop=True
        )

    def get_trading_minutes(self, start_date: str, end_date: str) -> list[pd.Timestamp]:
        minutes: list[pd.Timestamp] = []
        for day in self.get_trading_days(start_date, end_date):
            morning = pd.date_range(
                start=day + pd.Timedelta(hours=9, minutes=31),
                end=day + pd.Timedelta(hours=11, minutes=30),
                freq="1min",
            )
            afternoon = pd.date_range(
                start=day + pd.Timedelta(hours=13, minutes=1),
                end=day + pd.Timedelta(hours=15, minutes=0),
                freq="1min",
            )
            minutes.extend(morning.tolist())
            minutes.extend(afternoon.tolist())
        return minutes

    def is_market_data_available(self) -> bool:
        return True

    def get_market_data_error(self) -> str:
        return ""


class WebDataError(RuntimeError):
    pass


@dataclass(slots=True)
class WebSourceConfig:
    timeout: float = 5.0
    max_retries: int = 2


class BaseWebSource:
    def __init__(self, name: str, logger: Any | None = None, config: WebSourceConfig | None = None) -> None:
        self.name = name
        self.logger = logger
        self.config = config or WebSourceConfig()

    def _log(self, level: str, message: str, *args: Any) -> None:
        if self.logger is None:
            return
        getattr(self.logger, level)(message, *args)

    def _request_text(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> str:
        last_exc: Exception | None = None
        for attempt in range(1, self.config.max_retries + 1):
            try:
                response = requests.get(
                    url,
                    params=params,
                    headers=headers,
                    timeout=self.config.timeout,
                )
                response.raise_for_status()
                return response.text
            except Exception as exc:
                last_exc = exc
                self._log(
                    "warning",
                    "source_failed | source=%s attempt=%s/%s url=%s error=%s",
                    self.name,
                    attempt,
                    self.config.max_retries,
                    url,
                    exc,
                )
        raise WebDataError(f"{self.name} request failed: {last_exc}")

    def _request_json(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        text = self._request_text(url=url, params=params, headers=headers)
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise WebDataError(f"{self.name} invalid json: {exc}") from exc

    @staticmethod
    def normalize_code(code: str | int | float) -> str:
        text = str(code)
        match = re.search(r"(\d{6})", text)
        if match:
            return match.group(1)
        return text.split(".")[0].zfill(6)

    @staticmethod
    def to_sina_symbol(code: str) -> str:
        code = BaseWebSource.normalize_code(code)
        prefix = "sh" if code.startswith(("5", "6", "9")) else "sz"
        return f"{prefix}{code}"

    @staticmethod
    def to_tencent_symbol(code: str) -> str:
        return BaseWebSource.to_sina_symbol(code)

    @staticmethod
    def to_eastmoney_secid(code: str) -> str:
        code = BaseWebSource.normalize_code(code)
        market = "1" if code.startswith(("5", "6", "9")) else "0"
        return f"{market}.{code}"

    def _try_include_today_from_quote(
        self,
        days: list[pd.Timestamp],
        start_ts: pd.Timestamp,
        end_ts: pd.Timestamp,
    ) -> list[pd.Timestamp]:
        now_sha = pd.Timestamp.now(tz=ZoneInfo("Asia/Shanghai"))
        today = pd.Timestamp(now_sha.date()).normalize()
        if not (start_ts <= today <= end_ts):
            return days
        if any(pd.Timestamp(day).normalize() == today for day in days):
            return days
        if now_sha.weekday() >= 5:
            return days

        try:
            quote = self.fetch_quote_snapshot(["000001"])
        except Exception:
            return days
        if quote.empty or "quote_dt" not in quote.columns:
            return days

        quote_dt = pd.to_datetime(quote.iloc[0]["quote_dt"], errors="coerce")
        if pd.isna(quote_dt) or quote_dt.normalize() != today:
            return days

        return sorted({pd.Timestamp(day).normalize() for day in [*days, today]})


class SinaProvider(BaseWebSource):
    def __init__(self, logger: Any | None = None, config: WebSourceConfig | None = None) -> None:
        super().__init__(name="sina", logger=logger, config=config)

    def _fetch_hq_node_page(self, page_no: int, page_size: int = 500) -> list[dict[str, Any]]:
        obj = self._request_json(
            url="https://money.finance.sina.com.cn/d/api/openapi_proxy.php",
            params={"__s": f'[[\"hq\",\"hs_a\",\"\",0,{page_no},{page_size}]]'},
            headers={"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn"},
        )
        if not isinstance(obj, list) or not obj:
            raise WebDataError(f"sina hq node invalid payload type: {type(obj)}")
        root = obj[0]
        fields = root.get("fields") or []
        items = root.get("items") or []
        if not isinstance(fields, list) or not isinstance(items, list):
            raise WebDataError("sina hq node invalid fields/items")

        rows: list[dict[str, Any]] = []
        for item in items:
            if not isinstance(item, list):
                continue
            rows.append({str(k): v for k, v in zip(fields, item)})
        return rows

    def _fetch_hq_node_all(self, page_size: int = 500, max_pages: int = 30) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        seen_codes: set[str] = set()

        for page_no in range(1, max_pages + 1):
            page_rows = self._fetch_hq_node_page(page_no=page_no, page_size=page_size)
            if not page_rows:
                break

            new_count = 0
            for item in page_rows:
                symbol = str(item.get("symbol") or "").lower()
                code = self.normalize_code(item.get("code"))
                if not symbol.startswith(("sh", "sz")):
                    continue
                if code in seen_codes:
                    continue
                seen_codes.add(code)
                rows.append(item)
                new_count += 1

            if new_count == 0 or len(page_rows) < page_size:
                break

        if not rows:
            raise WebDataError("sina hq node empty")
        return rows

    def fetch_security_list(self) -> pd.DataFrame:
        raw_rows = self._fetch_hq_node_all()
        rows: list[dict[str, Any]] = []
        for item in raw_rows:
            display_name = str(item.get("name") or "")
            rows.append(
                {
                    "code": self.normalize_code(item.get("code")),
                    "display_name": display_name,
                    "start_date": pd.NaT,
                    "end_date": pd.Timestamp("2099-12-31"),
                    "is_st": "ST" in display_name.upper(),
                }
            )
        return pd.DataFrame(rows).sort_values("code").reset_index(drop=True)

    def fetch_fundamentals_snapshot(self) -> pd.DataFrame:
        raw_rows = self._fetch_hq_node_all()
        rows: list[dict[str, Any]] = []
        for item in raw_rows:
            rows.append(
                {
                    "code": self.normalize_code(item.get("code")),
                    # 新浪 nmc 字段单位为万元，这里统一换算成“亿元”。
                    "circulating_market_cap": pd.to_numeric(item.get("nmc"), errors="coerce") / 10000.0,
                    "turnover_ratio": pd.to_numeric(item.get("turnoverratio"), errors="coerce"),
                }
            )
        return pd.DataFrame(rows).sort_values("code").reset_index(drop=True)

    def fetch_quote_snapshot(self, codes: Sequence[str]) -> pd.DataFrame:
        code_list = [self.normalize_code(c) for c in codes]
        if not code_list:
            return pd.DataFrame(columns=["code", "display_name", "last_price", "pre_close", "cum_volume", "quote_dt"])

        url = "https://hq.sinajs.cn/list=" + ",".join(self.to_sina_symbol(code) for code in code_list)
        text = self._request_text(
            url=url,
            headers={"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn"},
        )

        rows: list[dict[str, Any]] = []
        pattern = re.compile(r'var hq_str_(\w{8})="([^"]*)";')
        for symbol, payload in pattern.findall(text):
            parts = payload.split(",")
            code = symbol[-6:]
            if len(parts) < 32 or not parts[0]:
                continue
            quote_dt = pd.to_datetime(f"{parts[30]} {parts[31]}", errors="coerce")
            rows.append(
                {
                    "code": code,
                    "display_name": parts[0],
                    "last_price": pd.to_numeric(parts[3], errors="coerce"),
                    "pre_close": pd.to_numeric(parts[2], errors="coerce"),
                    "cum_volume": pd.to_numeric(parts[8], errors="coerce"),
                    "quote_dt": quote_dt,
                }
            )
        return pd.DataFrame(rows)

    def fetch_daily_code(self, code: str, count: int) -> pd.DataFrame:
        symbol = self.to_sina_symbol(code)
        obj = self._request_json(
            url="https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData",
            params={"symbol": symbol, "scale": "240", "ma": "no", "datalen": str(max(count, 80))},
            headers={"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn"},
        )
        if not obj:
            raise WebDataError(f"sina daily empty: {code}")

        rows = []
        for item in obj:
            rows.append(
                {
                    "code": self.normalize_code(code),
                    "date": pd.to_datetime(item.get("day")).normalize(),
                    "open": pd.to_numeric(item.get("open"), errors="coerce"),
                    "high": pd.to_numeric(item.get("high"), errors="coerce"),
                    "low": pd.to_numeric(item.get("low"), errors="coerce"),
                    "close": pd.to_numeric(item.get("close"), errors="coerce"),
                    "volume": pd.to_numeric(item.get("volume"), errors="coerce"),
                    "amount": pd.to_numeric(item.get("amount"), errors="coerce"),
                    "turnover_ratio": pd.NA,
                    "source": self.name,
                }
            )
        df = pd.DataFrame(rows).sort_values("date").reset_index(drop=True)
        if df.empty:
            raise WebDataError(f"sina daily empty rows: {code}")
        df["pre_close"] = df["close"].shift(1)
        df.loc[df.index[0], "pre_close"] = df.loc[df.index[0], "open"]
        return df

    def fetch_minute_day(self, code: str, trade_day: pd.Timestamp) -> pd.DataFrame:
        today = pd.Timestamp.now().normalize()
        if pd.Timestamp(trade_day).normalize() != today:
            raise WebDataError(f"sina minute historical unavailable without cache: {code} {trade_day.date()}")

        symbol = self.to_sina_symbol(code)
        obj = self._request_json(
            url="https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData",
            params={"symbol": symbol, "scale": "1", "ma": "no", "datalen": "242"},
            headers={"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn"},
        )
        if not obj:
            raise WebDataError(f"sina minute empty: {code}")

        rows = []
        for item in obj:
            rows.append(
                {
                    "code": self.normalize_code(code),
                    "datetime": pd.to_datetime(item.get("day")),
                    "open": pd.to_numeric(item.get("open"), errors="coerce"),
                    "high": pd.to_numeric(item.get("high"), errors="coerce"),
                    "low": pd.to_numeric(item.get("low"), errors="coerce"),
                    "close": pd.to_numeric(item.get("close"), errors="coerce"),
                    "volume": pd.to_numeric(item.get("volume"), errors="coerce"),
                    "amount": pd.to_numeric(item.get("amount"), errors="coerce"),
                    "source": self.name,
                }
            )
        df = pd.DataFrame(rows).sort_values("datetime").reset_index(drop=True)
        if df.empty:
            raise WebDataError(f"sina minute empty rows: {code}")
        return df

    def fetch_trading_days(self, start_date: str, end_date: str) -> list[pd.Timestamp]:
        start_ts = pd.Timestamp(start_date).normalize()
        end_ts = pd.Timestamp(end_date).normalize()
        approx_count = max(30, int((end_ts - start_ts).days * 2 + 20))
        df = self.fetch_daily_code("000001", approx_count)
        days = df[(df["date"] >= start_ts) & (df["date"] <= end_ts)]["date"].tolist()
        out = [pd.Timestamp(day).normalize() for day in days]
        return self._try_include_today_from_quote(out, start_ts, end_ts)


class TencentProvider(BaseWebSource):
    def __init__(self, logger: Any | None = None, config: WebSourceConfig | None = None) -> None:
        super().__init__(name="tencent", logger=logger, config=config)

    def fetch_quote_snapshot(self, codes: Sequence[str]) -> pd.DataFrame:
        code_list = [self.normalize_code(c) for c in codes]
        if not code_list:
            return pd.DataFrame(columns=["code", "display_name", "last_price", "pre_close", "cum_volume", "quote_dt"])

        url = "https://qt.gtimg.cn/q=" + ",".join(self.to_tencent_symbol(code) for code in code_list)
        text = self._request_text(
            url=url,
            headers={"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com"},
        )

        rows: list[dict[str, Any]] = []
        for line in text.strip().split(";"):
            if '="' not in line:
                continue
            payload = line.split('="', 1)[1].rstrip('"')
            parts = payload.split("~")
            if len(parts) < 37:
                continue
            quote_dt = pd.to_datetime(parts[30], format="%Y%m%d%H%M%S", errors="coerce")
            rows.append(
                {
                    "code": self.normalize_code(parts[2]),
                    "display_name": parts[1],
                    "last_price": pd.to_numeric(parts[3], errors="coerce"),
                    "pre_close": pd.to_numeric(parts[4], errors="coerce"),
                    "cum_volume": pd.to_numeric(parts[6], errors="coerce") * 100.0,
                    "quote_dt": quote_dt,
                }
            )
        return pd.DataFrame(rows)

    def fetch_daily_code(self, code: str, count: int) -> pd.DataFrame:
        symbol = self.to_tencent_symbol(code)
        obj = self._request_json(
            url="https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
            params={"param": f"{symbol},day,,,{max(count, 80)},qfq"},
            headers={"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com"},
        )
        root = obj.get("data", {}).get(symbol, {})
        rows_raw = root.get("qfqday") or root.get("day") or []
        if not rows_raw:
            raise WebDataError(f"tencent daily empty: {code}")

        rows = []
        for item in rows_raw:
            if len(item) < 6:
                continue
            rows.append(
                {
                    "code": self.normalize_code(code),
                    "date": pd.to_datetime(item[0]).normalize(),
                    "open": pd.to_numeric(item[1], errors="coerce"),
                    "close": pd.to_numeric(item[2], errors="coerce"),
                    "high": pd.to_numeric(item[3], errors="coerce"),
                    "low": pd.to_numeric(item[4], errors="coerce"),
                    "volume": pd.to_numeric(item[5], errors="coerce") * 100.0,
                    "amount": pd.NA,
                    "turnover_ratio": pd.NA,
                    "source": self.name,
                }
            )
        df = pd.DataFrame(rows).sort_values("date").reset_index(drop=True)
        if df.empty:
            raise WebDataError(f"tencent daily empty rows: {code}")
        df["pre_close"] = df["close"].shift(1)
        df.loc[df.index[0], "pre_close"] = df.loc[df.index[0], "open"]
        return df

    def fetch_minute_day(self, code: str, trade_day: pd.Timestamp) -> pd.DataFrame:
        today = pd.Timestamp.now().normalize()
        if pd.Timestamp(trade_day).normalize() != today:
            raise WebDataError(f"tencent minute historical unavailable without cache: {code} {trade_day.date()}")

        symbol = self.to_tencent_symbol(code)
        obj = self._request_json(
            url="https://ifzq.gtimg.cn/appstock/app/kline/mkline",
            params={"param": f"{symbol},m1,,242"},
            headers={"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com"},
        )
        root = obj.get("data", {}).get(symbol, {})
        rows_raw = root.get("m1") or []
        if not rows_raw:
            raise WebDataError(f"tencent minute empty: {code}")

        rows = []
        for item in rows_raw:
            if len(item) < 6:
                continue
            rows.append(
                {
                    "code": self.normalize_code(code),
                    "datetime": pd.to_datetime(item[0], format="%Y%m%d%H%M", errors="coerce"),
                    "open": pd.to_numeric(item[1], errors="coerce"),
                    "close": pd.to_numeric(item[2], errors="coerce"),
                    "high": pd.to_numeric(item[3], errors="coerce"),
                    "low": pd.to_numeric(item[4], errors="coerce"),
                    "volume": pd.to_numeric(item[5], errors="coerce") * 100.0,
                    "amount": pd.NA,
                    "source": self.name,
                }
            )
        df = pd.DataFrame(rows).sort_values("datetime").reset_index(drop=True)
        if df.empty:
            raise WebDataError(f"tencent minute empty rows: {code}")
        return df

    def fetch_trading_days(self, start_date: str, end_date: str) -> list[pd.Timestamp]:
        start_ts = pd.Timestamp(start_date).normalize()
        end_ts = pd.Timestamp(end_date).normalize()
        approx_count = max(30, int((end_ts - start_ts).days * 2 + 20))
        df = self.fetch_daily_code("000001", approx_count)
        days = df[(df["date"] >= start_ts) & (df["date"] <= end_ts)]["date"].tolist()
        out = [pd.Timestamp(day).normalize() for day in days]
        return self._try_include_today_from_quote(out, start_ts, end_ts)


class EastmoneyProvider(BaseWebSource):
    def __init__(self, logger: Any | None = None, config: WebSourceConfig | None = None) -> None:
        super().__init__(name="eastmoney", logger=logger, config=config)

    def _fetch_clist_page(self, page_no: int, fields: str) -> dict[str, Any]:
        obj = self._request_json(
            url="https://7.push2.eastmoney.com/api/qt/clist/get",
            params={
                "pn": str(page_no),
                "pz": "100",
                "po": "1",
                "np": "1",
                "fltt": "2",
                "invt": "2",
                "fid": "f3",
                "fs": "m:0 t:6,m:0 t:80,m:1 t:2,m:1 t:23",
                "fields": fields,
            },
            headers={"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com"},
        )
        data = obj.get("data", {})
        return {
            "total": int(data.get("total") or 0),
            "diff": data.get("diff") or [],
        }

    def _fetch_market_snapshot_page(self, page_no: int) -> dict[str, Any]:
        return self._fetch_clist_page(page_no, "f12,f14,f2,f18,f5,f8,f21,f26")

    def _fetch_security_list_page(self, page_no: int) -> dict[str, Any]:
        return self._fetch_clist_page(page_no, "f12,f14,f26")

    def _fetch_fundamentals_page(self, page_no: int) -> dict[str, Any]:
        return self._fetch_clist_page(page_no, "f12,f8,f21")

    def fetch_market_snapshot(self) -> pd.DataFrame:
        first_page = self._fetch_market_snapshot_page(1)
        diff = list(first_page["diff"])
        total = int(first_page["total"])
        failed_pages: list[int] = []
        if total > len(diff):
            total_pages = (total + 99) // 100
            for page_no in range(2, total_pages + 1):
                try:
                    page = self._fetch_market_snapshot_page(page_no)
                    diff.extend(page["diff"])
                except Exception as exc:
                    failed_pages.append(page_no)
                    self._log(
                        "warning",
                        "market_snapshot_page_failed | source=%s page=%s error=%s",
                        self.name,
                        page_no,
                        exc,
                    )
        if not diff:
            raise WebDataError("eastmoney snapshot empty")

        rows = []
        for item in diff:
            listed_raw = str(item.get("f26") or "")
            start_date = pd.NaT
            if listed_raw and listed_raw.isdigit() and len(listed_raw) == 8:
                start_date = pd.to_datetime(listed_raw, format="%Y%m%d", errors="coerce")
            rows.append(
                {
                    "code": self.normalize_code(item.get("f12")),
                    "display_name": str(item.get("f14") or ""),
                    "last_price": pd.to_numeric(item.get("f2"), errors="coerce"),
                    "pre_close": pd.to_numeric(item.get("f18"), errors="coerce"),
                    "cum_volume": pd.to_numeric(item.get("f5"), errors="coerce") * 100.0,
                    "turnover_ratio": pd.to_numeric(item.get("f8"), errors="coerce"),
                    "circulating_market_cap": pd.to_numeric(item.get("f21"), errors="coerce") / 1e8,
                    "start_date": start_date,
                    "end_date": pd.Timestamp("2099-12-31"),
                }
            )
        df = pd.DataFrame(rows)
        df["is_st"] = df["display_name"].astype(str).str.upper().str.contains("ST")
        df = df.sort_values("code").reset_index(drop=True)
        df.attrs["expected_total"] = total
        df.attrs["failed_pages"] = failed_pages
        return df

    def fetch_security_list(self) -> pd.DataFrame:
        first_page = self._fetch_security_list_page(1)
        diff = list(first_page["diff"])
        total = int(first_page["total"])
        failed_pages: list[int] = []
        if total > len(diff):
            total_pages = (total + 99) // 100
            for page_no in range(2, total_pages + 1):
                try:
                    page = self._fetch_security_list_page(page_no)
                    diff.extend(page["diff"])
                except Exception as exc:
                    failed_pages.append(page_no)
                    self._log(
                        "warning",
                        "security_list_page_failed | source=%s page=%s error=%s",
                        self.name,
                        page_no,
                        exc,
                    )
        if not diff:
            raise WebDataError("eastmoney security list empty")

        rows = []
        for item in diff:
            listed_raw = str(item.get("f26") or "")
            start_date = pd.NaT
            if listed_raw and listed_raw.isdigit() and len(listed_raw) == 8:
                start_date = pd.to_datetime(listed_raw, format="%Y%m%d", errors="coerce")
            display_name = str(item.get("f14") or "")
            rows.append(
                {
                    "code": self.normalize_code(item.get("f12")),
                    "display_name": display_name,
                    "start_date": start_date,
                    "end_date": pd.Timestamp("2099-12-31"),
                    "is_st": "ST" in display_name.upper(),
                }
            )
        df = pd.DataFrame(rows).sort_values("code").reset_index(drop=True)
        df.attrs["expected_total"] = total
        df.attrs["failed_pages"] = failed_pages
        return df

    def fetch_fundamentals_snapshot(self) -> pd.DataFrame:
        first_page = self._fetch_fundamentals_page(1)
        diff = list(first_page["diff"])
        total = int(first_page["total"])
        failed_pages: list[int] = []
        if total > len(diff):
            total_pages = (total + 99) // 100
            for page_no in range(2, total_pages + 1):
                try:
                    page = self._fetch_fundamentals_page(page_no)
                    diff.extend(page["diff"])
                except Exception as exc:
                    failed_pages.append(page_no)
                    self._log(
                        "warning",
                        "fundamentals_page_failed | source=%s page=%s error=%s",
                        self.name,
                        page_no,
                        exc,
                    )
        if not diff:
            raise WebDataError("eastmoney fundamentals snapshot empty")

        rows = []
        for item in diff:
            rows.append(
                {
                    "code": self.normalize_code(item.get("f12")),
                    "circulating_market_cap": pd.to_numeric(item.get("f21"), errors="coerce") / 1e8,
                    "turnover_ratio": pd.to_numeric(item.get("f8"), errors="coerce"),
                }
            )
        df = pd.DataFrame(rows).sort_values("code").reset_index(drop=True)
        df.attrs["expected_total"] = total
        df.attrs["failed_pages"] = failed_pages
        return df

    def fetch_daily_code(self, code: str, count: int) -> pd.DataFrame:
        obj = self._request_json(
            url="https://push2his.eastmoney.com/api/qt/stock/kline/get",
            params={
                "secid": self.to_eastmoney_secid(code),
                "fields1": "f1,f2,f3",
                "fields2": "f51,f52,f53,f54,f55,f56,f57,f61",
                "klt": "101",
                "fqt": "1",
                "beg": "0",
                "end": "20500101",
            },
            headers={"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com"},
        )
        rows_raw = obj.get("data", {}).get("klines") or []
        if not rows_raw:
            raise WebDataError(f"eastmoney daily empty: {code}")

        rows = []
        for item in rows_raw[-max(count, 80) :]:
            parts = item.split(",")
            if len(parts) < 7:
                continue
            rows.append(
                {
                    "code": self.normalize_code(code),
                    "date": pd.to_datetime(parts[0]).normalize(),
                    "open": pd.to_numeric(parts[1], errors="coerce"),
                    "close": pd.to_numeric(parts[2], errors="coerce"),
                    "high": pd.to_numeric(parts[3], errors="coerce"),
                    "low": pd.to_numeric(parts[4], errors="coerce"),
                    "volume": pd.to_numeric(parts[5], errors="coerce") * 100.0,
                    "amount": pd.to_numeric(parts[6], errors="coerce") if len(parts) > 6 else pd.NA,
                    "turnover_ratio": pd.to_numeric(parts[7], errors="coerce") if len(parts) > 7 else pd.NA,
                    "source": self.name,
                }
            )
        df = pd.DataFrame(rows).sort_values("date").reset_index(drop=True)
        if df.empty:
            raise WebDataError(f"eastmoney daily empty rows: {code}")
        df["pre_close"] = df["close"].shift(1)
        df.loc[df.index[0], "pre_close"] = df.loc[df.index[0], "open"]
        return df

    def fetch_minute_day(self, code: str, trade_day: pd.Timestamp) -> pd.DataFrame:
        day_str = pd.Timestamp(trade_day).strftime("%Y%m%d")
        obj = self._request_json(
            url="https://push2his.eastmoney.com/api/qt/stock/kline/get",
            params={
                "secid": self.to_eastmoney_secid(code),
                "fields1": "f1,f2,f3",
                "fields2": "f51,f52,f53,f54,f55,f56,f57",
                "klt": "1",
                "fqt": "1",
                "beg": f"{day_str}093000",
                "end": f"{day_str}150000",
            },
            headers={"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com"},
        )
        rows_raw = obj.get("data", {}).get("klines") or []
        if not rows_raw:
            raise WebDataError(f"eastmoney minute empty: {code} {trade_day.date()}")

        rows = []
        for item in rows_raw:
            parts = item.split(",")
            if len(parts) < 6:
                continue
            rows.append(
                {
                    "code": self.normalize_code(code),
                    "datetime": pd.to_datetime(parts[0], errors="coerce"),
                    "open": pd.to_numeric(parts[1], errors="coerce"),
                    "close": pd.to_numeric(parts[2], errors="coerce"),
                    "high": pd.to_numeric(parts[3], errors="coerce"),
                    "low": pd.to_numeric(parts[4], errors="coerce"),
                    "volume": pd.to_numeric(parts[5], errors="coerce") * 100.0,
                    "amount": pd.to_numeric(parts[6], errors="coerce") if len(parts) > 6 else pd.NA,
                    "source": self.name,
                }
            )
        df = pd.DataFrame(rows).sort_values("datetime").reset_index(drop=True)
        if df.empty:
            raise WebDataError(f"eastmoney minute empty rows: {code}")
        return df


class MultiSourceProvider(DataProvider):
    """Free web-source provider with fast failover and real-data cache only.

    Source priority:
    1. Sina
    2. Tencent
    3. Eastmoney

    Design notes:
    - Minute-bar driven trading remains the core path.
    - get_current_data is only a compatibility layer built from minute bar + daily metadata.
    - sample_data is never used in the real web provider path.
    - If real data is unavailable and no real cache exists, trading is skipped.
    """

    def __init__(
        self,
        logger: Any | None = None,
        cache_dir: str | Path | None = None,
        timeout: float = 5.0,
        max_retries: int = 2,
        max_workers: int = 8,
    ) -> None:
        self.logger = logger
        self.cache_dir = (
            Path(cache_dir)
            if cache_dir is not None
            else Path(__file__).resolve().parent / "cache" / "web_real"
        )
        self.cache_dir.mkdir(parents=True, exist_ok=True)

        config = WebSourceConfig(timeout=timeout, max_retries=max_retries)
        self.sina = SinaProvider(logger=logger, config=config)
        self.tencent = TencentProvider(logger=logger, config=config)
        self.eastmoney = EastmoneyProvider(logger=logger, config=config)
        self.max_workers = max(1, int(max_workers))

        self._market_data_available = True
        self._market_data_error = ""
        self._last_market_unavailable_log_key: pd.Timestamp | None = None
        self._daily_cache: dict[str, pd.DataFrame] = {}
        self._minute_cache: dict[tuple[str, pd.Timestamp], pd.DataFrame] = {}
        self._snapshot_cache: dict[pd.Timestamp, pd.DataFrame] = {}
        self._security_list_cache: dict[pd.Timestamp, pd.DataFrame] = {}
        self._securities_cache: dict[pd.Timestamp, pd.DataFrame] = {}
        self._fundamentals_snapshot_cache: dict[pd.Timestamp, pd.DataFrame] = {}
        self._trade_days_cache: dict[tuple[str, str], list[pd.Timestamp]] = {}
        self._minute_agg: dict[str, dict[pd.Timestamp, dict[str, Any]]] = {}
        self._last_quote_cum_volume: dict[str, float] = {}
        self._runtime_day: pd.Timestamp | None = None

    def is_market_data_available(self) -> bool:
        return self._market_data_available

    def get_market_data_error(self) -> str:
        return self._market_data_error

    def _set_market_data_available(self) -> None:
        self._market_data_available = True
        self._market_data_error = ""

    def _set_market_data_unavailable(self, dt_ts: pd.Timestamp, reason: str) -> None:
        self._market_data_available = False
        self._market_data_error = reason
        minute_key = pd.Timestamp(dt_ts).floor("min")
        if self._last_market_unavailable_log_key != minute_key:
            self._last_market_unavailable_log_key = minute_key
            if self.logger is not None:
                self.logger.warning("market_data_unavailable | dt=%s reason=%s", minute_key, reason)

    def _log_info(self, message: str, *args: Any) -> None:
        if self.logger is not None:
            self.logger.info(message, *args)

    def _log_warning(self, message: str, *args: Any) -> None:
        if self.logger is not None:
            self.logger.warning(message, *args)

    def _cache_path(self, *parts: str) -> Path:
        path = self.cache_dir.joinpath(*parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def _read_latest_cache_df(
        self,
        subdir: str,
        prefix: str,
        parse_dates: list[str],
    ) -> pd.DataFrame | None:
        folder = self.cache_dir / subdir
        if not folder.exists():
            return None

        candidates = sorted(folder.glob(f"{prefix}_*.csv"), reverse=True)
        for path in candidates:
            df = self._read_cache_df(path, parse_dates=parse_dates)
            if df is not None and not df.empty:
                self._log_info("cache_latest_hit | file=%s rows=%s", path, len(df))
                return df
        return None

    def _read_cache_df(self, path: Path, parse_dates: list[str]) -> pd.DataFrame | None:
        if not path.exists():
            self._log_info("cache_miss | file=%s", path)
            return None
        try:
            df = pd.read_csv(path, parse_dates=parse_dates, dtype={"code": str})
            if "code" in df.columns:
                df["code"] = df["code"].astype(str).map(BaseWebSource.normalize_code)
            self._log_info("cache_hit | file=%s rows=%s", path, len(df))
            return df
        except Exception as exc:
            self._log_warning("cache_read_failed | file=%s error=%s", path, exc)
            return None

    def _write_cache_df(self, path: Path, df: pd.DataFrame, sort_by: list[str]) -> None:
        try:
            if path.exists():
                old = pd.read_csv(path, parse_dates=[c for c in sort_by if c in {"date", "datetime", "start_date", "end_date"}], dtype={"code": str})
                df = pd.concat([old, df], ignore_index=True)
            if "code" in df.columns:
                df["code"] = df["code"].astype(str).map(BaseWebSource.normalize_code)
            if sort_by:
                df = df.drop_duplicates(subset=[c for c in sort_by if c in df.columns], keep="last")
                df = df.sort_values([c for c in sort_by if c in df.columns]).reset_index(drop=True)
            df.to_csv(path, index=False)
            self._log_info("cache_write | file=%s rows=%s", path, len(df))
        except Exception as exc:
            self._log_warning("cache_write_failed | file=%s error=%s", path, exc)

    def _today(self) -> pd.Timestamp:
        return pd.Timestamp.now().normalize()

    def _prune_runtime_memory(self, day: pd.Timestamp) -> None:
        day = pd.Timestamp(day).normalize()

        if self._runtime_day is None:
            self._runtime_day = day
        elif day != self._runtime_day:
            self._log_info(
                "memory_prune | reason=day_rollover from=%s to=%s minute_cache=%s snapshot_cache=%s securities_cache=%s fundamentals_cache=%s agg_codes=%s",
                self._runtime_day.date().isoformat(),
                day.date().isoformat(),
                len(self._minute_cache),
                len(self._snapshot_cache),
                len(self._securities_cache),
                len(self._fundamentals_snapshot_cache),
                len(self._minute_agg),
            )
            self._minute_cache.clear()
            self._snapshot_cache.clear()
            self._security_list_cache.clear()
            self._securities_cache.clear()
            self._fundamentals_snapshot_cache.clear()
            self._minute_agg.clear()
            self._last_quote_cum_volume.clear()
            self._runtime_day = day

        if len(self._daily_cache) > 1200:
            size_before = len(self._daily_cache)
            self._daily_cache = dict(list(self._daily_cache.items())[-400:])
            self._log_info(
                "memory_prune | cache=daily_cache before=%s after=%s",
                size_before,
                len(self._daily_cache),
            )

        if len(self._trade_days_cache) > 32:
            size_before = len(self._trade_days_cache)
            self._trade_days_cache = dict(list(self._trade_days_cache.items())[-16:])
            self._log_info(
                "memory_prune | cache=trade_days_cache before=%s after=%s",
                size_before,
                len(self._trade_days_cache),
            )

    def _try_sources(self, dataset: str, target: str, funcs: list[tuple[str, Any]]) -> Any:
        errors: list[str] = []
        for idx, (source_name, func) in enumerate(funcs):
            try:
                self._log_info("source_request | provider=web source=%s dataset=%s target=%s", source_name, dataset, target)
                result = func()
                self._log_info("source_success | provider=web source=%s dataset=%s target=%s", source_name, dataset, target)
                self._set_market_data_available()
                return result
            except Exception as exc:
                fallback = funcs[idx + 1][0] if idx + 1 < len(funcs) else "none"
                errors.append(f"{source_name}:{exc}")
                self._log_warning(
                    "source_failed | provider=web source=%s dataset=%s target=%s error=%s fallback=%s",
                    source_name,
                    dataset,
                    target,
                    exc,
                    fallback,
                )
        raise WebDataError(" | ".join(errors))

    def _load_market_snapshot(self, day: pd.Timestamp) -> pd.DataFrame:
        day = pd.Timestamp(day).normalize()
        if day in self._snapshot_cache:
            return self._snapshot_cache[day]

        cache_path = self._cache_path("metadata", f"snapshot_{day.strftime('%Y%m%d')}.csv")
        cached = self._read_cache_df(cache_path, parse_dates=["start_date", "end_date"])
        if day != self._today() and cached is not None and not cached.empty:
            self._snapshot_cache[day] = cached
            return cached

        try:
            df = self._try_sources(
                dataset="market_snapshot",
                target=day.date().isoformat(),
                funcs=[("eastmoney", self.eastmoney.fetch_market_snapshot)],
            )
            merged = df
            if cached is not None and not cached.empty:
                merged = pd.concat([cached, df], ignore_index=True)
                merged["code"] = merged["code"].astype(str).map(BaseWebSource.normalize_code)
                merged = merged.drop_duplicates(subset=["code"], keep="last").sort_values("code").reset_index(drop=True)

            self._write_cache_df(cache_path, merged, sort_by=["code"])

            expected_total = int(df.attrs.get("expected_total") or 0)
            failed_pages = df.attrs.get("failed_pages") or []
            if expected_total and len(merged) < expected_total:
                self._log_warning(
                    "market_snapshot_partial | date=%s loaded=%s expected=%s failed_pages=%s",
                    day.date().isoformat(),
                    len(merged),
                    expected_total,
                    ",".join(str(x) for x in failed_pages[:20]),
                )

            self._snapshot_cache[day] = merged
            return merged
        except Exception as exc:
            if cached is not None and not cached.empty:
                self._log_warning(
                    "cache_fallback | dataset=market_snapshot target=%s reason=%s",
                    day.date().isoformat(),
                    exc,
                )
                self._snapshot_cache[day] = cached
                return cached
            raise

    def _load_security_list(self, day: pd.Timestamp) -> pd.DataFrame:
        day = pd.Timestamp(day).normalize()
        if day in self._security_list_cache:
            return self._security_list_cache[day]

        cache_path = self._cache_path("metadata", f"securities_{day.strftime('%Y%m%d')}.csv")
        cached = self._read_cache_df(cache_path, parse_dates=["start_date", "end_date"])
        if day != self._today() and cached is not None and not cached.empty:
            self._security_list_cache[day] = cached
            return cached

        latest_cached = None
        if cached is None or cached.empty:
            latest_cached = self._read_latest_cache_df(
                "metadata",
                "securities",
                parse_dates=["start_date", "end_date"],
            )

        try:
            df = self._try_sources(
                dataset="security_list",
                target=day.date().isoformat(),
                funcs=[
                    ("sina", self.sina.fetch_security_list),
                    ("eastmoney", self.eastmoney.fetch_security_list),
                ],
            )
            merged = df
            if cached is not None and not cached.empty:
                merged = pd.concat([cached, df], ignore_index=True)
                merged["code"] = merged["code"].astype(str).map(BaseWebSource.normalize_code)
                merged = (
                    merged.drop_duplicates(subset=["code"], keep="last")
                    .sort_values("code")
                    .reset_index(drop=True)
                )

            if "start_date" in merged.columns and merged["start_date"].isna().any():
                try:
                    self._log_info(
                        "source_request | provider=web source=%s dataset=%s target=%s",
                        "eastmoney",
                        "security_list_enrich",
                        day.date().isoformat(),
                    )
                    enrich = self.eastmoney.fetch_security_list()
                    self._log_info(
                        "source_success | provider=web source=%s dataset=%s target=%s",
                        "eastmoney",
                        "security_list_enrich",
                        day.date().isoformat(),
                    )
                    merged = merged.merge(
                        enrich.rename(
                            columns={
                                "display_name": "em_display_name",
                                "start_date": "em_start_date",
                                "end_date": "em_end_date",
                                "is_st": "em_is_st",
                            }
                        ),
                        on="code",
                        how="left",
                    )
                    merged["display_name"] = merged["display_name"].fillna(merged["em_display_name"])
                    merged["start_date"] = merged["start_date"].fillna(merged["em_start_date"])
                    merged["end_date"] = merged["end_date"].fillna(merged["em_end_date"])
                    merged["is_st"] = merged["is_st"].fillna(merged["em_is_st"]).fillna(False)
                    merged = merged[["code", "display_name", "start_date", "end_date", "is_st"]]
                except Exception as exc:
                    self._log_warning(
                        "source_failed | provider=web source=%s dataset=%s target=%s error=%s fallback=none",
                        "eastmoney",
                        "security_list_enrich",
                        day.date().isoformat(),
                        exc,
                    )

            self._write_cache_df(cache_path, merged, sort_by=["code"])

            expected_total = int(df.attrs.get("expected_total") or 0)
            failed_pages = df.attrs.get("failed_pages") or []
            if expected_total and len(merged) < expected_total:
                self._log_warning(
                    "security_list_partial | date=%s loaded=%s expected=%s failed_pages=%s",
                    day.date().isoformat(),
                    len(merged),
                    expected_total,
                    ",".join(str(x) for x in failed_pages[:20]),
                )

            self._security_list_cache[day] = merged
            return merged
        except Exception as exc:
            if cached is not None and not cached.empty:
                self._log_warning(
                    "cache_fallback | dataset=security_list target=%s reason=%s",
                    day.date().isoformat(),
                    exc,
                )
                self._security_list_cache[day] = cached
                return cached
            if latest_cached is not None and not latest_cached.empty:
                self._log_warning(
                    "cache_fallback | dataset=security_list_latest target=%s reason=%s",
                    day.date().isoformat(),
                    exc,
                )
                self._security_list_cache[day] = latest_cached
                return latest_cached
            raise

    def _load_fundamentals_snapshot(self, day: pd.Timestamp) -> pd.DataFrame:
        day = pd.Timestamp(day).normalize()
        if day in self._fundamentals_snapshot_cache:
            return self._fundamentals_snapshot_cache[day]

        cache_path = self._cache_path("metadata", f"fundamentals_{day.strftime('%Y%m%d')}.csv")
        cached = self._read_cache_df(cache_path, parse_dates=[])
        if day != self._today() and cached is not None and not cached.empty:
            self._fundamentals_snapshot_cache[day] = cached
            return cached

        latest_cached = None
        if cached is None or cached.empty:
            latest_cached = self._read_latest_cache_df("metadata", "fundamentals", parse_dates=[])

        try:
            df = self._try_sources(
                dataset="fundamentals_snapshot",
                target=day.date().isoformat(),
                funcs=[
                    ("sina", self.sina.fetch_fundamentals_snapshot),
                    ("eastmoney", self.eastmoney.fetch_fundamentals_snapshot),
                ],
            )
            merged = df
            if cached is not None and not cached.empty:
                merged = pd.concat([cached, df], ignore_index=True)
                merged["code"] = merged["code"].astype(str).map(BaseWebSource.normalize_code)
                merged = (
                    merged.drop_duplicates(subset=["code"], keep="last")
                    .sort_values("code")
                    .reset_index(drop=True)
                )

            self._write_cache_df(cache_path, merged, sort_by=["code"])

            expected_total = int(df.attrs.get("expected_total") or 0)
            failed_pages = df.attrs.get("failed_pages") or []
            if expected_total and len(merged) < expected_total:
                self._log_warning(
                    "fundamentals_snapshot_partial | date=%s loaded=%s expected=%s failed_pages=%s",
                    day.date().isoformat(),
                    len(merged),
                    expected_total,
                    ",".join(str(x) for x in failed_pages[:20]),
                )

            self._fundamentals_snapshot_cache[day] = merged
            return merged
        except Exception as exc:
            if cached is not None and not cached.empty:
                self._log_warning(
                    "cache_fallback | dataset=fundamentals_snapshot target=%s reason=%s",
                    day.date().isoformat(),
                    exc,
                )
                self._fundamentals_snapshot_cache[day] = cached
                return cached
            if latest_cached is not None and not latest_cached.empty:
                self._log_warning(
                    "cache_fallback | dataset=fundamentals_snapshot_latest target=%s reason=%s",
                    day.date().isoformat(),
                    exc,
                )
                self._fundamentals_snapshot_cache[day] = latest_cached
                return latest_cached
            raise

    def _load_all_securities(self, day: pd.Timestamp) -> pd.DataFrame:
        day = pd.Timestamp(day).normalize()
        if day in self._securities_cache:
            return self._securities_cache[day]

        securities: pd.DataFrame | None = None
        snapshot = pd.DataFrame()

        try:
            securities = self._load_security_list(day)
        except Exception as exc:
            self._log_warning("security_list_failed | date=%s error=%s", day.date().isoformat(), exc)

        try:
            snapshot = self._load_market_snapshot(day)
        except Exception as exc:
            self._log_warning("market_snapshot_failed | date=%s error=%s", day.date().isoformat(), exc)

        if securities is not None and not securities.empty:
            sec = securities.copy()
            if not snapshot.empty:
                enrich = snapshot[["code", "display_name", "start_date", "end_date", "is_st"]].copy()
                sec = sec.merge(
                    enrich.rename(
                        columns={
                            "display_name": "snapshot_display_name",
                            "start_date": "snapshot_start_date",
                            "end_date": "snapshot_end_date",
                            "is_st": "snapshot_is_st",
                        }
                    ),
                    on="code",
                    how="left",
                )
                sec["display_name"] = sec["display_name"].fillna(sec["snapshot_display_name"])
                sec["start_date"] = sec["start_date"].fillna(sec["snapshot_start_date"])
                sec["end_date"] = sec["end_date"].fillna(sec["snapshot_end_date"])
                sec["is_st"] = sec["is_st"].fillna(sec["snapshot_is_st"]).fillna(False)
                sec = sec[["code", "display_name", "start_date", "end_date", "is_st"]]
        elif not snapshot.empty:
            self._log_warning(
                "securities_fallback_from_snapshot | date=%s loaded=%s",
                day.date().isoformat(),
                len(snapshot),
            )
            sec = snapshot[["code", "display_name", "start_date", "end_date", "is_st"]].copy()
        else:
            return pd.DataFrame(columns=["code", "display_name", "start_date", "end_date", "is_st"])

        sec["code"] = sec["code"].astype(str).map(BaseWebSource.normalize_code)
        sec = sec.drop_duplicates(subset=["code"], keep="last").sort_values("code").reset_index(drop=True)
        self._securities_cache[day] = sec
        return sec

    def _ingest_quote_snapshot(self, quotes: pd.DataFrame) -> None:
        if quotes.empty:
            return
        for _, row in quotes.iterrows():
            code = BaseWebSource.normalize_code(row["code"])
            quote_dt = pd.Timestamp(row.get("quote_dt"))
            price = pd.to_numeric(row.get("last_price"), errors="coerce")
            cum_volume = pd.to_numeric(row.get("cum_volume"), errors="coerce")
            if pd.isna(quote_dt) or pd.isna(price) or price <= 0:
                continue
            minute_key = quote_dt.floor("min")
            code_bars = self._minute_agg.setdefault(code, {})
            bar = code_bars.get(minute_key)
            delta_volume = 0.0
            if pd.notna(cum_volume):
                last_cum = self._last_quote_cum_volume.get(code)
                if last_cum is not None and float(cum_volume) >= last_cum:
                    delta_volume = float(cum_volume) - last_cum
                self._last_quote_cum_volume[code] = float(cum_volume)
            if bar is None:
                code_bars[minute_key] = {
                    "code": code,
                    "datetime": minute_key,
                    "open": float(price),
                    "high": float(price),
                    "low": float(price),
                    "close": float(price),
                    "volume": max(delta_volume, 0.0),
                    "source": "snapshot_agg",
                }
            else:
                bar["high"] = max(float(bar["high"]), float(price))
                bar["low"] = min(float(bar["low"]), float(price))
                bar["close"] = float(price)
                bar["volume"] = float(bar["volume"]) + max(delta_volume, 0.0)

            if len(code_bars) > 480:
                recent_keys = sorted(code_bars.keys())[-240:]
                self._minute_agg[code] = {k: code_bars[k] for k in recent_keys}

    def _load_daily_code(self, code: str, end_date: pd.Timestamp, count: int) -> pd.DataFrame:
        code = BaseWebSource.normalize_code(code)
        end_date = pd.Timestamp(end_date).normalize()
        if code in self._daily_cache:
            cached_df = self._daily_cache[code]
            enough = cached_df[cached_df["date"] <= end_date]
            if len(enough) >= count:
                return enough.tail(count).copy().reset_index(drop=True)

        cache_path = self._cache_path("daily", f"{code}.csv")
        disk = self._read_cache_df(cache_path, parse_dates=["date"])
        if disk is not None and not disk.empty:
            disk = disk.sort_values("date").reset_index(drop=True)
            self._daily_cache[code] = disk
            enough = disk[disk["date"] <= end_date]
            if len(enough) >= count:
                return enough.tail(count).copy().reset_index(drop=True)

        try:
            df = self._try_sources(
                dataset="daily_price",
                target=f"{code}@{end_date.date()}#{count}",
                funcs=[
                    ("sina", lambda: self.sina.fetch_daily_code(code, max(count, 80))),
                    ("tencent", lambda: self.tencent.fetch_daily_code(code, max(count, 80))),
                    ("eastmoney", lambda: self.eastmoney.fetch_daily_code(code, max(count, 80))),
                ],
            )
            df = df[df["date"] <= end_date].sort_values("date").reset_index(drop=True)
            self._daily_cache[code] = df
            self._write_cache_df(cache_path, df, sort_by=["code", "date"])
            return df.tail(count).copy().reset_index(drop=True)
        except Exception as exc:
            if disk is not None and not disk.empty:
                enough = disk[disk["date"] <= end_date]
                if not enough.empty:
                    self._log_warning(
                        "cache_fallback | dataset=daily_price target=%s reason=%s",
                        f"{code}@{end_date.date()}#{count}",
                        exc,
                    )
                    return enough.tail(count).copy().reset_index(drop=True)
            raise

    def _load_minute_day(self, code: str, trade_day: pd.Timestamp) -> pd.DataFrame:
        code = BaseWebSource.normalize_code(code)
        trade_day = pd.Timestamp(trade_day).normalize()
        key = (code, trade_day)
        if key in self._minute_cache:
            return self._minute_cache[key].copy()

        cache_path = self._cache_path("minute", f"{code}_{trade_day.strftime('%Y%m%d')}.csv")
        disk = self._read_cache_df(cache_path, parse_dates=["datetime"])
        if trade_day != self._today() and disk is not None and not disk.empty:
            self._minute_cache[key] = disk.sort_values("datetime").reset_index(drop=True)
            return self._minute_cache[key].copy()

        online_errors: Exception | None = None
        try:
            df = self._try_sources(
                dataset="minute_bars",
                target=f"{code}@{trade_day.date()}",
                funcs=[
                    ("sina", lambda: self.sina.fetch_minute_day(code, trade_day)),
                    ("tencent", lambda: self.tencent.fetch_minute_day(code, trade_day)),
                    ("eastmoney", lambda: self.eastmoney.fetch_minute_day(code, trade_day)),
                ],
            )
            df = df[df["datetime"].dt.normalize() == trade_day].sort_values("datetime").reset_index(drop=True)
            if not df.empty:
                self._minute_cache[key] = df
                self._write_cache_df(cache_path, df, sort_by=["code", "datetime"])
                return df.copy()
        except Exception as exc:
            online_errors = exc

        if trade_day == self._today():
            for source_name, fetcher in [("sina", self.sina.fetch_quote_snapshot), ("tencent", self.tencent.fetch_quote_snapshot)]:
                try:
                    quotes = fetcher([code])
                    self._ingest_quote_snapshot(quotes)
                    agg_rows = list(self._minute_agg.get(code, {}).values())
                    if agg_rows:
                        agg_df = pd.DataFrame(agg_rows)
                        agg_df = agg_df[agg_df["datetime"].dt.normalize() == trade_day].sort_values("datetime").reset_index(drop=True)
                        if not agg_df.empty:
                            self._log_warning(
                                "source_success | provider=web source=%s dataset=minute_snapshot_agg target=%s",
                                source_name,
                                f"{code}@{trade_day.date()}",
                            )
                            self._minute_cache[key] = agg_df
                            self._write_cache_df(cache_path, agg_df, sort_by=["code", "datetime"])
                            return agg_df.copy()
                except Exception as exc:
                    self._log_warning(
                        "source_failed | provider=web source=%s dataset=minute_snapshot_agg target=%s error=%s fallback=none",
                        source_name,
                        f"{code}@{trade_day.date()}",
                        exc,
                    )

        if disk is not None and not disk.empty:
            self._log_warning(
                "cache_fallback | dataset=minute_bars target=%s reason=%s",
                f"{code}@{trade_day.date()}",
                online_errors,
            )
            disk = disk.sort_values("datetime").reset_index(drop=True)
            self._minute_cache[key] = disk
            return disk.copy()

        raise WebDataError(f"minute_bars_unavailable:{code}@{trade_day.date()}:{online_errors}")

    def _estimate_fundamentals_from_history(
        self,
        codes: Sequence[str],
        dt: pd.Timestamp,
    ) -> pd.DataFrame:
        rows: list[dict[str, Any]] = []
        if not codes:
            return pd.DataFrame(columns=["code", "circulating_market_cap", "turnover_ratio"])

        dt_ts = pd.Timestamp(dt)
        day = dt_ts.normalize()
        minute_bars = self.get_minute_bars(codes, dt_ts, 240)
        minute_bars = minute_bars[minute_bars["datetime"].dt.normalize() == day]
        minute_cum = (
            minute_bars.groupby("code", as_index=False)["volume"].sum().rename(columns={"volume": "cum_volume"})
            if not minute_bars.empty
            else pd.DataFrame(columns=["code", "cum_volume"])
        )
        minute_price = self.get_minute_price(codes, dt_ts)
        minute_price = minute_price[["code", "close"]].rename(columns={"close": "last_price"})

        for code in [BaseWebSource.normalize_code(c) for c in codes]:
            daily = self._load_daily_code(code, day, 10)
            if daily.empty or "turnover_ratio" not in daily.columns:
                continue

            prev_rows = daily[(daily["date"] < day) & daily["turnover_ratio"].notna() & (daily["turnover_ratio"] > 0)]
            if prev_rows.empty:
                continue

            share_estimates = []
            for _, item in prev_rows.tail(5).iterrows():
                volume = pd.to_numeric(item.get("volume"), errors="coerce")
                turnover_ratio = pd.to_numeric(item.get("turnover_ratio"), errors="coerce")
                if pd.isna(volume) or pd.isna(turnover_ratio) or volume <= 0 or turnover_ratio <= 0:
                    continue
                share_estimates.append(float(volume) / (float(turnover_ratio) / 100.0))
            if not share_estimates:
                continue

            float_shares = float(pd.Series(share_estimates).median())
            code_price = minute_price[minute_price["code"] == code]
            code_cum = minute_cum[minute_cum["code"] == code]
            if code_price.empty or code_cum.empty:
                continue

            last_price = float(code_price.iloc[0]["last_price"])
            cum_volume = float(code_cum.iloc[0]["cum_volume"])
            turnover_ratio = cum_volume / float_shares * 100.0 if float_shares > 0 else pd.NA
            circulating_market_cap = float_shares * last_price / 1e8 if float_shares > 0 else pd.NA

            rows.append(
                {
                    "code": code,
                    "circulating_market_cap": circulating_market_cap,
                    "turnover_ratio": turnover_ratio,
                }
            )

        return pd.DataFrame(rows)

    def get_trading_days(self, start_date: str, end_date: str) -> list[pd.Timestamp]:
        key = (str(start_date), str(end_date))
        if key in self._trade_days_cache:
            return self._trade_days_cache[key]

        cache_path = self._cache_path("metadata", f"trading_days_{start_date}_{end_date}.csv")
        disk = self._read_cache_df(cache_path, parse_dates=["date"])
        if disk is not None and not disk.empty:
            days = [pd.Timestamp(item).normalize() for item in disk["date"].tolist()]
            self._trade_days_cache[key] = days
            return days

        try:
            days = self._try_sources(
                dataset="trading_days",
                target=f"{start_date}:{end_date}",
                funcs=[
                    ("sina", lambda: self.sina.fetch_trading_days(start_date, end_date)),
                    ("tencent", lambda: self.tencent.fetch_trading_days(start_date, end_date)),
                ],
            )
            df = pd.DataFrame({"date": days})
            self._write_cache_df(cache_path, df, sort_by=["date"])
            self._trade_days_cache[key] = days
            return days
        except Exception as exc:
            self._set_market_data_unavailable(pd.Timestamp(start_date), f"trading_days_unavailable:{exc}")
            return []

    def get_all_securities(self, date: str | pd.Timestamp) -> pd.DataFrame:
        date_ts = pd.Timestamp(date).normalize()
        self._prune_runtime_memory(date_ts)
        try:
            return self._load_all_securities(date_ts)
        except Exception as exc:
            self._set_market_data_unavailable(date_ts, f"securities_unavailable:{exc}")
            return pd.DataFrame(columns=["code", "display_name", "start_date", "end_date", "is_st"])

    def get_daily_price(
        self, codes: Iterable[str], end_date: str | pd.Timestamp, count: int
    ) -> pd.DataFrame:
        code_list = [BaseWebSource.normalize_code(c) for c in codes]
        if not code_list:
            return pd.DataFrame(
                columns=["code", "date", "open", "high", "low", "close", "pre_close", "volume"]
            )

        end_ts = pd.Timestamp(end_date).normalize()
        self._prune_runtime_memory(end_ts)
        frames: list[pd.DataFrame] = []
        with ThreadPoolExecutor(max_workers=min(self.max_workers, len(code_list))) as executor:
            future_map = {
                executor.submit(self._load_daily_code, code, end_ts, int(count)): code for code in code_list
            }
            for future in as_completed(future_map):
                code = future_map[future]
                try:
                    df = future.result()
                    if not df.empty:
                        frames.append(df.tail(int(count)))
                except Exception as exc:
                    self._log_warning(
                        "daily_code_skipped | code=%s end_date=%s count=%s reason=%s",
                        code,
                        end_ts.date(),
                        count,
                        exc,
                    )
        if not frames:
            self._set_market_data_unavailable(end_ts, "daily_price_unavailable")
            return pd.DataFrame(
                columns=["code", "date", "open", "high", "low", "close", "pre_close", "volume"]
            )
        self._set_market_data_available()
        out = pd.concat(frames, ignore_index=True).sort_values(["code", "date"]).reset_index(drop=True)
        return out

    def get_minute_bars(
        self, codes: Iterable[str], end_dt: pd.Timestamp, count: int
    ) -> pd.DataFrame:
        code_list = [BaseWebSource.normalize_code(c) for c in codes]
        if not code_list:
            return pd.DataFrame(columns=["code", "datetime", "open", "high", "low", "close", "volume"])

        dt_ts = pd.Timestamp(end_dt)
        self._prune_runtime_memory(dt_ts)
        trade_day = dt_ts.normalize()
        frames: list[pd.DataFrame] = []
        with ThreadPoolExecutor(max_workers=min(self.max_workers, len(code_list))) as executor:
            future_map = {
                executor.submit(self._load_minute_day, code, trade_day): code for code in code_list
            }
            for future in as_completed(future_map):
                code = future_map[future]
                try:
                    df = future.result()
                    sub = df[df["datetime"] <= dt_ts].sort_values("datetime").tail(int(count))
                    if not sub.empty:
                        frames.append(sub)
                except Exception as exc:
                    self._log_warning(
                        "minute_code_skipped | code=%s dt=%s count=%s reason=%s",
                        code,
                        dt_ts,
                        count,
                        exc,
                    )
        if not frames:
            self._set_market_data_unavailable(dt_ts, "minute_bars_unavailable")
            return pd.DataFrame(columns=["code", "datetime", "open", "high", "low", "close", "volume"])
        self._set_market_data_available()
        return pd.concat(frames, ignore_index=True).sort_values(["code", "datetime"]).reset_index(drop=True)

    def get_minute_price(self, codes: Iterable[str], dt: pd.Timestamp) -> pd.DataFrame:
        bars = self.get_minute_bars(codes, dt, 1)
        if bars.empty:
            return bars
        return bars.groupby("code", as_index=False).tail(1).reset_index(drop=True)

    def get_fundamentals(self, codes: Iterable[str], date: str | pd.Timestamp) -> pd.DataFrame:
        code_list = [BaseWebSource.normalize_code(c) for c in codes]
        if not code_list:
            return pd.DataFrame(columns=["code", "circulating_market_cap", "turnover_ratio"])

        dt_ts = pd.Timestamp(date)
        self._prune_runtime_memory(dt_ts)
        day = dt_ts.normalize()
        rows: list[pd.DataFrame] = []

        try:
            snapshot = self._load_fundamentals_snapshot(day)
            snap_sub = snapshot[snapshot["code"].isin(code_list)][["code", "circulating_market_cap", "turnover_ratio"]].copy()
            if not snap_sub.empty:
                rows.append(snap_sub)
        except Exception as exc:
            self._log_warning("fundamentals_snapshot_failed | date=%s error=%s", day.date(), exc)

        merged = pd.concat(rows, ignore_index=True) if rows else pd.DataFrame(columns=["code", "circulating_market_cap", "turnover_ratio"])
        present = set(merged["code"].tolist()) if not merged.empty else set()
        missing = [code for code in code_list if code not in present]

        if missing:
            derived = self._estimate_fundamentals_from_history(missing, dt_ts)
            if not derived.empty:
                merged = pd.concat([merged, derived], ignore_index=True)

        if merged.empty:
            self._set_market_data_unavailable(dt_ts, "fundamentals_unavailable")
            return pd.DataFrame(columns=["code", "circulating_market_cap", "turnover_ratio"])

        self._set_market_data_available()
        merged = merged.drop_duplicates(subset=["code"], keep="first").reset_index(drop=True)
        return merged[["code", "circulating_market_cap", "turnover_ratio"]]

    def get_current_data(self, codes: Iterable[str], dt: pd.Timestamp) -> pd.DataFrame:
        code_list = [BaseWebSource.normalize_code(c) for c in codes]
        if not code_list:
            return pd.DataFrame(
                columns=[
                    "code",
                    "last_price",
                    "is_st",
                    "paused",
                    "pre_close",
                    "upper_limit",
                    "lower_limit",
                    "turnover_ratio",
                    "circulating_market_cap",
                ]
            )

        dt_ts = pd.Timestamp(dt)
        self._prune_runtime_memory(dt_ts)
        minute = self.get_minute_price(code_list, dt_ts)
        daily = self.get_daily_price(code_list, dt_ts.normalize(), 2)
        funda = self.get_fundamentals(code_list, dt_ts)
        sec = self.get_all_securities(dt_ts.normalize())

        minute_latest = minute[["code", "close"]].rename(columns={"close": "last_price"}) if not minute.empty else pd.DataFrame(columns=["code", "last_price"])
        daily_last = (
            daily.sort_values(["code", "date"]).groupby("code", as_index=False).tail(1)
            if not daily.empty
            else pd.DataFrame(columns=["code", "date", "close", "pre_close"])
        )
        if not daily_last.empty:
            daily_last = daily_last[["code", "date", "close", "pre_close"]].rename(columns={"close": "daily_close"})

        result = pd.DataFrame({"code": code_list})
        result = result.merge(minute_latest, on="code", how="left")
        result = result.merge(daily_last, on="code", how="left")
        result = result.merge(funda, on="code", how="left")
        if not sec.empty:
            result = result.merge(sec[["code", "is_st"]], on="code", how="left")
        else:
            result["is_st"] = False

        result["pre_close"] = pd.to_numeric(result.get("pre_close"), errors="coerce")
        # Compatibility layer: if current day daily row is missing, fallback to latest close.
        need_pre = result["pre_close"].isna() | (result["pre_close"] <= 0)
        result.loc[need_pre, "pre_close"] = pd.to_numeric(result.loc[need_pre, "daily_close"], errors="coerce")
        result["paused"] = result["last_price"].isna() | (pd.to_numeric(result["last_price"], errors="coerce") <= 0)
        result["is_st"] = result["is_st"].fillna(False).astype(bool)
        result["upper_limit"] = (pd.to_numeric(result["pre_close"], errors="coerce") * 1.1).round(2)
        result["lower_limit"] = (pd.to_numeric(result["pre_close"], errors="coerce") * 0.9).round(2)

        return result[
            [
                "code",
                "last_price",
                "is_st",
                "paused",
                "pre_close",
                "upper_limit",
                "lower_limit",
                "turnover_ratio",
                "circulating_market_cap",
            ]
        ].reset_index(drop=True)

    def get_trading_minutes(self, start_date: str, end_date: str) -> list[pd.Timestamp]:
        minutes: list[pd.Timestamp] = []
        for day in self.get_trading_days(start_date, end_date):
            morning = pd.date_range(
                start=day + pd.Timedelta(hours=9, minutes=31),
                end=day + pd.Timedelta(hours=11, minutes=30),
                freq="1min",
            )
            afternoon = pd.date_range(
                start=day + pd.Timedelta(hours=13, minutes=1),
                end=day + pd.Timedelta(hours=15, minutes=0),
                freq="1min",
            )
            minutes.extend(morning.tolist())
            minutes.extend(afternoon.tolist())
        return minutes
