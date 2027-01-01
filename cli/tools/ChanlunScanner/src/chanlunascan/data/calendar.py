"""交易日历判断（标准库实现）。

口径：

- 周末（周六、周日）默认休市；
- 命中 ``holidays`` / ``dates`` / ``closed_dates`` 的日期视为节假日休市；
- 显式 ``workdays`` / ``trading_workdays`` / ``open_dates`` 可覆盖周末规则，
  用于交易所明确安排的调休开市日；
- 其余日期按工作日处理。

边界说明：

- 本模块不内置未经交易所公告核实的具体节假日日期；``default_holidays``
  返回空集合，节假日日期应由配置或本地日历缓存导入。
- 国务院调休上班的周末并不自动等于 A 股开市日。只有交易所公告明确开市
  时，才应写入 ``workdays`` / ``trading_workdays``；仅作为行政补班记录的
  日期可放入 ``statutory_workdays``，不要用于交易闸门。
- 本模块只做日期判断和离线日历文件读取，不发起网络请求，也不触发定时任务。
"""

from __future__ import annotations

import csv
import datetime as dt
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Set

DATE_FMT = "%Y-%m-%d"

_HOLIDAY_KEYS = (
    "holidays",
    "dates",
    "closed_dates",
    "non_trading_dates",
    "rest_dates",
    "休市日期",
    "节假日",
)
_WORKDAY_KEYS = (
    "workdays",
    "trading_workdays",
    "makeup_workdays",
    "open_dates",
    "trade_dates",
    "开市日期",
    "补班日",
)
_DATE_COLUMNS = (
    "date",
    "trade_date",
    "calendar_date",
    "day",
    "日期",
    "交易日期",
)
_TYPE_COLUMNS = (
    "type",
    "status",
    "day_type",
    "calendar_type",
    "is_trading_day",
    "is_open",
    "is_closed",
    "类型",
    "状态",
)
_CLOSED_TOKENS = {
    "holiday",
    "closed",
    "non_trading",
    "non-trading",
    "休市",
    "节假日",
    "放假",
    "非交易日",
    "false",
    "0",
    "no",
    "否",
}
_OPEN_TOKENS = {
    "workday",
    "trading_day",
    "trading",
    "open",
    "makeup",
    "makeup_workday",
    "开市",
    "交易日",
    "补班",
    "补班日",
    "true",
    "1",
    "yes",
    "是",
}


class CalendarConfigError(ValueError):
    """交易日历配置或本地日历缓存无法解析。"""


def parse_date(value: Any) -> dt.date:
    """解析 ``YYYY-MM-DD``（兼容 ``YYYY/M/D``）；非法格式抛出 ValueError。"""
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    text = str(value).strip().replace("/", "-")
    try:
        return dt.datetime.strptime(text[:10], DATE_FMT).date()
    except (ValueError, TypeError) as exc:
        raise ValueError(f"非法日期: {value!r}") from exc


def default_holidays() -> Set[str]:
    """返回内置默认节假日集合（当前为空；日期以交易所公告/配置为准）。"""
    return set()


def normalize_dates(values: Any, field_name: str = "dates") -> set[dt.date]:
    """把日期列表、逗号分隔字符串或单个日期归一化为 ``date`` 集合。"""
    if values is None:
        return set()
    if isinstance(values, (dt.date, str)):
        raw_values = [values]
    elif isinstance(values, Iterable):
        raw_values = list(values)
    else:
        raise CalendarConfigError(f"{field_name} 必须是日期列表或日期字符串")

    result: set[dt.date] = set()
    for item in raw_values:
        if item is None or item == "":
            continue
        try:
            if isinstance(item, str) and "," in item:
                for part in item.split(","):
                    if part.strip():
                        result.add(parse_date(part.strip()))
            else:
                result.add(parse_date(item))
        except ValueError as exc:
            raise CalendarConfigError(f"{field_name} 包含非法日期: {item!r}") from exc
    return result


def _first_list(data: dict[str, Any], keys: tuple[str, ...]) -> list[Any]:
    for key in keys:
        value = data.get(key)
        if isinstance(value, list):
            return value
        if isinstance(value, str) and value.strip():
            return [value]
    return []


