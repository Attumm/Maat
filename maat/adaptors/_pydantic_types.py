import collections.abc as _cabc
import dataclasses
from datetime import date, datetime, time, timedelta, timezone
import decimal
import enum
import functools
from ipaddress import IPv4Address, IPv6Address
import math
from pathlib import Path, PosixPath, PurePath, PurePosixPath, PureWindowsPath, WindowsPath
import re
from typing import Any, Literal, TypeVar, get_args, get_origin
from uuid import UUID

from ..exceptions import Invalid
from ..validations import (
    Email, HttpUrl, Url, _decimal_digits_and_places, _ip_validate,
    email_item_validation, path_item_validation, types as _maat_types, url_item_validation,
)
from .classes import _NONE_TYPE, _UNION_ORIGINS, _FactorySentinel, _is_nested_class, _resolve_ref

_WATERSHED = 20_000_000_000
_I64_MIN, _I64_MAX = -9223372036854775808, 9223372036854775807
_I64_FMIN, _I64_FMAX_EXCL = -9223372036854775808.0, 9223372036854775808.0
_TRUE_STRS, _FALSE_STRS = {'true', '1', 'yes', 'on', 't', 'y'}, {'false', '0', 'no', 'off', 'f', 'n'}
_NON_SEQ_ITER = (str, bytes, bytearray, _cabc.Mapping)
_SEQ_ORIGINS, _MAP_ORIGINS = (list, set, frozenset, _cabc.Sequence), (dict, _cabc.Mapping)

_INT_FLOAT_RE, _NUM_STR_RE = re.compile(r'^[+-]?\d+\.0+\Z'), re.compile(r'^[+-]?\d+(?:\.\d+)?\Z')
_ISO_DATE_RE = re.compile(r'^(\d{4})-(\d{2})-(\d{2})\Z')
_ISO_TIME_RE = re.compile(r'^(\d{2}):(\d{2})(?::(\d{2})(?:\.(\d+))?)?(?:([Zz])|([+-])(\d{2}):?(\d{2}))?\Z')
_ISO_DT_RE = re.compile(r'^(\d{4})-(\d{2})-(\d{2})(?:[Tt_ ](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d+))?)?(?:([Zz])|([+-])(\d{2}):?(\d{2}))?)?\Z')
_ISO_TD_RE = re.compile(r'^([+-])?P(?:(\d+)Y)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?)?\Z')
_STR_TD_RE = re.compile(r'^([+-])?(?:(\d+) days?,? )?(\d{1,2}):(\d{2}):(\d{2})(?:\.(\d+))?\Z')
_UUID_HEX_RE = re.compile(r'^(?:[0-9a-fA-F]{32}|\{?[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\}?)\Z')
_COMPILE_RE = functools.lru_cache(maxsize=512)(re.compile)

_SCALAR_JSON_TYPES = {
    '__pyd_str__': {'type': 'string'}, '__pyd_bytes__': {'type': 'string', 'format': 'binary'},
    '__pyd_int__': {'type': 'integer'}, '__pyd_float__': {'type': 'number'}, '__pyd_bool__': {'type': 'boolean'},
    '__pyd_uuid__': {'type': 'string', 'format': 'uuid'}, '__pyd_datetime__': {'type': 'string', 'format': 'date-time'},
    '__pyd_date__': {'type': 'string', 'format': 'date'}, '__pyd_time__': {'type': 'string', 'format': 'time'},
    '__pyd_timedelta__': {'type': 'string', 'format': 'duration'}, '__pyd_decimal__': {'type': 'string'},
    '__pyd_email__': {'type': 'string', 'format': 'email'},
    '__pyd_http_url__': {'type': 'string', 'format': 'uri'}, '__pyd_any_url__': {'type': 'string', 'format': 'uri'},
    '__pyd_ipv4__': {'type': 'string', 'format': 'ipv4'}, '__pyd_ipv6__': {'type': 'string', 'format': 'ipv6'},
    '__pyd_path__': {'type': 'string', 'format': 'path'},
    '__pyd_none__': {'type': 'null'}, '__pyd_any__': {},
}
_CONTAINER_META = {
    'list': (list, 'list_type', 'list', 'List'), 'tuple': (tuple, 'tuple_type', 'tuple', 'Tuple'),
    'set': (set, 'set_type', 'set', 'Set'), 'frozenset': (frozenset, 'frozen_set_type', 'frozenset', 'FrozenSet'),
}
_DIRECT_TYPE_MAP = {
    str: '__pyd_str__', bytes: '__pyd_bytes__', int: '__pyd_int__', float: '__pyd_float__', bool: '__pyd_bool__',
    UUID: '__pyd_uuid__', datetime: '__pyd_datetime__', date: '__pyd_date__', time: '__pyd_time__',
    timedelta: '__pyd_timedelta__', decimal.Decimal: '__pyd_decimal__',
    Email: '__pyd_email__', HttpUrl: '__pyd_http_url__', Url: '__pyd_any_url__',
    IPv4Address: '__pyd_ipv4__', IPv6Address: '__pyd_ipv6__',
    Path: '__pyd_path__', PurePath: '__pyd_path__', PosixPath: '__pyd_path__',
    WindowsPath: '__pyd_path__', PurePosixPath: '__pyd_path__', PureWindowsPath: '__pyd_path__',
    _NONE_TYPE: '__pyd_none__', None: '__pyd_none__', Any: '__pyd_any__', object: '__pyd_any__',
}
_EXACT_MATCHERS = {
    '__pyd_int__': lambda v: isinstance(v, int) and not isinstance(v, bool), '__pyd_float__': lambda v: isinstance(v, float),
    '__pyd_bool__': lambda v: isinstance(v, bool), '__pyd_str__': lambda v: isinstance(v, str),
    '__pyd_bytes__': lambda v: isinstance(v, bytes), '__pyd_uuid__': lambda v: isinstance(v, UUID),
    '__pyd_datetime__': lambda v: isinstance(v, datetime), '__pyd_date__': lambda v: type(v) is date,
    '__pyd_time__': lambda v: isinstance(v, time), '__pyd_timedelta__': lambda v: isinstance(v, timedelta),
    '__pyd_decimal__': lambda v: isinstance(v, decimal.Decimal),
    '__pyd_ipv4__': lambda v: isinstance(v, IPv4Address), '__pyd_ipv6__': lambda v: isinstance(v, IPv6Address),
    '__pyd_path__': lambda v: isinstance(v, PurePath), '__pyd_none__': lambda v: v is None,
}
_ORIGIN_LABELS = {list: 'list', set: 'set', frozenset: 'frozenset', tuple: 'tuple', dict: 'dict', _cabc.Sequence: 'list', _cabc.Mapping: 'dict'}
_SCALAR_UNION_LABELS = {decimal.Decimal: 'decimal', UUID: 'uuid', _NONE_TYPE: 'none', None: 'none'}


class _PydFieldError(Invalid):
    def __init__(self, err_type, msg, input_val, ctx=None, sub_loc=()):
        super().__init__(msg)
        self.err_type, self.err_msg, self.input_val, self.ctx, self.sub_loc = err_type, msg, input_val, ctx, sub_loc

    def to_dict(self, base_loc):
        return {'type': self.err_type, 'loc': (*base_loc, *self.sub_loc), 'msg': self.err_msg, 'input': self.input_val, **({'ctx': dict(self.ctx)} if self.ctx is not None else {})}


class _PydMultiError(Invalid):
    def __init__(self, errors):
        super().__init__('multiple validation errors')
        self.errors = errors


