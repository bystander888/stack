from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
import re

import pandas as pd

from sim_trader.config import DEFAULT_CONFIG


DATE_RE = re.compile(r"(\d{8})")


@dataclass(slots=True)
class DayCoverage:
    date: pd.Timestamp
    securities_rows: int = 0
    fundamentals_rows: int = 0
    snapshot_rows: int = 0
    minute_files: int = 0
    minute_codes: int = 0
    minute_rows: int = 0
    daily_codes: int = 0

    def to_row(self) -> dict[str, object]:
        securities_base = self.securities_rows if self.securities_rows > 0 else None
        return {
            "date": self.date.strftime("%Y-%m-%d"),
            "securities_rows": self.securities_rows,
            "fundamentals_rows": self.fundamentals_rows,
            "snapshot_rows": self.snapshot_rows,
            "minute_files": self.minute_files,
            "minute_codes": self.minute_codes,
            "minute_rows": self.minute_rows,
            "daily_codes": self.daily_codes,
            "fundamentals_pct": _pct(self.fundamentals_rows, securities_base),
            "snapshot_pct": _pct(self.snapshot_rows, securities_base),
            "minute_pct": _pct(self.minute_codes, securities_base),
            "daily_pct": _pct(self.daily_codes, securities_base),
            "notes": self.build_notes(),
        }

    def build_notes(self) -> str:
        notes: list[str] = []
        if self.securities_rows == 0:
            notes.append("missing_securities")
        if self.fundamentals_rows == 0:
            notes.append("missing_fundamentals")
        if self.snapshot_rows == 0:
            notes.append("missing_snapshot")
        if self.minute_codes == 0:
            notes.append("missing_minute")
        if self.daily_codes == 0:
            notes.append("missing_daily")
        if not notes:
            return "ok"
        return ",".join(notes)


def _pct(numerator: int, denominator: int | None) -> str:
    if denominator in (None, 0):
        return "-"
    return f"{numerator / denominator * 100:.1f}%"


def _extract_date(path: Path) -> pd.Timestamp | None:
    match = DATE_RE.search(path.stem)
    if not match:
        return None
    return pd.to_datetime(match.group(1), format="%Y%m%d", errors="coerce")


def _count_csv_rows(path: Path) -> int:
    try:
        with path.open("r", encoding="utf-8") as f:
            return max(sum(1 for _ in f) - 1, 0)
    except Exception:
        return 0


def _scan_metadata(cache_dir: Path, coverage: dict[pd.Timestamp, DayCoverage]) -> None:
    metadata_dir = cache_dir / "metadata"
    if not metadata_dir.exists():
        return

    for path in sorted(metadata_dir.glob("*.csv")):
        day = _extract_date(path)
        if day is None or pd.isna(day):
            continue
        item = coverage.setdefault(day.normalize(), DayCoverage(date=day.normalize()))
        rows = _count_csv_rows(path)
        stem = path.stem
        if stem.startswith("securities_"):
            item.securities_rows = rows
        elif stem.startswith("fundamentals_"):
            item.fundamentals_rows = rows
        elif stem.startswith("snapshot_"):
            item.snapshot_rows = rows


def _scan_minute(cache_dir: Path, coverage: dict[pd.Timestamp, DayCoverage]) -> None:
    minute_dir = cache_dir / "minute"
    if not minute_dir.exists():
        return

    minute_counts: dict[pd.Timestamp, dict[str, int]] = {}
    for path in sorted(minute_dir.glob("*.csv")):
        day = _extract_date(path)
        if day is None or pd.isna(day):
            continue
        day = day.normalize()
        bucket = minute_counts.setdefault(day, {"files": 0, "rows": 0})
        bucket["files"] += 1
        bucket["rows"] += _count_csv_rows(path)

    for day, stats in minute_counts.items():
        item = coverage.setdefault(day, DayCoverage(date=day))
        item.minute_files = stats["files"]
        item.minute_codes = stats["files"]
        item.minute_rows = stats["rows"]


def _scan_daily(cache_dir: Path, coverage: dict[pd.Timestamp, DayCoverage]) -> None:
    daily_dir = cache_dir / "daily"
    if not daily_dir.exists():
        return

    daily_files = sorted(daily_dir.glob("*.csv"))
    if not daily_files or not coverage:
        return

    target_days = sorted(coverage.keys())
    for path in daily_files:
        try:
            df = pd.read_csv(path, usecols=["date"])
        except Exception:
            continue
        if df.empty:
            continue
        dates = pd.to_datetime(df["date"], errors="coerce").dropna()
        if dates.empty:
            continue
        min_date = dates.min().normalize()
        max_date = dates.max().normalize()
        for day in target_days:
            if min_date <= day <= max_date:
                coverage[day].daily_codes += 1


def build_report(cache_dir: Path) -> pd.DataFrame:
    coverage: dict[pd.Timestamp, DayCoverage] = {}
    _scan_metadata(cache_dir, coverage)
    _scan_minute(cache_dir, coverage)
    _scan_daily(cache_dir, coverage)

    if not coverage:
        return pd.DataFrame(
            columns=[
                "date",
                "securities_rows",
                "fundamentals_rows",
                "snapshot_rows",
                "minute_files",
                "minute_codes",
                "minute_rows",
                "daily_codes",
                "fundamentals_pct",
                "snapshot_pct",
                "minute_pct",
                "daily_pct",
                "notes",
            ]
        )

    rows = [coverage[day].to_row() for day in sorted(coverage.keys())]
    return pd.DataFrame(rows)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Cache coverage diagnostic report")
    parser.add_argument(
        "--cache-dir",
        default=str(DEFAULT_CONFIG.web_cache_dir),
        help="缓存目录，默认 sim_trader/cache/web_real",
    )
    parser.add_argument(
        "--date",
        default="",
        help="仅查看指定日期，格式 YYYY-MM-DD",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    cache_dir = Path(args.cache_dir)
    report = build_report(cache_dir)

    if args.date:
        target = pd.Timestamp(args.date).normalize().strftime("%Y-%m-%d")
        report = report[report["date"] == target]

    if report.empty:
        print("No cache coverage data found.")
        return

    print(report.to_string(index=False))


if __name__ == "__main__":
    main()