def _as_bool_token(value: Any) -> bool | None:
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "y", "是", "开市", "交易日"}:
        return True
    if text in {"0", "false", "no", "n", "否", "休市", "节假日", "非交易日"}:
        return False
    return None


def _classify_csv_row(row: dict[str, str]) -> tuple[dt.date, bool] | None:
    date_text = ""
    for column in _DATE_COLUMNS:
        date_text = str(row.get(column) or "").strip()
        if date_text:
            break
    if not date_text:
        return None

    day = parse_date(date_text)
    type_text = ""
    for column in _TYPE_COLUMNS:
        type_text = str(row.get(column) or "").strip()
        if type_text:
            break

    if not type_text:
        # 仅包含日期列的 CSV 默认按休市日处理；需要开市日时应显式写类型。
        return day, False

    boolean = _as_bool_token(type_text)
    if boolean is not None:
        return day, boolean

    token = type_text.lower()
    if any(closed in token for closed in ("holiday", "closed", "non_trading", "休市", "节假日", "放假")):
        return day, False
    if any(open_token in token for open_token in ("trading", "open", "workday", "makeup", "开市", "交易", "补班")):
        return day, True
    return None


def load_calendar_file(path: str | Path) -> tuple[set[dt.date], set[dt.date]]:
    """读取离线 JSON/CSV 交易日历缓存。

    JSON 支持 ``holidays/dates/closed_dates`` 与
    ``workdays/trading_workdays/open_dates`` 等常见字段；CSV 支持
    ``date,type``、``date,is_trading_day`` 等列。
    """
    calendar_path = Path(path).expanduser()
    if not calendar_path.exists():
        raise CalendarConfigError(f"交易日历文件不存在: {calendar_path}")

    try:
        if calendar_path.suffix.lower() == ".csv":
            holidays: set[dt.date] = set()
            workdays: set[dt.date] = set()
            with calendar_path.open("r", encoding="utf-8-sig", newline="") as handle:
                reader = csv.DictReader(handle)
                for row in reader:
                    classified = _classify_csv_row(row)
                    if classified is None:
                        continue
                    day, is_open = classified
                    if is_open:
                        workdays.add(day)
                    else:
                        holidays.add(day)
            return holidays, workdays

        with calendar_path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        if not isinstance(data, dict):
            raise CalendarConfigError("JSON 日历顶层必须是对象")
        if isinstance(data.get("calendar"), dict):
            data = data["calendar"]

        holidays = normalize_dates(
            _first_list(data, _HOLIDAY_KEYS), "calendar_file.holidays"
        )
        workdays = normalize_dates(
            _first_list(data, _WORKDAY_KEYS), "calendar_file.workdays"
        )
        return holidays, workdays
    except CalendarConfigError:
        raise
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, csv.Error, ValueError) as exc:
        raise CalendarConfigError(
            f"解析交易日历文件失败 {calendar_path}: {exc}"
        ) from exc


@dataclass(frozen=True)
class TradingCalendar:
    """可用于夜间任务闸门的交易日历快照。"""

    holidays: frozenset[dt.date] = frozenset()
    workdays: frozenset[dt.date] = frozenset()
    weekend_closed: bool = True
    source: str = "inline"
    source_path: Path | None = None
    loaded_at: str | None = None
    warnings: tuple[str, ...] = field(default_factory=tuple)
    load_error: str | None = None

    def decide(self, date_value: Any) -> dict[str, Any]:
        """返回日期是否可交易及机器可读原因。"""
        day = parse_date(date_value)
        date_str = day.isoformat()

        # 显式交易所开市/调休补班安排优先于普通周末规则。
        if day in self.workdays:
            return {
                "is_trading_day": True,
                "reason": "explicit_trading_workday",
                "date": date_str,
                "calendar_source": self.source,
            }
        if day in self.holidays:
            return {
                "is_trading_day": False,
                "reason": "exchange_holiday_closed",
                "date": date_str,
                "calendar_source": self.source,
            }
        if self.weekend_closed and day.weekday() >= 5:
            return {
                "is_trading_day": False,
                "reason": "weekend_closed",
                "date": date_str,
                "calendar_source": self.source,
            }
        return {
            "is_trading_day": True,
            "reason": "weekday",
            "date": date_str,
            "calendar_source": self.source,
        }

    def is_trading_day(self, date_value: Any) -> bool:
        return bool(self.decide(date_value)["is_trading_day"])