def _err_to_list(exc, prefix):
    return [{**e, 'loc': (*prefix, *e['loc'])} for e in exc.errors] if isinstance(exc, _PydMultiError) else [exc.to_dict(prefix)]


def _decode_utf8(raw):
    if isinstance(raw, str):
        try:
            raw.encode('utf-8')
        except UnicodeEncodeError as exc:
            raise _PydFieldError('string_unicode', 'Input should be a valid string, unable to parse raw data as a unicode string', raw) from exc
        return raw
    return raw.decode('utf-8', 'replace')


def _match_literal_choice(val, choices, strict):
    if isinstance(val, decimal.Decimal) and val.is_nan():
        return False, None
    for c in choices:
        if type(val) is type(c) and val == c:
            return True, c
    if not strict and isinstance(val, (int, bool)):
        for c in choices:
            if type(c) is int and c == int(val):
                return True, c
    return False, None


def _check_literal_values(val, raw_val, choices, strict=False, err_type='literal_error'):
    _decode_utf8(val) if (isinstance(val, str) and not val.isascii() and any(type(c) is str for c in choices)) else None
    matched, out = _match_literal_choice(val, choices, strict)
    if matched:
        return out
    if err_type == 'literal_error' and isinstance(val, int) and not isinstance(val, bool) and not (_I64_MIN <= val <= _I64_MAX) and any(type(c) is int for c in choices):
        raise _PydFieldError('int_parsing_size', 'Input should be a valid integer, unable to parse a number outside 64-bit range', raw_val)
    parts = [repr(x) for x in choices]
    exp = parts[0] if len(parts) == 1 else (', '.join(parts[:-1]) + ' or ' + parts[-1])
    raise _PydFieldError(err_type, f'Input should be {exp}', raw_val, {'expected': exp})


def _check_multiple_of(num, raw_val, multiple_of):
    ok_m = ((num % multiple_of) == 0) if (isinstance(num, int) and isinstance(multiple_of, int)) else (not (d := (num if isinstance(num, decimal.Decimal) else decimal.Decimal(str(num)))).is_nan() and not d.is_infinite() and (d % decimal.Decimal(str(multiple_of))) == 0)
    if not ok_m:
        raise _PydFieldError('multiple_of', f'Input should be a multiple of {multiple_of}', raw_val, {'multiple_of': multiple_of})


def _check_num_bounds(num, raw_val, ge=None, gt=None, le=None, lt=None, multiple_of=None):
    if multiple_of is not None:
        _check_multiple_of(num, raw_val, multiple_of)
    if ge is not None and num < ge:
        raise _PydFieldError('greater_than_equal', f'Input should be greater than or equal to {ge}', raw_val, {'ge': ge})
    if gt is not None and num <= gt:
        raise _PydFieldError('greater_than', f'Input should be greater than {gt}', raw_val, {'gt': gt})
    if le is not None and num > le:
        raise _PydFieldError('less_than_equal', f'Input should be less than or equal to {le}', raw_val, {'le': le})
    if lt is not None and num >= lt:
        raise _PydFieldError('less_than', f'Input should be less than {lt}', raw_val, {'lt': lt})


def _coerce_str(val, strict, coerce_num):
    if not strict:
        if isinstance(val, (bytes, bytearray)):
            try:
                return bytes(val).decode('utf-8')
            except UnicodeDecodeError as exc:
                raise _PydFieldError('string_unicode', 'Input should be a valid string, unable to parse raw data as a unicode string', val) from exc
        if isinstance(val, enum.Enum):
            return str(val.value)
        if coerce_num and isinstance(val, (int, float)) and not isinstance(val, bool) and not (isinstance(val, float) and (math.isnan(val) or math.isinf(val))):
            return str(val)
    raise _PydFieldError('string_type', 'Input should be a valid string', val)


def _pyd_str(val, key, item):
    s = val if type(val) is str else (str(val) if isinstance(val, str) else _coerce_str(val, item.get('strict', False), item.get('coerce_numbers_to_str', False)))
    if len(item) == 2 and 'strict' in item:
        return s
    sw, mn, mx, rx = item.get('strip_ws', False), item.get('min_length'), item.get('max_length'), item.get('regex')
    if sw or mn is not None or mx is not None or rx is not None:
        _decode_utf8(s) if not s.isascii() else None
        s = s.strip() if sw else s
        if mn is not None and len(s) < mn:
            raise _PydFieldError('string_too_short', f'String should have at least {mn} characters', val, {'min_length': mn})
        if mx is not None and len(s) > mx:
            raise _PydFieldError('string_too_long', f'String should have at most {mx} characters', val, {'max_length': mx})
        if rx is not None and not _COMPILE_RE(rx).search(s):
            raise _PydFieldError('string_pattern_mismatch', f"String should match pattern '{rx}'", val, {'pattern': rx})
    ch = item.get('choices')
    return _check_literal_values(s, val, tuple(ch), strict=True) if ch is not None else s


def _pyd_bytes(val, key, item):
    strict, from_json = item.get('strict', False), item.get('from_json', False)
    min_length, max_length = item.get('min_length'), item.get('max_length')
    if isinstance(val, bytes) or (not strict and isinstance(val, bytearray)):
        b = val if type(val) is bytes else bytes(val)
    elif ((not strict) or from_json) and isinstance(val, str):
        try:
            b = val.encode('utf-8')
        except UnicodeEncodeError as exc:
            raise _PydFieldError('string_unicode', 'Input should be a valid string, unable to encode unicode surrogate', val) from exc
    else:
        raise _PydFieldError('bytes_type', 'Input should be a valid bytes', val)
    if min_length is not None and len(b) < min_length:
        raise _PydFieldError('bytes_too_short', f'Data should have at least {min_length} bytes', val, {'min_length': min_length})
    if max_length is not None and len(b) > max_length:
        raise _PydFieldError('bytes_too_long', f'Data should have at most {max_length} bytes', val, {'max_length': max_length})
    return b


def _parse_int_str(val):
    _decode_utf8(val) if isinstance(val, str) else None
    try:
        return int(val)
    except ValueError:
        s = (val if isinstance(val, str) else val.decode('utf-8', 'ignore')).strip()
        if _INT_FLOAT_RE.match(s):
            return int(s.split('.', 1)[0])
        raise _PydFieldError('int_parsing', 'Input should be a valid integer, unable to parse string as an integer', val) from None


def _num_to_int_lax(val):
    if isinstance(val, decimal.Decimal):
        if val.is_nan() or val.is_infinite():
            raise _PydFieldError('finite_number', 'Input should be a finite number', val)
        if val != int(val):
            raise _PydFieldError('int_from_float', 'Input should be a valid integer, got a number with a fractional part', val)
        return int(val)
    if math.isnan(val) or math.isinf(val):
        raise _PydFieldError('finite_number', 'Input should be a finite number', val)
    if val >= _I64_FMAX_EXCL or val < _I64_FMIN:
        raise _PydFieldError('int_parsing_size', 'Input should be a valid integer, unable to parse a number outside 64-bit range', val)
    if not val.is_integer():
        raise _PydFieldError('int_from_float', 'Input should be a valid integer, got a number with a fractional part', val)
    return int(val)


def _coerce_int(val, strict):
    if isinstance(val, int) and not isinstance(val, bool):
        return int(val)
    if not strict:
        if isinstance(val, bool):
            return int(val)
        if isinstance(val, (float, decimal.Decimal)):
            return _num_to_int_lax(val)
        if isinstance(val, (str, bytes)):
            return _parse_int_str(val)
    raise _PydFieldError('int_type', 'Input should be a valid integer', val)


