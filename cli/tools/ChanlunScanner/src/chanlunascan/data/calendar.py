"""交易日历判断（纯函数，仅标准库）。

口径：
- 周末（周六、周日）默认休市；
- 命中 ``holidays`` 集合的日期视为节假日休市；
- 其余为交易日。

边界说明：
- 本模块**不内置未经交易所公告核实的具体节假日日期**；``default_holidays`` 返回空集合，
  节假日日期应由配置文件或后续日历数据导入（交易所公告为准），避免在代码中编造休市日。
- 法定调休导致的"周末补班交易日"当前不识别；如需支持，可在配置中提供 ``workdays`` 集合。
- 本模块只做日期判断，不发起行情请求，也不触发定时任务。
"""

from __future__ import annotations

import datetime as dt
from typing import Iterable, Set

DATE_FMT = "%Y-%m-%d"


def parse_date(value: str) -> dt.date:
    """解析 ``YYYY-MM-DD`` 日期；格式非法抛出 :class:`ValueError`。"""
    return dt.datetime.strptime(str(value)[:10], DATE_FMT).date()


def default_holidays() -> Set[str]:
    """返回内置默认节假日集合（当前为空；节假日日期由配置 / 日历导入）。"""
    return set()


def is_trading_day(
    date_value: str,
    holidays: Iterable[str] | Set[str] | None = None,
    weekend_off: bool = True,
    workdays: Iterable[str] | Set[str] | None = None,
) -> bool:
    """判断给定日期是否为交易日。

    :param date_value: ``YYYY-MM-DD`` 日期字符串。
    :param holidays: 节假日（休市）日期集合。
    :param weekend_off: 是否默认周末休市。
    :param workdays: 调休补班工作日集合（周末但开市）；命中则覆盖周末休市判断。
    """
    day = parse_date(date_value)
    holiday_set = {str(h)[:10] for h in (holidays or [])}
    workday_set = {str(w)[:10] for w in (workdays or [])}
    date_str = day.strftime(DATE_FMT)

    if date_str in workday_set:
        return True
    if date_str in holiday_set:
        return False
    if weekend_off and day.weekday() >= 5:  # 5=周六 6=周日
        return False
    return True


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