def load_trading_calendar(
    config: dict[str, Any] | None,
    *,
    strict: bool = True,
    now: Any = None,
) -> TradingCalendar:
    """从 ``holidays`` 配置和可选本地日历文件加载日历。

    :param strict: 为 ``True`` 时，非法日期或日历文件会抛出
        :class:`CalendarConfigError`；为 ``False`` 时记录 ``load_error``
        并回退到周末规则与仍可解析的内联日期。
    """
    cfg = config or {}
    holiday_cfg = cfg.get("holidays", {}) or {}
    nightly_cfg = cfg.get("nightly", {}) or {}
    if not isinstance(holiday_cfg, dict):
        raise CalendarConfigError("holidays 配置必须是对象")
    if not isinstance(nightly_cfg, dict):
        raise CalendarConfigError("nightly 配置必须是对象")

    loaded_at = (
        now.astimezone().isoformat(timespec="seconds")
        if isinstance(now, dt.datetime)
        else dt.datetime.now().astimezone().isoformat(timespec="seconds")
    )
    weekend_closed = bool(
        nightly_cfg.get(
            "weekend_closed",
            holiday_cfg.get("weekend_closed", True),
        )
    )
    warnings: list[str] = []
    load_error: str | None = None
    holidays: set[dt.date] = set()
    workdays: set[dt.date] = set()
    inline_loaded = False

    if holiday_cfg.get("enabled", True):
        try:
            holidays = normalize_dates(holiday_cfg.get("dates"), "holidays.dates")
            workdays = normalize_dates(holiday_cfg.get("workdays"), "holidays.workdays")
            inline_loaded = bool(holidays or workdays)
        except CalendarConfigError as exc:
            if strict:
                raise
            load_error = str(exc)
            warnings.append(str(exc))

    calendar_file = (
        holiday_cfg.get("calendar_file")
        or nightly_cfg.get("calendar_file")
        or nightly_cfg.get("trading_calendar_file")
    )
    source_path: Path | None = None
    file_loaded = False
    if calendar_file:
        try:
            file_holidays, file_workdays = load_calendar_file(calendar_file)
            holidays.update(file_holidays)
            workdays.update(file_workdays)
            source_path = Path(calendar_file).expanduser().resolve()
            file_loaded = True
        except CalendarConfigError as exc:
            if strict:
                raise
            load_error = str(exc)
            warnings.append(str(exc))

    if not holidays and not workdays and not calendar_file:
        warnings.append(
            "holiday_calendar_not_configured: 未配置节假日日期或日历文件；"
            "当前只能按周末规则判断，工作日临时休市需补充交易所日历"
        )

    if file_loaded and inline_loaded:
        source = "mixed"
    elif file_loaded:
        source = "file"
    elif inline_loaded:
        source = "inline"
    else:
        source = "weekend_rule_only"

    return TradingCalendar(
        holidays=frozenset(holidays),
        workdays=frozenset(workdays),
        weekend_closed=weekend_closed,
        source=source,
        source_path=source_path,
        loaded_at=loaded_at,
        warnings=tuple(warnings),
        load_error=load_error,
    )


def is_trading_day(
    date_value: str,
    holidays: Iterable[str] | Set[str] | None = None,
    weekend_off: bool = True,
    workdays: Iterable[str] | Set[str] | None = None,
) -> bool:
    """判断给定日期是否为交易日（保留旧版纯函数接口）。"""
    day = parse_date(date_value)
    holiday_set = {parse_date(h) for h in (holidays or [])}
    workday_set = {parse_date(w) for w in (workdays or [])}
    calendar = TradingCalendar(
        holidays=frozenset(holiday_set),
        workdays=frozenset(workday_set),
        weekend_closed=weekend_off,
        source="legacy",
    )
    return calendar.is_trading_day(day)


def filter_trading_days(
    dates: Iterable[str],
    holidays: Iterable[str] | Set[str] | None = None,
    weekend_off: bool = True,
    workdays: Iterable[str] | Set[str] | None = None,
) -> list[str]:
    """从日期序列中保留交易日，保持原始顺序。"""
    return [
        d
        for d in dates
        if is_trading_day(d, holidays, weekend_off, workdays)
    ]