def _pyd_int(val, key, item):
    num = val if type(val) is int else _coerce_int(val, item.get('strict', False))
    if len(item) == 2 and 'strict' in item:
        return num
    mn, mx, gt, lt, mo = item.get('min_amount'), item.get('max_amount'), item.get('gt'), item.get('lt'), item.get('multiple_of')
    if not (mn is None and mx is None and gt is None and lt is None and mo is None):
        _check_num_bounds(num, val, mn, gt, mx, lt, mo)
    ch = item.get('choices')
    return _check_literal_values(num, val, tuple(ch), strict=True) if ch is not None else num


def _coerce_float(val, strict, from_json):
    if isinstance(val, int) and not isinstance(val, bool):
        try:
            return float(val)
        except OverflowError as exc:
            if from_json:
                return float('inf') if val > 0 else float('-inf')
            raise _PydFieldError('float_type', 'Input should be a valid number', val) from exc
    if isinstance(val, decimal.Decimal) or (not strict and isinstance(val, bool)):
        return float(val)
    if not strict and isinstance(val, (str, bytes)):
        _decode_utf8(val) if isinstance(val, str) else None
        try:
            return float(val)
        except ValueError as exc:
            raise _PydFieldError('float_parsing', 'Input should be a valid number, unable to parse string as a number', val) from exc
    raise _PydFieldError('float_type', 'Input should be a valid number', val)


def _pyd_float(val, key, item):
    num = val if type(val) is float else (float(val) if isinstance(val, float) else _coerce_float(val, item.get('strict', False), item.get('from_json', False)))
    if len(item) == 2 and 'strict' in item:
        return num
    if not item.get('allow_inf_nan', True) and (math.isnan(num) or math.isinf(num)):
        raise _PydFieldError('finite_number', 'Input should be a finite number', val)
    mn, mx, gt, lt, mo = item.get('min_amount'), item.get('max_amount'), item.get('gt'), item.get('lt'), item.get('multiple_of')
    if not (mn is None and mx is None and gt is None and lt is None and mo is None):
        _check_num_bounds(num, val, mn, gt, mx, lt, mo)
    return num


def _num_to_i64_bool(val):
    if isinstance(val, int):
        return val if (_I64_MIN <= val <= _I64_MAX) else None
    if isinstance(val, float):
        return None if (math.isnan(val) or math.isinf(val) or not val.is_integer() or val >= _I64_FMAX_EXCL or val < _I64_FMIN) else int(val)
    return int(val) if (not val.is_nan() and not val.is_infinite() and val == int(val) and _I64_MIN <= int(val) <= _I64_MAX) else None


def _pyd_bool(val, key, item):
    if isinstance(val, bool):
        return val
    strict = item.get('strict', False)
    if not strict and isinstance(val, (int, float, decimal.Decimal)):
        ival = _num_to_i64_bool(val)
        if ival is None:
            raise _PydFieldError('bool_type', 'Input should be a valid boolean', val)
        if ival in (0, 1):
            return bool(ival)
        raise _PydFieldError('bool_parsing', 'Input should be a valid boolean, unable to interpret input', val)
    if not strict and isinstance(val, (str, bytes)):
        s = _decode_utf8(val).lower()
        if s in _TRUE_STRS or s in _FALSE_STRS:
            return s in _TRUE_STRS
        raise _PydFieldError('bool_parsing', 'Input should be a valid boolean, unable to interpret input', val)
    raise _PydFieldError('bool_type', 'Input should be a valid boolean', val)


def _parse_tz(z_flag, sign, hh_s, mm_s):
    if z_flag or not sign:
        return timezone.utc if z_flag else None
    hh, mm = int(hh_s or '0'), int(mm_s or '0')
    if hh > 23 or mm > 59:
        raise ValueError('timezone offset out of range')
    return timezone(timedelta(minutes=(1 if sign == '+' else -1) * (hh * 60 + mm)))


def _parse_iso_dt(s):
    m = _ISO_DT_RE.match(s)
    if not m:
        return None
    yy, mo, dd, hh, mm, ss_s, frac, z_f, sign, tzh, tzm = m.groups()
    return datetime(int(yy), int(mo), int(dd)) if hh is None else datetime(int(yy), int(mo), int(dd), int(hh), int(mm), int(ss_s or '0'), int(frac[:6].ljust(6, '0')) if frac else 0, tzinfo=_parse_tz(z_f, sign, tzh, tzm))


def _num_to_f64(num, tp_err, parse_err, label, raw_val):
    try:
        fnum = float(num)
    except OverflowError as exc:
        raise _PydFieldError(tp_err, f'Input should be a valid {label}', raw_val) from exc
    if math.isnan(fnum) or math.isinf(fnum):
        raise _PydFieldError(parse_err, f'Input should be a valid {label}', raw_val)
    return fnum


def _epoch_to_dt(num, tp_err, parse_err, label, raw_val):
    fnum = _num_to_f64(num, tp_err, parse_err, label, raw_val)
    try:
        return datetime.fromtimestamp((fnum / 1000.0) if abs(fnum) > _WATERSHED else fnum, tz=timezone.utc)
    except (OverflowError, OSError, ValueError) as exc:
        raise _PydFieldError(parse_err, f'Input should be a valid {label}, {exc}', raw_val) from exc


def _midnight_date(dt_val, raw_val):
    if dt_val.hour == 0 and dt_val.minute == 0 and dt_val.second == 0 and dt_val.microsecond == 0:
        return dt_val.date()
    raise _PydFieldError('date_from_datetime_inexact', 'Datetimes provided to dates should have zero time - e.g. be exact dates', raw_val)


def _pyd_datetime(val, key, item):
    if isinstance(val, datetime):
        return val
    strict, from_json = item.get('strict', False), item.get('from_json', False)
    if not strict and type(val) is date:
        return datetime(val.year, val.month, val.day)
    if not strict and isinstance(val, (int, float, decimal.Decimal)) and not isinstance(val, bool):
        return _epoch_to_dt(val, 'datetime_type', 'datetime_parsing', 'datetime', val)
    if (from_json and isinstance(val, str)) if strict else isinstance(val, (str, bytes)):
        s = _decode_utf8(val)
        try:
            parsed = _parse_iso_dt(s)
        except ValueError as exc:
            raise _PydFieldError('datetime_from_date_parsing', f'Input should be a valid datetime or date, {exc}', val, {'error': str(exc)}) from exc
        if parsed is not None:
            return parsed
        if not strict and _NUM_STR_RE.match(s):
            return _epoch_to_dt(float(s) if '.' in s else int(s), 'datetime_type', 'datetime_parsing', 'datetime', val)
        raise _PydFieldError('datetime_from_date_parsing', 'Input should be a valid datetime or date', val)
    raise _PydFieldError('datetime_type', 'Input should be a valid datetime', val)


def _parse_date_str(s, strict, val):
    m = _ISO_DATE_RE.match(s)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError as exc:
            raise _PydFieldError('date_from_datetime_parsing', f'Input should be a valid date or datetime, {exc}', val, {'error': str(exc)}) from exc
    if not strict:
        dt_val = _parse_iso_dt(s)
        if dt_val is not None:
            return _midnight_date(dt_val, val)
        if _NUM_STR_RE.match(s):
            return _midnight_date(_epoch_to_dt(float(s) if '.' in s else int(s), 'date_type', 'date_from_datetime_parsing', 'date', val), val)
    raise _PydFieldError('date_from_datetime_parsing', 'Input should be a valid date or datetime', val)


