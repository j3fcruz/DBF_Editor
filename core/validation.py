"""
Field validation and value conversion for DBF fields.

Every value that reaches the DBF engine passes through ``coerce_value``.
It turns user input (usually text typed into a grid cell) into the Python
type the dbf library expects, and rejects anything that would otherwise be
silently truncated, rounded, or rejected by the library.
"""
from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Optional

TRUE_WORDS = {'T', 'TRUE', 'Y', 'YES', '1'}
FALSE_WORDS = {'F', 'FALSE', 'N', 'NO', '0'}
DATE_FORMATS = ('%Y-%m-%d', '%Y%m%d', '%d/%m/%Y', '%m/%d/%Y', '%Y/%m/%d')
DATETIME_FORMATS = ('%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d %H:%M')


class UnreadableValue(str):
    """Raw text of a field value the dbf library could not parse (e.g. letters
    in a numeric field). Displayed as-is; the file bytes are not changed
    unless the user replaces the value."""
    __slots__ = ()


class FieldValidationError(ValueError):
    """Raised when a value cannot be stored in a field without data loss."""


@dataclass(frozen=True)
class FieldSpec:
    name: str
    type: str          # single letter: C N F D L M I B Y T
    width: int
    decimals: int = 0


def type_letter(code: Any) -> str:
    """dbf returns the field type as an int (e.g. 78) - normalise to 'N'."""
    if isinstance(code, int):
        return chr(code)
    if isinstance(code, bytes):
        return code.decode('ascii')
    return str(code)


def _is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == '')


def _coerce_numeric(spec: FieldSpec, value: Any) -> Optional[Decimal]:
    if _is_blank(value):
        return None
    if isinstance(value, bool):
        raise FieldValidationError(f"{spec.name}: a true/false value is not a number")
    try:
        num = Decimal(str(value).strip().replace(',', '')) if not isinstance(value, Decimal) else value
    except InvalidOperation:
        raise FieldValidationError(f"{spec.name}: '{value}' is not a number")
    if not num.is_finite():
        raise FieldValidationError(f"{spec.name}: '{value}' is not a finite number")

    exponent = num.normalize().as_tuple().exponent
    places = -exponent if isinstance(exponent, int) and exponent < 0 else 0
    if places > spec.decimals:
        raise FieldValidationError(
            f"{spec.name}: {value} has {places} decimal places; "
            f"the field allows {spec.decimals}. Round it first - "
            f"values are not rounded automatically."
        )
    # Text that would be written: sign + digits + '.' + decimals
    text = f"{num:.{spec.decimals}f}"
    if len(text) > spec.width:
        raise FieldValidationError(
            f"{spec.name}: {value} needs {len(text)} characters "
            f"but the field width is {spec.width} (N({spec.width},{spec.decimals}))"
        )
    return num


def _coerce_date(spec: FieldSpec, value: Any) -> Optional[_dt.date]:
    if _is_blank(value):
        return None
    if isinstance(value, _dt.datetime):
        if value.time() != _dt.time(0, 0):
            raise FieldValidationError(f"{spec.name}: date fields cannot hold a time ({value})")
        return value.date()
    if isinstance(value, _dt.date):
        return value
    text = str(value).strip()
    for fmt in DATE_FORMATS:
        try:
            return _dt.datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise FieldValidationError(f"{spec.name}: '{value}' is not a valid date (use YYYY-MM-DD)")


def _coerce_datetime(spec: FieldSpec, value: Any) -> Optional[_dt.datetime]:
    if _is_blank(value):
        return None
    if isinstance(value, _dt.datetime):
        return value
    if isinstance(value, _dt.date):
        return _dt.datetime(value.year, value.month, value.day)
    text = str(value).strip()
    for fmt in DATETIME_FORMATS + DATE_FORMATS:
        try:
            return _dt.datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise FieldValidationError(f"{spec.name}: '{value}' is not a valid date/time (use YYYY-MM-DD HH:MM:SS)")


def _coerce_logical(spec: FieldSpec, value: Any) -> Optional[bool]:
    if _is_blank(value):
        return None
    if isinstance(value, bool):
        return value
    text = str(value).strip().upper()
    if text in TRUE_WORDS:
        return True
    if text in FALSE_WORDS:
        return False
    if text == '?':
        return None
    raise FieldValidationError(f"{spec.name}: '{value}' is not a logical value (use T or F)")


def _coerce_integer(spec: FieldSpec, value: Any) -> Optional[int]:
    if _is_blank(value):
        return None
    try:
        num = Decimal(str(value).strip())
    except InvalidOperation:
        raise FieldValidationError(f"{spec.name}: '{value}' is not an integer")
    if num != num.to_integral_value():
        raise FieldValidationError(f"{spec.name}: '{value}' is not a whole number")
    i = int(num)
    if not -2**31 <= i < 2**31:
        raise FieldValidationError(f"{spec.name}: {value} is outside the 32-bit integer range")
    return i


def coerce_value(spec: FieldSpec, value: Any, encoding: str = 'ascii') -> Any:
    """Convert ``value`` for storage in ``spec``; raise FieldValidationError on any loss."""
    t = spec.type
    if t == 'C':
        # DBF pads character fields with spaces, so trailing spaces are not data
        text = '' if value is None else str(value).rstrip(' ')
        try:
            size = len(text.encode(encoding))
        except (UnicodeEncodeError, LookupError):
            raise FieldValidationError(
                f"{spec.name}: '{text}' contains characters that cannot be stored "
                f"in this file's code page ({encoding})"
            )
        if size > spec.width:
            raise FieldValidationError(
                f"{spec.name}: text is {size} bytes but the field width is {spec.width}. "
                f"Shorten it - text is never truncated automatically."
            )
        return text
    if t == 'M':
        text = '' if value is None else str(value)
        try:
            text.encode(encoding)
        except (UnicodeEncodeError, LookupError):
            raise FieldValidationError(
                f"{spec.name}: memo contains characters that cannot be stored in code page {encoding}"
            )
        return text
    if t in ('N', 'F'):
        return _coerce_numeric(spec, value)
    if t == 'D':
        return _coerce_date(spec, value)
    if t == 'L':
        return _coerce_logical(spec, value)
    if t == 'I':
        return _coerce_integer(spec, value)
    if t == 'T':
        return _coerce_datetime(spec, value)
    if t in ('B', 'Y'):
        if _is_blank(value):
            return None
        try:
            return float(Decimal(str(value).strip())) if t == 'B' else Decimal(str(value).strip())
        except InvalidOperation:
            raise FieldValidationError(f"{spec.name}: '{value}' is not a number")
    raise FieldValidationError(f"{spec.name}: field type '{t}' is not supported for editing")


def format_value(spec: FieldSpec, value: Any) -> str:
    """Render a stored value as text for the grid / exports."""
    if value is None:
        return ''
    if isinstance(value, UnreadableValue):
        return str(value)
    t = spec.type
    if t == 'C':
        return str(value).rstrip()
    if t in ('N', 'F'):
        if isinstance(value, (int, float, Decimal)):
            return f"{Decimal(str(value)):.{spec.decimals}f}"
        return str(value).strip()
    if t == 'L':
        return 'T' if value else 'F'
    if t == 'D':
        return value.isoformat() if hasattr(value, 'isoformat') else str(value)
    if t == 'T':
        return value.strftime('%Y-%m-%d %H:%M:%S') if hasattr(value, 'strftime') else str(value)
    return str(value)