def _pyd_date(val, key, item):
    if type(val) is date:
        return val
    strict, from_json = item.get('strict', False), item.get('from_json', False)
    if not strict and isinstance(val, datetime):
        return _midnight_date(val, val)
    if not strict and isinstance(val, (int, float, decimal.Decimal)) and not isinstance(val, bool):
        return _midnight_date(_epoch_to_dt(val, 'date_type', 'date_from_datetime_parsing', 'date', val), val)
    if (from_json and isinstance(val, str)) if strict else isinstance(val, (str, bytes)):
        return _parse_date_str(_decode_utf8(val), strict, val)
    raise _PydFieldError('date_type', 'Input should be a valid date', val)


def _pyd_time(val, key, item):
    if isinstance(val, time):
        return val
    strict, from_json = item.get('strict', False), item.get('from_json', False)
    if not strict and isinstance(val, (int, float, decimal.Decimal)) and not isinstance(val, bool):
        fval = _num_to_f64(val, 'time_type', 'time_parsing', 'time', val)
        if fval < 0 or fval >= 86400:
            raise _PydFieldError('time_parsing', 'Input should be in a valid time range', val)
        hh, rem = divmod(int(round(fval * 1_000_000)), 3_600_000_000)
        mm, rem = divmod(rem, 60_000_000)
        return time(hh, mm, *(divmod(rem, 1_000_000)), tzinfo=timezone.utc)
    if (from_json and isinstance(val, str)) if strict else isinstance(val, (str, bytes)):
        m = _ISO_TIME_RE.match(_decode_utf8(val))
        if m:
            hh, mm, ss_s, frac, z_f, sign, tzh, tzm = m.groups()
            try:
                return time(int(hh), int(mm), int(ss_s or '0'), int(frac[:6].ljust(6, '0')) if frac else 0, tzinfo=_parse_tz(z_f, sign, tzh, tzm))
            except ValueError as exc:
                raise _PydFieldError('time_parsing', f'Input should be a valid time, {exc}', val, {'error': str(exc)}) from exc
        raise _PydFieldError('time_parsing', 'Input should be a valid time', val)
    raise _PydFieldError('time_type', 'Input should be a valid time', val)


def _make_td(secs, val):
    try:
        return timedelta(seconds=secs)
    except OverflowError as exc:
        raise _PydFieldError('time_delta_parsing', f'Input should be a valid timedelta, {exc}', val) from exc


def _parse_td_str(s, val):
    m = _ISO_TD_RE.match(s)
    if m and any(m.groups()[1:]):
        sign, yrs, days, hrs, mins, secs = m.groups()
        return _make_td((-1 if sign == '-' else 1) * ((int(yrs or 0) * 365 + int(days or 0)) * 86400 + int(hrs or 0) * 3600 + int(mins or 0) * 60 + float(secs or 0)), val)
    sm = _STR_TD_RE.match(s)
    if sm and int(sm.group(4)) < 60 and int(sm.group(5)) < 60:
        sign, days, hrs, mins, secs, frac = sm.groups()
        us = int(frac[:6].ljust(6, '0')) if frac else 0
        return _make_td((-1 if sign == '-' else 1) * (int(days or 0) * 86400 + int(hrs) * 3600 + int(mins) * 60 + int(secs) + us / 1_000_000.0), val)
    raise _PydFieldError('time_delta_parsing', 'Input should be a valid timedelta', val)


def _pyd_timedelta(val, key, item):
    if isinstance(val, timedelta):
        return val
    strict, from_json = item.get('strict', False), item.get('from_json', False)
    if not strict and isinstance(val, (int, float, decimal.Decimal)):
        return _make_td(_num_to_f64(val, 'time_delta_type', 'time_delta_parsing', 'time_delta', val), val)
    if (from_json and isinstance(val, str)) if strict else isinstance(val, (str, bytes)):
        return _parse_td_str(_decode_utf8(val), val)
    raise _PydFieldError('time_delta_type', 'Input should be a valid timedelta', val)


def _pyd_uuid(val, key, item):
    if isinstance(val, UUID):
        return val
    strict, from_json = item.get('strict', False), item.get('from_json', False)
    if strict and not from_json:
        raise _PydFieldError('is_instance_of', 'Input should be an instance of UUID', val, {'class': 'UUID'})
    if not strict and isinstance(val, bytes) and len(val) == 16:
        return UUID(bytes=val)
    if (from_json and isinstance(val, str)) if strict else isinstance(val, (str, bytes)):
        s = _decode_utf8(val)
        if _UUID_HEX_RE.match(s):
            return UUID(s)
        raise _PydFieldError('uuid_parsing', 'Input should be a valid UUID', val)
    raise _PydFieldError('uuid_type', 'UUID input should be a string, bytes or UUID object', val)


def _parse_dec_str(val):
    try:
        d = decimal.Decimal(val.strip())
    except decimal.InvalidOperation as exc:
        raise _PydFieldError('decimal_parsing', 'Input should be a valid decimal', val) from exc
    if d.is_nan() or d.is_infinite():
        raise _PydFieldError('finite_number', 'Input should be a finite number', val)
    return d


def _coerce_decimal(val, strict, from_json):
    if isinstance(val, decimal.Decimal):
        if val.is_nan() or val.is_infinite():
            raise _PydFieldError('finite_number', 'Input should be a finite number', val)
        return val
    if strict and not from_json:
        raise _PydFieldError('is_instance_of', 'Input should be an instance of Decimal', val, {'class': 'Decimal'})
    if isinstance(val, int) and not isinstance(val, bool):
        return decimal.Decimal(val)
    if isinstance(val, float):
        if math.isnan(val) or math.isinf(val):
            raise _PydFieldError('finite_number', 'Input should be a finite number', val)
        return decimal.Decimal(str(val))
    if isinstance(val, str):
        return _parse_dec_str(val)
    raise _PydFieldError('decimal_type', 'Input should be a valid decimal', val)


def _pyd_decimal(val, key, item):
    num = _coerce_decimal(val, item.get('strict', False), item.get('from_json', False))
    _check_num_bounds(num, val, item.get('min_amount'), item.get('gt'), item.get('max_amount'), item.get('lt'), item.get('multiple_of'))
    md, dp = item.get('max_digits'), item.get('decimal_places')
    if md is not None or dp is not None:
        int_digits, places = _decimal_digits_and_places(num)
        if dp is not None and places > dp:
            raise _PydFieldError('decimal_max_places', f'Decimal input should have no more than {dp} decimal places', val, {'decimal_places': dp})
        if md is not None and (int_digits + places) > md:
            raise _PydFieldError('decimal_max_digits', f'Decimal input should have no more than {md} digits in total', val, {'max_digits': md})
    return num


def _pyd_none(val, key, item):
    if val is None:
        return None
    raise _PydFieldError('none_required', 'Input should be None', val)


def _try_int_enum_str(enum_cls, val):
    if issubclass(enum_cls, int) and isinstance(val, (str, bytes)):
        try:
            return enum_cls(_parse_int_str(val))
        except (_PydFieldError, ValueError):
            return None
    return None


def _pyd_enum(val, key, item):
    enum_cls, strict, from_json = item['enum_cls'], item.get('strict', False), item.get('from_json', False)
    if isinstance(val, enum_cls):
        return val
    if strict and not from_json:
        raise _PydFieldError('is_instance_of', f'Input should be an instance of {enum_cls.__name__}', val, {'class': enum_cls.__name__})
    _decode_utf8(val) if (isinstance(val, str) and not val.isascii() and any(isinstance(m.value, str) for m in enum_cls)) else None
    if issubclass(enum_cls, int) and isinstance(val, int) and not (_I64_MIN <= val <= _I64_MAX):
        raise _PydFieldError('int_parsing_size', 'Input should be a valid integer, unable to parse a number outside 64-bit range', val)
    try:
        return enum_cls(val)
    except ValueError:
        coerced = None if strict else _try_int_enum_str(enum_cls, val)
        if coerced is not None:
            return coerced
    parts = [repr(m.value) for m in enum_cls]
    exp = parts[0] if len(parts) == 1 else (', '.join(parts[:-1]) + ' or ' + parts[-1])
    raise _PydFieldError('enum', f'Input should be {exp}', val, {'expected': exp})


def _eval_item_spec(val, spec, strict_override=None, from_json=False, context=None):
    if val is None and spec.get('nullable'):
        return None
    if 'sub_pa' in spec:
        return spec['sub_pa']._validate_raw_for_container(val, strict=strict_override, from_json=from_json, context=context)
    if strict_override is None and not from_json and '_fast_eval' in spec:
        return spec['_fast_eval'](val)
    tp = spec['type']
    fn = _PYD_VALIDATORS[tp] if tp in _PYD_VALIDATORS else _maat_types[tp]
    eff_spec = {**spec, 'strict': (spec.get('strict', False) if strict_override is None else strict_override), 'strict_override': strict_override, 'from_json': from_json} if (strict_override is not None or from_json) else spec
    return fn(val, None, eff_spec)


def _try_union_pass(val, branches, strict_override, from_json):
    errs = []
    for b_spec in branches:
        try:
            return True, _eval_item_spec(val, b_spec, strict_override=strict_override, from_json=from_json), errs
        except (_PydFieldError, _PydMultiError) as exc:
            errs.extend(_err_to_list(exc, (b_spec.get('union_label', b_spec['type']),)))
    return False, None, errs


def _pyd_union(val, key, item):
    strict, from_json, branches = item.get('strict', False), item.get('from_json', False), item.get('branches', ())
    for b_spec in branches:
        is_ex = isinstance(val, b_spec['sub_pa'].cls) if 'sub_pa' in b_spec else bool((m := _EXACT_MATCHERS.get(b_spec['type'])) and m(val))
        if is_ex:
            try:
                return _eval_item_spec(val, b_spec, strict_override=True, from_json=from_json)
            except (_PydFieldError, _PydMultiError):
                pass
    ok, res, errs = _try_union_pass(val, branches, True, from_json)
    if ok:
        return res
    if not strict:
        ok, res, errs = _try_union_pass(val, branches, None, from_json)
        if ok:
            return res
    raise _PydMultiError(errs)


def _check_seq_and_bounds(val, exact_tp, err_tp, label, strict, from_json):
    if not strict:
        ok = type(val) is list or (isinstance(val, _cabc.Iterable) and not isinstance(val, _NON_SEQ_ITER))
    else:
        ok = isinstance(val, list) if from_json else isinstance(val, exact_tp)
    if not ok:
        raise _PydFieldError(err_tp, f'Input should be a valid {label}', val)


def _check_len_bounds(n, val, label, min_amt, max_amt):
    if min_amt is not None and n < min_amt:
        raise _PydFieldError('too_short', f'{label} should have at least {min_amt} items after validation, not {n}', val, {'field_type': label, 'min_length': min_amt, 'actual_length': n})
    if max_amt is not None and n > max_amt:
        raise _PydFieldError('too_long', f'{label} should have at most {max_amt} items after validation, not {n}', val, {'field_type': label, 'max_length': max_amt, 'actual_length': n})


def _pyd_pos_tuple(val, key, item):
    strict, from_json = item.get('strict', False), item.get('from_json', False)
    strict_override, pos_specs = item.get('strict_override'), item.get('pos_specs', ())
    _check_seq_and_bounds(val, tuple, 'tuple_type', 'tuple', strict, from_json)
    seq, exp_n = list(val), len(pos_specs)
    _check_len_bounds(len(seq), val, 'Tuple', None, exp_n)
    out, errs = [], []
    for idx, (elem, espec) in enumerate(zip(seq, pos_specs)):
        try:
            out.append(_eval_item_spec(elem, espec, strict_override=strict_override, from_json=from_json))
        except (_PydFieldError, _PydMultiError) as exc:
            errs.extend(_err_to_list(exc, (idx,)))
    errs.extend({'type': 'missing', 'loc': (idx,), 'msg': 'Field required', 'input': val} for idx in range(len(seq), exp_n))
    if errs:
        raise _PydMultiError(errs)
    return tuple(out)


def _pyd_model_sub(val, sub_pa):
    res = sub_pa._validate_raw_for_container(val)
    return val if (type(val) is not dict and type(val) is not (sc := sub_pa._cls_ref()) and isinstance(val, sc)) else res


def _pyd_model_box(val, key, item):
    sub_pa = item['sub_pa']
    return sub_pa._fast_fn(sub_pa, val) if (sub_pa._fast_no_allow and type(val) is dict) else _pyd_model_sub(val, sub_pa)


def _pyd_list_box(val, key, item):
    strict, from_json, strict_override = item.get('strict', False), item.get('from_json', False), item.get('strict_override')
    container_kind, min_amount, max_amount, item_spec = item.get('container_kind', 'list'), item.get('min_amount'), item.get('max_amount'), item.get('item_spec')
    exact_tp, err_tp, label, field_label = _CONTAINER_META[container_kind]
    _check_seq_and_bounds(val, exact_tp, err_tp, label, strict, from_json)
    is_set, plain = container_kind in ('set', 'frozenset'), (item_spec is not None and strict_override is None and not from_json)
    errs, acc = [], (set() if is_set else [])
    add_fn, item_fast = (acc.add if is_set else acc.append), (item_spec.get('_fast_eval') if plain else None)
    sub_pa = item_spec.get('sub_pa') if (plain and item_fast is None and not item_spec.get('nullable')) else None
    fast_fn = sub_pa._fast_fn if (sub_pa is not None and sub_pa._fast_no_allow) else None
    for idx, elem in enumerate(val):
        try:
            item_out = elem if item_spec is None else (item_fast(elem) if item_fast is not None else (fast_fn(sub_pa, elem) if (fast_fn is not None and type(elem) is dict) else (_pyd_model_sub(elem, sub_pa) if sub_pa is not None else _eval_item_spec(elem, item_spec, strict_override=strict_override, from_json=from_json))))
        except (_PydFieldError, _PydMultiError) as exc:
            errs.extend(_err_to_list(exc, (idx,)))
            continue
        try:
            add_fn(item_out)
        except TypeError:
            errs.append({'type': 'set_item_not_hashable', 'loc': (idx,), 'msg': 'Input should be a valid set, item is not hashable', 'input': elem})
    if errs:
        raise _PydMultiError(errs)
    out_seq = frozenset(acc) if container_kind == 'frozenset' else (tuple(acc) if container_kind == 'tuple' else acc)
    _check_len_bounds(len(out_seq), val, field_label, min_amount, max_amount)
    return out_seq


def _validate_dict_pair(k, v, key_spec, val_spec, k_fast, v_fast, key_strict, strict_override, from_json, out, errs):
    ck, ok_k = k, True
    if key_spec is not None:
        try:
            ck = k_fast(k) if k_fast is not None else _eval_item_spec(k, key_spec, strict_override=key_strict, from_json=from_json)
        except (_PydFieldError, _PydMultiError) as exc:
            errs.extend(_err_to_list(exc, (k, '[key]')))
            ok_k = False
    if val_spec is not None:
        try:
            cv = v_fast(v) if v_fast is not None else _eval_item_spec(v, val_spec, strict_override=strict_override, from_json=from_json)
            if ok_k:
                out[ck] = cv
        except (_PydFieldError, _PydMultiError) as exc:
            errs.extend(_err_to_list(exc, (k,)))
    elif ok_k:
        out[ck] = v


def _pyd_dict_box(val, key, item):
    strict, from_json, strict_override = item.get('strict', False), item.get('from_json', False), item.get('strict_override')
    min_amount, max_amount, key_spec, val_spec = item.get('min_amount'), item.get('max_amount'), item.get('key_spec'), item.get('val_spec')
    if not (isinstance(val, dict) if strict else isinstance(val, _cabc.Mapping)):
        raise _PydFieldError('dict_type', 'Input should be a valid dictionary', val)
    _check_len_bounds(len(val), val, 'Dict', min_amount, max_amount)
    if key_spec is None and val_spec is None:
        return dict(val)
    k_fast = key_spec.get('_fast_eval') if (key_spec is not None and strict_override is None and not from_json) else None
    v_fast = val_spec.get('_fast_eval') if (val_spec is not None and strict_override is None and not from_json) else None
    out, errs = {}, []
    for k, v in val.items():
        _validate_dict_pair(k, v, key_spec, val_spec, k_fast, v_fast, False if from_json else strict_override, strict_override, from_json, out, errs)
    if errs:
        raise _PydMultiError(errs)
    return out


def _pyd_literal(val, key, item):
    return _check_literal_values(val, val, item.get('choices', ()), strict=item.get('strict', False))


def _pyd_any(val, key, item):
    return val


_EMAIL_CAST_SPEC = {'type': 'email', 'cast': True}
_HTTP_URL_CAST_SPEC = {'type': 'url', 'schemes': ('http', 'https'), 'cast': True}
_ANY_URL_CAST_SPEC = {'type': 'url', 'schemes': '*', 'cast': True}
_PATH_CAST_SPEC = {'type': 'path', 'cast': True}


def _pyd_email(val, key, item):
    s = _pyd_str(val, key, item)
    try:
        return email_item_validation(s, key, _EMAIL_CAST_SPEC)
    except Invalid as exc:
        raise _PydFieldError('value_error', 'value is not a valid email address', val) from exc


def _pyd_url(val, key, item, url_spec):
    s = _pyd_str(val, key, item)
    try:
        return url_item_validation(s, key, url_spec)
    except Invalid as exc:
        raise _PydFieldError('url_parsing', 'Input should be a valid URL', val) from exc


def _pyd_http_url(val, key, item):
    return _pyd_url(val, key, item, _HTTP_URL_CAST_SPEC)


def _pyd_any_url(val, key, item):
    return _pyd_url(val, key, item, _ANY_URL_CAST_SPEC)


def _pyd_ip(val, key, item, ver, target_cls, code):
    if isinstance(val, target_cls):
        return val
    if (item.get('strict', False) and not item.get('from_json', False)) or not isinstance(val, (str, IPv4Address, IPv6Address)):
        raise _PydFieldError(code, f'Input is not a valid IPv{ver} address', val)
    try:
        return _ip_validate(val, key, ver, True)
    except Invalid as exc:
        raise _PydFieldError(code, f'Input is not a valid IPv{ver} address', val) from exc


def _pyd_ipv4(val, key, item):
    return _pyd_ip(val, key, item, 4, IPv4Address, 'ip_v4_address')


def _pyd_ipv6(val, key, item):
    return _pyd_ip(val, key, item, 6, IPv6Address, 'ip_v6_address')


def _pyd_path(val, key, item):
    if isinstance(val, PurePath):
        return val
    if (item.get('strict', False) and not item.get('from_json', False)) or not isinstance(val, str):
        raise _PydFieldError('path_type', 'Input is not a valid path', val)
    try:
        return path_item_validation(val, key, _PATH_CAST_SPEC)
    except Invalid as exc:
        raise _PydFieldError('path_type', 'Input is not a valid path', val) from exc


_PYD_VALIDATORS = {
    '__pyd_str__': _pyd_str, '__pyd_bytes__': _pyd_bytes, '__pyd_int__': _pyd_int, '__pyd_float__': _pyd_float,
    '__pyd_bool__': _pyd_bool, '__pyd_uuid__': _pyd_uuid, '__pyd_datetime__': _pyd_datetime, '__pyd_date__': _pyd_date,
    '__pyd_time__': _pyd_time, '__pyd_timedelta__': _pyd_timedelta, '__pyd_decimal__': _pyd_decimal,
    '__pyd_email__': _pyd_email, '__pyd_http_url__': _pyd_http_url, '__pyd_any_url__': _pyd_any_url,
    '__pyd_ipv4__': _pyd_ipv4, '__pyd_ipv6__': _pyd_ipv6, '__pyd_path__': _pyd_path,
    '__pyd_none__': _pyd_none, '__pyd_literal__': _pyd_literal,
    '__pyd_enum__': _pyd_enum, '__pyd_any__': _pyd_any,
    '__pyd_model__': _pyd_model_box,
    '__pyd_union__': _pyd_union, '__pyd_pos_tuple__': _pyd_pos_tuple, '__pyd_list__': _pyd_list_box, '__pyd_dict__': _pyd_dict_box,
}
for _pfn in _PYD_VALIDATORS.values():
    setattr(_pfn, 'takes_item', True)


def _type_branch_label(tp):
    if tp in _SCALAR_UNION_LABELS:
        return _SCALAR_UNION_LABELS[tp]
    origin = get_origin(tp)
    if origin is Literal:
        return f"literal[{','.join(repr(a) for a in get_args(tp))}]"
    if origin in _ORIGIN_LABELS:
        args = get_args(tp)
        inner = (', ' if origin is tuple else ',').join('...' if a is Ellipsis else _type_branch_label(a) for a in args)
        return f'{_ORIGIN_LABELS[origin]}[{inner}]' if args else _ORIGIN_LABELS[origin]
    if tp in _ORIGIN_LABELS:
        return _ORIGIN_LABELS[tp]
    if isinstance(tp, type) and issubclass(tp, enum.Enum):
        return f"{'int-enum' if issubclass(tp, int) else 'enum'}[{tp.__name__}]"
    return getattr(tp, '__name__', str(tp))


def _resolve_pyd_ref(tp, mod_name, frames_box, extra_ns=None):
    return extra_ns[tp] if (isinstance(tp, str) and extra_ns and tp in extra_ns) else _resolve_ref(tp, mod_name, frames_box)


def _unwrap_pyd_annotated(tp, mod_name, frames_box, extra_ns=None):
    tp, c_metas, p_metas = _resolve_pyd_ref(tp, mod_name, frames_box, extra_ns), [], []
    while getattr(tp, '__metadata__', None) is not None and getattr(tp, '__origin__', None) is not None:
        for meta in tp.__metadata__:
            if isinstance(meta, dict):
                c_metas.append(dict(meta))
            elif isinstance(meta, dataclasses.Field) and meta.metadata:
                c_metas.extend([dict(meta.metadata['pyd_constraints'])] if meta.metadata.get('pyd_constraints') else [])
                p_metas.extend([dict(meta.metadata['pydantic'])] if meta.metadata.get('pydantic') else [])
        args = get_args(tp)
        tp = _resolve_pyd_ref(args[0] if args else tp.__origin__, mod_name, frames_box, extra_ns)
    return tp, c_metas, p_metas


def _build_fast_str(s):
    return (lambda v, _s=s: v if type(v) is str else _pyd_str(v, None, _s)) if (len(s) == 2 and 'strict' in s) else (lambda v, _s=s: _pyd_str(v, None, _s))


def _build_fast_int(s):
    return (lambda v, _s=s: v if type(v) is int else _pyd_int(v, None, _s)) if (len(s) == 2 and 'strict' in s) else (lambda v, _s=s: _pyd_int(v, None, _s))


def _build_fast_float(s):
    return (lambda v, _s=s: v if type(v) is float else _pyd_float(v, None, _s)) if (len(s) == 2 and 'strict' in s) else (lambda v, _s=s: _pyd_float(v, None, _s))


_FAST_EVAL_BUILDERS = {
    '__pyd_str__': _build_fast_str,
    '__pyd_int__': _build_fast_int,
    '__pyd_float__': _build_fast_float,
    '__pyd_bool__': lambda s: (lambda v, _s=s: v if type(v) is bool else _pyd_bool(v, None, _s)),
    '__pyd_datetime__': lambda s: (lambda v, _s=s: v if type(v) is datetime else _pyd_datetime(v, None, _s)),
    '__pyd_date__': lambda s: (lambda v, _s=s: v if type(v) is date else _pyd_date(v, None, _s)),
    '__pyd_time__': lambda s: (lambda v, _s=s: v if type(v) is time else _pyd_time(v, None, _s)),
    '__pyd_timedelta__': lambda s: (lambda v, _s=s: v if type(v) is timedelta else _pyd_timedelta(v, None, _s)),
    '__pyd_uuid__': lambda s: (lambda v, _s=s: v if type(v) is UUID else _pyd_uuid(v, None, _s)),
    '__pyd_email__': lambda s: (lambda v, _s=s: _pyd_email(v, None, _s)),
    '__pyd_http_url__': lambda s: (lambda v, _s=s: _pyd_http_url(v, None, _s)),
    '__pyd_any_url__': lambda s: (lambda v, _s=s: _pyd_any_url(v, None, _s)),
    '__pyd_ipv4__': lambda s: (lambda v, _s=s: v if type(v) is IPv4Address else _pyd_ipv4(v, None, _s)),
    '__pyd_ipv6__': lambda s: (lambda v, _s=s: v if type(v) is IPv6Address else _pyd_ipv6(v, None, _s)),
    '__pyd_path__': lambda s: (lambda v, _s=s: v if isinstance(v, PurePath) else _pyd_path(v, None, _s)),
    '__pyd_list__': lambda s: (lambda v, _s=s: _pyd_list_box(v, None, _s)),
    '__pyd_dict__': lambda s: (lambda v, _s=s: _pyd_dict_box(v, None, _s)),
}


def _make_fast_eval(spec):
    if 'sub_pa' not in spec and 'pre_transform' not in spec and 'transform' not in spec:
        builder = _FAST_EVAL_BUILDERS.get(spec.get('type'))
        if builder is not None:
            fn = builder(spec)
            return (lambda v, _f=fn: None if v is None else _f(v)) if spec.get('nullable') else fn
    return None


def _attach_sub_fast_eval(spec):
    fe = _make_fast_eval(spec)
    if fe is not None:
        spec['_fast_eval'] = fe
    return spec


def _apply_constraint_meta(spec, meta):
    tp = spec.get('type')
    for k, v in meta.items():
        if k in ('min_length', 'max_length') and tp in ('__pyd_list__', '__pyd_dict__'):
            spec['min_amount' if k == 'min_length' else 'max_amount'] = v
        else:
            spec[{'pattern': 'regex', 'ge': 'min_amount', 'le': 'max_amount'}.get(k, k)] = v


def _compile_pyd_type(tp, mod_name, frames_box, cfg, adapter_factory, extra_ns=None):
    tp, c_metas, p_metas = _unwrap_pyd_annotated(tp, mod_name, frames_box, extra_ns)
    spec, sub_pa = _compile_pyd_core(tp, mod_name, frames_box, cfg, adapter_factory, extra_ns)
    for meta in c_metas:
        _apply_constraint_meta(spec, meta)
    return spec, sub_pa, {k: v for pm in p_metas for k, v in pm.items()}


def _compile_sub_item(arg, mod_name, frames_box, cfg, adapter_factory, extra_ns):
    espec, epa, _ = _compile_pyd_type(arg, mod_name, frames_box, cfg, adapter_factory, extra_ns)
    if epa is not None:
        espec['sub_pa'] = epa
    return _attach_sub_fast_eval(espec)


def _compile_pyd_union(raw_args, mod_name, frames_box, cfg, adapter_factory, extra_ns):
    non_none = [a for a in raw_args if a is not _NONE_TYPE]
    has_none = len(non_none) < len(raw_args)
    if len(non_none) == 1:
        spec, sub_pa, _ = _compile_pyd_type(non_none[0], mod_name, frames_box, cfg, adapter_factory, extra_ns)
        return ({**spec, 'nullable': True} if has_none else spec), sub_pa
    branches = []
    for arg in non_none:
        resolved_arg, _, _ = _unwrap_pyd_annotated(arg, mod_name, frames_box, extra_ns)
        bspec = _compile_sub_item(arg, mod_name, frames_box, cfg, adapter_factory, extra_ns)
        bspec['union_label'] = _type_branch_label(resolved_arg)
        branches.append(bspec)
    return {'type': '__pyd_union__', 'strict': bool(cfg['strict']), 'branches': tuple(branches), **({'nullable': True} if has_none else {})}, None


def _compile_pyd_container(origin, is_bare, args, mod_name, frames_box, cfg, adapter_factory, extra_ns):
    strict_def = bool(cfg['strict'])
    if origin is tuple and not (is_bare or (len(args) == 2 and args[1] is Ellipsis)):
        pos_args = () if args == ((),) else args
        return {'type': '__pyd_pos_tuple__', 'strict': strict_def, 'pos_specs': tuple(_compile_sub_item(a, mod_name, frames_box, cfg, adapter_factory, extra_ns) for a in pos_args)}, None
    if origin is tuple or origin in _SEQ_ORIGINS:
        kind = 'tuple' if origin is tuple else ('frozenset' if origin is frozenset else ('set' if origin is set else 'list'))
        spec = {'type': '__pyd_list__', 'strict': strict_def, 'container_kind': kind}
        if args and args[0] is not Any and not isinstance(args[0], TypeVar):
            spec['item_spec'] = _compile_sub_item(args[0], mod_name, frames_box, cfg, adapter_factory, extra_ns)
        return spec, None
    spec = {'type': '__pyd_dict__', 'strict': strict_def}
    if len(args) == 2:
        if args[0] is not Any and not isinstance(args[0], TypeVar):
            kspec, _, _ = _compile_pyd_type(args[0], mod_name, frames_box, cfg, adapter_factory, extra_ns)
            spec['key_spec'] = _attach_sub_fast_eval(kspec)
        if args[1] is not Any and not isinstance(args[1], TypeVar):
            spec['val_spec'] = _compile_sub_item(args[1], mod_name, frames_box, cfg, adapter_factory, extra_ns)
    return spec, None


def _compile_direct_or_cls(tp, cfg, adapter_factory):
    if tp in _DIRECT_TYPE_MAP:
        spec = {'type': _DIRECT_TYPE_MAP[tp], 'strict': bool(cfg['strict'])}
        if tp in (str, Email, Url, HttpUrl) and cfg.get('str_strip_whitespace'):
            spec['strip_ws'] = True
        if tp is str and cfg.get('coerce_numbers_to_str'):
            spec['coerce_numbers_to_str'] = True
        return spec, None
    if isinstance(tp, type) and issubclass(tp, enum.Enum):
        return {'type': '__pyd_enum__', 'enum_cls': tp, 'strict': bool(cfg['strict'])}, None
    if isinstance(tp, type) and tp.__name__ in _maat_types:
        return {'type': tp.__name__}, None
    if _is_nested_class(tp):
        sub_pa = adapter_factory(tp)
        return {'type': '__pyd_model__', 'sub_pa': sub_pa}, sub_pa
    raise TypeError(f'Unsupported field annotation: {tp!r}')


def _compile_pyd_core(tp, mod_name, frames_box, cfg, adapter_factory, extra_ns=None):
    if isinstance(tp, TypeVar):
        raise TypeError(f'Unparameterized TypeVar annotation: {tp!r}')
    if isinstance(tp, str) and tp in _maat_types:
        return {'type': tp}, None
    origin = get_origin(tp)
    if origin is Literal:
        return {'type': '__pyd_literal__', 'choices': tuple(get_args(tp)), 'strict': bool(cfg['strict'])}, None
    if origin in _UNION_ORIGINS:
        return _compile_pyd_union(get_args(tp), mod_name, frames_box, cfg, adapter_factory, extra_ns)
    if origin in (*_SEQ_ORIGINS, *_MAP_ORIGINS, tuple) or tp in (*_SEQ_ORIGINS, *_MAP_ORIGINS, tuple):
        is_bare = origin is None
        return _compile_pyd_container(tp if is_bare else origin, is_bare, () if is_bare else get_args(tp), mod_name, frames_box, cfg, adapter_factory, extra_ns)
    return _compile_direct_or_cls(tp, cfg, adapter_factory)


def _literal_json_schema(choices, use_const=True):
    raw_vals = [c.value if isinstance(c, enum.Enum) else c for c in choices]
    out = {'const': raw_vals[0]} if (use_const and len(raw_vals) == 1) else {'enum': raw_vals}
    seen = {type(v) for v in raw_vals}
    for exp_set, jtype in (({str}, 'string'), ({int}, 'integer'), ({bool}, 'boolean')):
        if seen == exp_set:
            return {**out, 'type': jtype}
    return {**out, 'type': 'number'} if (seen <= {int, float} and bool not in seen) else out


def _apply_schema_bounds(spec, prop):
    tp = spec['type']
    for mk, jk in (('min_length', 'minLength'), ('max_length', 'maxLength'), ('regex', 'pattern')):
        if mk in spec:
            prop[jk] = spec[mk]
    if 'choices' in spec and tp != '__pyd_literal__':
        prop['enum'] = list(spec['choices'])
    if tp in ('__pyd_int__', '__pyd_float__', '__pyd_decimal__'):
        for mk, jk in (('min_amount', 'minimum'), ('max_amount', 'maximum'), ('gt', 'exclusiveMinimum'), ('lt', 'exclusiveMaximum'), ('multiple_of', 'multipleOf')):
            if mk in spec:
                prop[jk] = spec[mk]
    elif tp in ('__pyd_list__', '__pyd_dict__'):
        for mk, jk in (('min_amount', 'minProperties' if tp == '__pyd_dict__' else 'minItems'), ('max_amount', 'maxProperties' if tp == '__pyd_dict__' else 'maxItems')):
            if mk in spec:
                prop[jk] = spec[mk]


def _container_json_prop(tp, spec, by_alias, strict_tool, defs, visiting, norm_def):
    if tp == '__pyd_union__':
        return {'anyOf': [_spec_to_json_schema(b, b.get('sub_pa'), None, by_alias, strict_tool, defs, visiting, norm_def) for b in spec['branches']]}
    if tp == '__pyd_pos_tuple__':
        items = [_spec_to_json_schema(ps, ps.get('sub_pa'), None, by_alias, strict_tool, defs, visiting, norm_def) for ps in spec['pos_specs']]
        return {'type': 'array', 'prefixItems': items, 'minItems': len(items), 'maxItems': len(items)}
    if tp == '__pyd_list__':
        prop = {'type': 'array', **({'uniqueItems': True} if spec.get('container_kind') in ('set', 'frozenset') else {})}
        if 'item_spec' in spec:
            prop['items'] = _spec_to_json_schema(spec['item_spec'], spec['item_spec'].get('sub_pa'), None, by_alias, strict_tool, defs, visiting, norm_def)
        return prop
    if tp == '__pyd_dict__':
        return {'type': 'object', **({'additionalProperties': _spec_to_json_schema(spec['val_spec'], spec['val_spec'].get('sub_pa'), None, by_alias, strict_tool, defs, visiting, norm_def)} if 'val_spec' in spec else {})}
    return dict(_SCALAR_JSON_TYPES.get(tp, {'type': 'string'}))


def _base_json_prop(spec, sub_pa, by_alias, strict_tool, defs, visiting, norm_def):
    eff_sub = sub_pa or spec.get('sub_pa')
    if eff_sub is not None:
        name = eff_sub.cls.__name__
        if name not in defs and name not in visiting:
            visiting.add(name)
            defs[name] = eff_sub._build_object_json_schema(by_alias, strict_tool, defs, visiting, norm_def)
            visiting.discard(name)
        return {'$ref': f'#/$defs/{name}'}
    tp = spec['type']
    if tp == '__pyd_literal__':
        return _literal_json_schema(tuple(spec['choices']), use_const=True)
    if tp == '__pyd_enum__':
        ecls = spec['enum_cls']
        if ecls.__name__ not in defs:
            defs[ecls.__name__] = {**_literal_json_schema(tuple(m.value for m in ecls), use_const=False), 'title': ecls.__name__}
        return {'$ref': f'#/$defs/{ecls.__name__}'}
    return _container_json_prop(tp, spec, by_alias, strict_tool, defs, visiting, norm_def)


def _spec_to_json_schema(spec, sub_pa=None, extra_meta=None, by_alias=True, strict_tool=False, defs=None, visiting=None, norm_def=lambda x: x, prop_name=None):
    local_defs, local_vis = (defs if defs is not None else {}), (visiting if visiting is not None else set())
    prop = _base_json_prop(spec, sub_pa, by_alias, strict_tool, local_defs, local_vis, norm_def)
    _apply_schema_bounds(spec, prop)
    if spec.get('nullable'):
        prop['anyOf'].append({'type': 'null'}) if 'anyOf' in prop else None
        prop = prop if 'anyOf' in prop else {'anyOf': [prop, {'type': 'null'}]}
    if 'default' in spec:
        dv = spec['default']
        prop['default'] = norm_def(dv.factory() if isinstance(dv, _FactorySentinel) else dv)
    for mk in ('title', 'description', 'examples'):
        if extra_meta and mk in extra_meta:
            prop[mk] = extra_meta[mk]
    if prop_name is not None and 'title' not in prop and '$ref' not in prop:
        prop['title'] = prop_name.replace('_', ' ').title()
    if defs is None and local_defs:
        prop['$defs'] = local_defs
    return prop
