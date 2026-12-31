from datetime import date, datetime, time, timedelta, timezone
import functools
import math
import re
from uuid import UUID

from .exceptions import Invalid

Decimal = InvalidOperation = IPv4Address = IPv6Address = Path = PurePath = socket = urlsplit = None
_COMPILE_RE = functools.lru_cache(maxsize=512)(re.compile)
_TRUE_STRS = {'true', '1', 'yes', 'on', 't', 'y'}
_FALSE_STRS = {'false', '0', 'no', 'off', 'f', 'n'}
_ISO_DATE_PAT = r'^(\d{4})-(\d{2})-(\d{2})\Z'
_ISO_TIME_PAT = r'^(\d{2}):(\d{2})(?::(\d{2})(?:\.(\d+))?)?(?:([Zz])|([+-])(\d{2}):?(\d{2}))?\Z'
_ISO_DT_PAT = r'^(\d{4})-(\d{2})-(\d{2})(?:[Tt_ ](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d+))?)?(?:([Zz])|([+-])(\d{2}):?(\d{2}))?)?\Z'
_ISO_TD_PAT = r'^([+-])?P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?)?\Z'
_STR_TD_PAT = r'^([+-])?(?:(\d+) days?,? )?(\d{1,2}):(\d{2}):(\d{2})(?:\.(\d+))?\Z'
_UUID4_STR_PAT = r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-4[0-9a-fA-F]{3}-[89abAB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}\Z'
_IPV4_STR_PAT = r'^(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?:\.(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)){3}\Z'
_CTL_WS_PAT = r'[\x00-\x20\x7f]'
_EMAIL_LOCAL_PAT = r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+\Z"
_ASCII_DOMAIN_PAT = (
    r'^(?=.{1,253}\Z)[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?'
    r'(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*\.(?:[A-Za-z]{2,63}|xn--[A-Za-z0-9-]{2,59})\Z'
)
_URI_SCHEME_PAT = r'^[A-Za-z][A-Za-z0-9+.-]*\Z'


def _ensure_decimal():
    global Decimal, InvalidOperation
    from decimal import Decimal as _D, InvalidOperation as _IO
    Decimal, InvalidOperation = _D, _IO


def _ensure_ip():
    global IPv4Address, IPv6Address, socket
    if socket is None:
        from ipaddress import IPv4Address as _V4, IPv6Address as _V6
        import socket as _sock
        IPv4Address, IPv6Address, socket = _V4, _V6, _sock


def _ensure_path():
    global Path, PurePath
    if PurePath is None:
        from pathlib import Path as _P, PurePath as _PP
        Path, PurePath = _P, _PP


def _ensure_url():
    global urlsplit
    from urllib.parse import urlsplit as _us
    urlsplit = _us


class Email(str):
    pass


class Url(str):
    pass


class HttpUrl(Url):
    pass


def _match_regex(regex, val):
    pat = regex if isinstance(regex, re.Pattern) else _COMPILE_RE(regex)
    return pat.match(val) is not None


def _fullmatch_regex(regex, val):
    pat = regex if isinstance(regex, re.Pattern) else _COMPILE_RE(regex)
    return pat.fullmatch(val) is not None


def _check_choices(val, key, choices):
    if choices is not None and val not in choices:
        raise Invalid(f'key: "{key}" contains invalid item "{val}": not in valid choices {choices}')


def _check_str_bounds(val, key, item):
    min_length = item.get('min_length')
    if min_length is not None and len(val) < min_length:
        raise Invalid(f'key: "{key}" contains invalid item "{val}": less then minimal length of {min_length}')
    max_length = item.get('max_length')
    if max_length is not None and len(val) > max_length:
        raise Invalid(f'key: "{key}" contains invalid item "{val}": more then maximal length of {max_length}')
    regex = item.get('regex')
    if regex is not None and not _match_regex(regex, val):
        raise Invalid(f'key: "{key}" contains invalid item "{val}": does not adhere to regex rules {regex}')
    full_regex = item.get('full_regex')
    if full_regex is not None and not _fullmatch_regex(full_regex, val):
        raise Invalid(f'key: "{key}" contains invalid item "{val}": does not adhere to regex rules {full_regex}')
    _check_choices(val, key, item.get('choices'))


def _coerce_str(val, key, item):
    if item.get('cast'):
        try:
            val = str(val)
        except (ValueError, TypeError):
            raise Invalid(f'key: "{key}" contains invalid item "{type(val).__name__}": unable to convert from type  to str')
    if not isinstance(val, str):
        raise Invalid(f'key: "{key}" contains invalid item "{val}" with type "{type(val).__name__}": not of type string')
    return val


def str_item_validation(val, key, item):
    if type(val) is not str:
        val = _coerce_str(val, key, item)
    elif len(item) == 1:
        return val
    _check_str_bounds(val, key, item)
    return val


def str_validation(val, key=None, min_length=None, max_length=None, regex=None, choices=None, cast=None, full_regex=None, *args, **kwargs):
    return str_item_validation(val, key, {'min_length': min_length, 'max_length': max_length, 'regex': regex, 'full_regex': full_regex, 'choices': choices, 'cast': cast})


def _check_exclusive_bounds(val, key, gt, lt):
    try:
        if gt is not None and val <= gt:
            raise Invalid(f'key: "{key}" contains invalid item "{val}": not greater than {gt}')
        if lt is not None and val >= lt:
            raise Invalid(f'key: "{key}" contains invalid item "{val}": not less than {lt}')
    except TypeError:
        raise Invalid(f'key: "{key}" contains invalid item "{val}": cannot compare value with bound')


def _check_bounds(val, key, item, label):
    min_amount, max_amount = item.get('min_amount'), item.get('max_amount')
    try:
        if min_amount is not None and val < min_amount:
            raise Invalid(f'key: "{key}" contains invalid item "{val}": {label} is less then {min_amount}')
        if max_amount is not None and val > max_amount:
            raise Invalid(f'key: "{key}" contains invalid item "{val}": {label} is more then {max_amount}')
    except TypeError:
        raise Invalid(f'key: "{key}" contains invalid item "{val}": cannot compare {label} with bound')
    gt, lt = item.get('gt'), item.get('lt')
    if gt is not None or lt is not None:
        _check_exclusive_bounds(val, key, gt, lt)


def _coerce_int(val, key, item):
    if isinstance(val, bool):
        raise Invalid(f'key: "{key}" contains invalid item "{val}" with type "bool": not of type int')
    if item.get('cast'):
        try:
            return int(val)
        except (ValueError, TypeError, OverflowError):
            raise Invalid(f'key: "{key}" contains invalid item "{type(val).__name__}": unable to convert from type "{val}" to integer')
    if not isinstance(val, int):
        raise Invalid(f'key: "{key}" contains invalid item "{val}" with type "{type(val).__name__}": not of type int')
    return val


def int_item_validation(val, key, item):
    if type(val) is not int:
        val = _coerce_int(val, key, item)
    elif len(item) == 1:
        return val
    min_amount = item.get('min_amount')
    if min_amount is not None and val < min_amount:
        raise Invalid(f'key: "{key}" contains invalid item "{val}": integer is less then {min_amount}')
    max_amount = item.get('max_amount')
    if max_amount is not None and val > max_amount:
        raise Invalid(f'key: "{key}" contains invalid item "{val}": integer is more then {max_amount}')
    gt, lt = item.get('gt'), item.get('lt')
    if gt is not None or lt is not None:
        _check_exclusive_bounds(val, key, gt, lt)
    return val


def int_validation(val, key=None, min_amount=None, max_amount=None, cast=None, gt=None, lt=None, *args, **kwargs):
    return int_item_validation(val, key, {'min_amount': min_amount, 'max_amount': max_amount, 'cast': cast, 'gt': gt, 'lt': lt})


def _coerce_float(val, key, item):
    if item.get('cast'):
        try:
            val = float(val)
        except (ValueError, TypeError):
            raise Invalid(f'key: "{key}" contains invalid item "{type(val).__name__}": unable to convert from type "{val}" to float')
    if not isinstance(val, float) or math.isnan(val):
        raise Invalid(f'key: "{key}" contains invalid item "{val}" with type "{type(val).__name__}": not of type float')
    return val


def float_item_validation(val, key, item):
    if type(val) is float and not math.isnan(val):
        if len(item) == 1:
            return val
    else:
        val = _coerce_float(val, key, item)
    min_amount = item.get('min_amount')
    if min_amount is not None and val < min_amount:
        raise Invalid(f'key: "{key}" contains invalid item "{val}": float is less then {min_amount}')
    max_amount = item.get('max_amount')
    if max_amount is not None and val > max_amount:
        raise Invalid(f'key: "{key}" contains invalid item "{val}": float is more then {max_amount}')
    gt, lt = item.get('gt'), item.get('lt')
    if gt is not None or lt is not None:
        _check_exclusive_bounds(val, key, gt, lt)
    return val


def float_validation(val, key=None, min_amount=None, max_amount=None, cast=None, gt=None, lt=None, *args, **kwargs):
    return float_item_validation(val, key, {'min_amount': min_amount, 'max_amount': max_amount, 'cast': cast, 'gt': gt, 'lt': lt})


def _check_container_len(val, key, item, max_prefix=True):
    min_amount = item.get('min_amount')
    if min_amount is not None and len(val) < min_amount:
        raise Invalid(f'key: "{key}" contains invalid item "{val}": contains less then minimal amount of {min_amount}')
    max_amount = item.get('max_amount')
    if max_amount is not None and len(val) > max_amount:
        prefix = f'key: "{key}"' if max_prefix else f'{key}'
        raise Invalid(f'{prefix} contains invalid item {val}: contains more then maximum amount of {max_amount}')


def list_item_validation(val, key, item):
    if not isinstance(val, list):
        raise Invalid(f'key: "{key}" contains invalid item "{val}" with type "{type(val).__name__}": not of type list')
    if len(item) > 1:
        _check_container_len(val, key, item, max_prefix=False)
    return val


def list_validation(val, key=None, min_amount=None, max_amount=None, *args, **kwargs):
    return list_item_validation(val, key, {'min_amount': min_amount, 'max_amount': max_amount})


_EXACT_SCALAR_TYPES = {
    'int': int, 'str': str, 'float': float, 'bool': bool, 'bytes': bytes,
    'set': set, 'frozenset': frozenset, 'tuple': tuple, 'list': list, 'dict': dict,
    'date': date, 'datetime': datetime, 'time': time, 'timedelta': timedelta,
}


def _validate_dict_entries(val, key, keys_spec, values_spec):
    kfn = _lookup_elem_validator(keys_spec, key) if keys_spec is not None else None
    vfn = _lookup_elem_validator(values_spec, key) if values_spec is not None else None
    k_str_fast = keys_spec is not None and len(keys_spec) == 1 and keys_spec.get('type') == 'str'
    v_exact = _EXACT_SCALAR_TYPES.get(values_spec.get('type')) if (values_spec is not None and len(values_spec) == 1) else None
    if v_exact is float:
        v_exact = None
    v_null = bool(values_spec and values_spec.get('nullable'))
    out = {}
    for k, v in val.items():
        nk = k if (k_str_fast and type(k) is str) else (kfn(k, key, keys_spec) if kfn is not None else k)
        nv = v if (v_exact is not None and type(v) is v_exact) else (None if (v_null and v is None) else (vfn(v, key, values_spec) if vfn is not None else v))
        out[nk] = nv
    return out


def dict_item_validation(val, key, item):
    if not isinstance(val, dict):
        raise Invalid(f'"{key}": is not a dictionary')
    if len(item) > 1:
        min_amount = item.get('min_amount')
        if min_amount is not None and len(val) < min_amount:
            raise Invalid(f'key: "{key}" contains invalid item "{val}": {len(val)} contains less then minimal amount of {min_amount}')
        max_amount = item.get('max_amount')
        if max_amount is not None and len(val) > max_amount:
            raise Invalid(f'key: "{key}" contains invalid item "{val}": {len(val)} contains more then maximum amount of {max_amount}')
        key_regex = item.get('key_regex')
        if key_regex is not None:
            for k in val.keys():
                if not _match_regex(key_regex, str(k)):
                    raise Invalid(f'{key}: has dictionary key "{k}" that does not adhere to regex {key_regex}')
        keys_spec, values_spec = item.get('keys'), item.get('values')
        if keys_spec is not None or values_spec is not None:
            return _validate_dict_entries(val, key, keys_spec, values_spec)
    return val


def dict_validation(val, key=None, min_amount=None, max_amount=None, key_regex=None, keys=None, values=None, *args, **kwargs):
    return dict_item_validation(val, key, {'min_amount': min_amount, 'max_amount': max_amount, 'key_regex': key_regex, 'keys': keys, 'values': values})


def uuid_item_validation(val, key, item):
    if item is None or len(item) == 1:
        if type(val) is str and _COMPILE_RE(_UUID4_STR_PAT).match(val) is not None:
            return val
        if type(val) is UUID and val.version == 4:
            return val
    version = 4 if item is None else item.get('version', 4)
    if isinstance(val, UUID):
        parsed = val
    elif isinstance(val, str):
        try:
            parsed = UUID(val)
        except ValueError:
            raise Invalid(f'key: "{key}" contains invalid item "{val}": invalid UUID{version or ""}')
    else:
        raise Invalid(f'key: "{key}" contains invalid item "{val}": invalid UUID{version or ""}')
    if version is not None and parsed.version != version:
        raise Invalid(f'key: "{key}" contains invalid item "{val}": invalid UUID{version}')
    return parsed if (item is not None and item.get('cast')) else val


def uuid_validation(val, key=None, version=4, cast=None, *args, **kwargs):
    return uuid_item_validation(val, key, {'version': version, 'cast': cast})


def _cast_bool(val, key):
    if type(val) is int and val in (0, 1):
        return bool(val)
    if isinstance(val, str):
        low = val.strip().lower()
        if low in _TRUE_STRS or low in _FALSE_STRS:
            return low in _TRUE_STRS
    raise Invalid(f'key: "{key}" contains invalid item "{val}": unable to convert to bool')


def bool_item_validation(val, key, item):
    if type(val) is bool and len(item) == 1:
        return val
    if item.get('cast') and type(val) is not bool:
        val = _cast_bool(val, key)
    if type(val) is not bool:
        raise Invalid(f'key: "{key}" contains invalid item "{val}" with type "{type(val).__name__}": not of type bool')
    _check_choices(val, key, item.get('choices'))
    return val


def bool_validation(val, key=None, choices=None, cast=None, *args, **kwargs):
    return bool_item_validation(val, key, {'choices': choices, 'cast': cast})


def _cast_bytes(val, key, encoding):
    if isinstance(val, bytearray):
        return bytes(val)
    if isinstance(val, str):
        try:
            return val.encode(encoding or 'utf-8')
        except (LookupError, UnicodeEncodeError):
            raise Invalid(f'key: "{key}" contains invalid item: unable to encode to bytes')
    raise Invalid(f'key: "{key}" contains invalid item "{type(val).__name__}": unable to convert to bytes')


def bytes_item_validation(val, key, item):
    if type(val) is bytes and len(item) == 1:
        return val
    if item.get('cast') and not isinstance(val, bytes):
        val = _cast_bytes(val, key, item.get('encoding', 'utf-8'))
    if not isinstance(val, bytes):
        raise Invalid(f'key: "{key}" contains invalid item "{val}" with type "{type(val).__name__}": not of type bytes')
    min_length = item.get('min_length')
    if min_length is not None and len(val) < min_length:
        raise Invalid(f'key: "{key}" contains invalid item: less then minimal length of {min_length}')
    max_length = item.get('max_length')
    if max_length is not None and len(val) > max_length:
        raise Invalid(f'key: "{key}" contains invalid item: more then maximal length of {max_length}')
    _check_choices(val, key, item.get('choices'))
    return val


def bytes_validation(val, key=None, min_length=None, max_length=None, choices=None, encoding='utf-8', cast=None, *args, **kwargs):
    return bytes_item_validation(val, key, {'min_length': min_length, 'max_length': max_length, 'choices': choices, 'encoding': encoding, 'cast': cast})


def _cast_decimal(val, key):
    if isinstance(val, bool) or not isinstance(val, (int, float, str)):
        raise Invalid(f'key: "{key}" contains invalid item "{type(val).__name__}": unable to convert to decimal')
    try:
        out = Decimal(str(val)) if isinstance(val, float) else Decimal(val)
    except (InvalidOperation, ValueError):
        raise Invalid(f'key: "{key}" contains invalid item "{val}": unable to convert to decimal')
    if not out.is_finite():
        raise Invalid(f'key: "{key}" contains invalid item "{val}": decimal must be finite')
    return out


def _decimal_digits_and_places(val):
    tup = val.as_tuple()
    places = -tup.exponent if tup.exponent < 0 else 0
    if tup.digits == (0,):
        return 0, places
    int_digits = max(len(tup.digits) + tup.exponent, 0) if tup.exponent >= 0 else max(len(tup.digits) - places, 0)
    return int_digits, places


def _check_decimal_precision(val, key, max_digits, decimal_places):
    int_digits, places = _decimal_digits_and_places(val)
    if decimal_places is not None and places > decimal_places:
        raise Invalid(f'key: "{key}" contains invalid item "{val}": exceeds {decimal_places} decimal places')
    if max_digits is not None and (int_digits + places) > max_digits:
        raise Invalid(f'key: "{key}" contains invalid item "{val}": exceeds {max_digits} total digits')


def decimal_item_validation(val, key, item):
    if Decimal is None:
        _ensure_decimal()
    if type(val) is Decimal and val.is_finite() and len(item) == 1:
        return val
    if item.get('cast') and not isinstance(val, Decimal):
        val = _cast_decimal(val, key)
    if not isinstance(val, Decimal) or not val.is_finite():
        raise Invalid(f'key: "{key}" contains invalid item "{val}" with type "{type(val).__name__}": not a finite Decimal')
    _check_bounds(val, key, item, 'decimal')
    md, dp = item.get('max_digits'), item.get('decimal_places')
    if md is not None or dp is not None:
        _check_decimal_precision(val, key, md, dp)
    _check_choices(val, key, item.get('choices'))
    return val


def decimal_validation(val, key=None, min_amount=None, max_amount=None, gt=None, lt=None, max_digits=None, decimal_places=None, choices=None, cast=None, *args, **kwargs):
    return decimal_item_validation(val, key, {'min_amount': min_amount, 'max_amount': max_amount, 'gt': gt, 'lt': lt, 'max_digits': max_digits, 'decimal_places': decimal_places, 'choices': choices, 'cast': cast})


def _parse_tz_offset(z_flag, sign, hh_s, mm_s):
    if z_flag or not sign:
        return timezone.utc if z_flag else None
    hh, mm = int(hh_s or '0'), int(mm_s or '0')
    if hh > 23 or mm > 59:
        raise ValueError('timezone offset out of range')
    return timezone(timedelta(minutes=(1 if sign == '+' else -1) * (hh * 60 + mm)))


def _parse_with_formats(val, formats):
    fmt_list = (formats,) if isinstance(formats, str) else tuple(formats)
    for fmt in fmt_list:
        try:
            return datetime.strptime(val, fmt)
        except ValueError:
            continue
    return None


def _check_tz_mode(val, key, tz_mode):
    if tz_mode is None:
        return
    is_aware = val.utcoffset() is not None
    if tz_mode == 'aware' and not is_aware:
        raise Invalid(f'key: "{key}" contains invalid item "{val}": must be timezone-aware')
    if tz_mode == 'naive' and is_aware:
        raise Invalid(f'key: "{key}" contains invalid item "{val}": must be timezone-naive')
    if tz_mode not in ('aware', 'naive'):
        raise Invalid(f'key: "{key}" invalid tz constraint "{tz_mode}"')


def _cast_datetime(val, key, formats):
    if not isinstance(val, str):
        raise Invalid(f'key: "{key}" contains invalid item "{type(val).__name__}": unable to convert to datetime')
    if formats is not None:
        parsed = _parse_with_formats(val, formats)
        if parsed is not None:
            return parsed
        raise Invalid(f'key: "{key}" contains invalid item "{val}": does not match datetime formats')
    m = _COMPILE_RE(_ISO_DT_PAT).match(val)
    if m:
        yy, mo, dd, hh, mm, ss, frac, zf, sgn, tzh, tzm = m.groups()
        try:
            return datetime(int(yy), int(mo), int(dd)) if hh is None else datetime(int(yy), int(mo), int(dd), int(hh), int(mm), int(ss or '0'), int(frac[:6].ljust(6, '0')) if frac else 0, tzinfo=_parse_tz_offset(zf, sgn, tzh, tzm))
        except ValueError:
            pass
    raise Invalid(f'key: "{key}" contains invalid item "{val}": invalid ISO datetime')


def datetime_item_validation(val, key, item):
    if type(val) is datetime and len(item) == 1:
        return val
    if item.get('cast') and not isinstance(val, datetime):
        val = _cast_datetime(val, key, item.get('formats'))
    if not isinstance(val, datetime):
        raise Invalid(f'key: "{key}" contains invalid item "{val}" with type "{type(val).__name__}": not of type datetime')
    _check_tz_mode(val, key, item.get('tz'))
    _check_bounds(val, key, item, 'datetime')
    return val


def datetime_validation(val, key=None, formats=None, min_amount=None, max_amount=None, gt=None, lt=None, tz=None, cast=None, *args, **kwargs):
    return datetime_item_validation(val, key, {'formats': formats, 'min_amount': min_amount, 'max_amount': max_amount, 'gt': gt, 'lt': lt, 'tz': tz, 'cast': cast})


def _cast_date(val, key, formats):
    if not isinstance(val, str):
        raise Invalid(f'key: "{key}" contains invalid item "{type(val).__name__}": unable to convert to date')
    if formats is not None:
        parsed = _parse_with_formats(val, formats)
        if parsed is not None:
            return parsed.date()
        raise Invalid(f'key: "{key}" contains invalid item "{val}": does not match date formats')
    m = _COMPILE_RE(_ISO_DATE_PAT).match(val)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass
    raise Invalid(f'key: "{key}" contains invalid item "{val}": invalid ISO date')


def date_item_validation(val, key, item):
    if type(val) is date and len(item) == 1:
        return val
    if item.get('cast') and not (isinstance(val, date) and not isinstance(val, datetime)):
        val = _cast_date(val, key, item.get('formats'))
    if not isinstance(val, date) or isinstance(val, datetime):
        raise Invalid(f'key: "{key}" contains invalid item "{val}" with type "{type(val).__name__}": not of type date')
    _check_bounds(val, key, item, 'date')
    return val


def date_validation(val, key=None, formats=None, min_amount=None, max_amount=None, gt=None, lt=None, cast=None, *args, **kwargs):
    return date_item_validation(val, key, {'formats': formats, 'min_amount': min_amount, 'max_amount': max_amount, 'gt': gt, 'lt': lt, 'cast': cast})


def _cast_time(val, key, formats):
    if not isinstance(val, str):
        raise Invalid(f'key: "{key}" contains invalid item "{type(val).__name__}": unable to convert to time')
    if formats is not None:
        parsed = _parse_with_formats(val, formats)
        if parsed is not None:
            return parsed.timetz() if parsed.tzinfo else parsed.time()
        raise Invalid(f'key: "{key}" contains invalid item "{val}": does not match time formats')
    m = _COMPILE_RE(_ISO_TIME_PAT).match(val)
    if m:
        hh, mm, ss, frac, zf, sgn, tzh, tzm = m.groups()
        try:
            return time(int(hh), int(mm), int(ss or '0'), int(frac[:6].ljust(6, '0')) if frac else 0, tzinfo=_parse_tz_offset(zf, sgn, tzh, tzm))
        except ValueError:
            pass
    raise Invalid(f'key: "{key}" contains invalid item "{val}": invalid ISO time')


def time_item_validation(val, key, item):
    if type(val) is time and len(item) == 1:
        return val
    if item.get('cast') and not isinstance(val, time):
        val = _cast_time(val, key, item.get('formats'))
    if not isinstance(val, time):
        raise Invalid(f'key: "{key}" contains invalid item "{val}" with type "{type(val).__name__}": not of type time')
    _check_tz_mode(val, key, item.get('tz'))
    _check_bounds(val, key, item, 'time')
    return val


def time_validation(val, key=None, formats=None, min_amount=None, max_amount=None, gt=None, lt=None, tz=None, cast=None, *args, **kwargs):
    return time_item_validation(val, key, {'formats': formats, 'min_amount': min_amount, 'max_amount': max_amount, 'gt': gt, 'lt': lt, 'tz': tz, 'cast': cast})


def _parse_timedelta_str(val):
    m = _COMPILE_RE(_ISO_TD_PAT).match(val)
    if m and any(m.groups()[1:]):
        sgn, dd, hh, mm, ss = m.groups()
        td = timedelta(days=int(dd or 0), hours=int(hh or 0), minutes=int(mm or 0), seconds=float(ss or 0))
        return -td if sgn == '-' else td
    m2 = _COMPILE_RE(_STR_TD_PAT).match(val)
    if m2:
        sgn, dd, hh, mm, ss, frac = m2.groups()
        mi, si = int(mm), int(ss)
        if mi >= 60 or si >= 60:
            return None
        us = int(frac[:6].ljust(6, '0')) if frac else 0
        td = timedelta(days=int(dd or 0), hours=int(hh), minutes=mi, seconds=si, microseconds=us)
        return -td if sgn == '-' else td
    return None


def _cast_timedelta(val, key):
    try:
        if not isinstance(val, bool) and isinstance(val, (int, float)) and math.isfinite(val):
            return timedelta(seconds=float(val))
        if isinstance(val, str):
            parsed = _parse_timedelta_str(val)
            if parsed is not None:
                return parsed
    except OverflowError:
        pass
    raise Invalid(f'key: "{key}" contains invalid item "{val}": unable to convert to timedelta')


def timedelta_item_validation(val, key, item):
    if type(val) is timedelta and len(item) == 1:
        return val
    if item.get('cast') and not isinstance(val, timedelta):
        val = _cast_timedelta(val, key)
    if not isinstance(val, timedelta):
        raise Invalid(f'key: "{key}" contains invalid item "{val}" with type "{type(val).__name__}": not of type timedelta')
    _check_bounds(val, key, item, 'timedelta')
    return val


def timedelta_validation(val, key=None, min_amount=None, max_amount=None, gt=None, lt=None, cast=None, *args, **kwargs):
    return timedelta_item_validation(val, key, {'min_amount': min_amount, 'max_amount': max_amount, 'gt': gt, 'lt': lt, 'cast': cast})


def _resolve_enum_member(val, key, enum_cls, cast):
    if isinstance(val, enum_cls):
        return val
    if cast:
        try:
            member = enum_cls(val)
        except (ValueError, TypeError):
            member = None
        if member is not None and (isinstance(val, bool) is isinstance(member.value, bool)):
            return member
    raise Invalid(f'key: "{key}" contains invalid item "{val}": not a member of {enum_cls.__name__}')


def enum_item_validation(val, key, item):
    enum_cls, choices = item.get('enum_cls'), item.get('choices')
    if enum_cls is not None:
        out = _resolve_enum_member(val, key, enum_cls, item.get('cast'))
        _check_choices(out, key, choices)
        return out
    if choices is not None:
        for c in choices:
            if type(val) is type(c) and val == c:
                return val
        raise Invalid(f'key: "{key}" contains invalid item "{val}": not in valid choices {choices}')
    raise Invalid(f'key: "{key}" enum validation requires enum_cls or choices')


def enum_validation(val, key=None, enum_cls=None, choices=None, cast=None, *args, **kwargs):
    return enum_item_validation(val, key, {'enum_cls': enum_cls, 'choices': choices, 'cast': cast})


def _lookup_elem_validator(sp, key):
    if not isinstance(sp, dict):
        raise Invalid(f'key: "{key}" invalid items spec "{sp}"')
    try:
        return types[sp['type']]
    except KeyError:
        raise Invalid(f"{sp.get('type')} is not registered as type")


def _validate_seq_elements(seq, key, items_spec):
    if isinstance(items_spec, dict):
        vfn = _lookup_elem_validator(items_spec, key)
        allow_null = bool(items_spec.get('nullable'))
        return [None if (allow_null and el is None) else vfn(el, key, items_spec) for el in seq]
    specs, elems = tuple(items_spec), list(seq)
    if len(elems) != len(specs):
        raise Invalid(f'key: "{key}" contains invalid item: expected {len(specs)} tuple elements, got {len(elems)}')
    vfns = [(_lookup_elem_validator(sp, key), bool(sp.get('nullable')), sp) for sp in specs]
    return [None if (null_ok and el is None) else vfn(el, key, sp) for el, (vfn, null_ok, sp) in zip(elems, vfns)]


def _collection_item_validation(val, key, item, target_cls, label):
    if type(val) is target_cls and len(item) == 1:
        return val
    if item.get('cast') and not isinstance(val, target_cls):
        if not isinstance(val, (list, tuple, set, frozenset)):
            raise Invalid(f'key: "{key}" contains invalid item "{type(val).__name__}": unable to convert to {label}')
    elif not isinstance(val, target_cls):
        raise Invalid(f'key: "{key}" contains invalid item "{val}" with type "{type(val).__name__}": not of type {label}')
    items_spec = item.get('items')
    src = val if items_spec is None else _validate_seq_elements(val, key, items_spec)
    try:
        out = val if (items_spec is None and isinstance(val, target_cls)) else target_cls(src)
    except TypeError:
        raise Invalid(f'key: "{key}" contains unhashable element for {label}')
    _check_container_len(out, key, item)
    return out


def set_item_validation(val, key, item):
    return _collection_item_validation(val, key, item, set, 'set')


def set_validation(val, key=None, min_amount=None, max_amount=None, items=None, cast=None, *args, **kwargs):
    return set_item_validation(val, key, {'min_amount': min_amount, 'max_amount': max_amount, 'items': items, 'cast': cast})


def frozenset_item_validation(val, key, item):
    return _collection_item_validation(val, key, item, frozenset, 'frozenset')


def frozenset_validation(val, key=None, min_amount=None, max_amount=None, items=None, cast=None, *args, **kwargs):
    return frozenset_item_validation(val, key, {'min_amount': min_amount, 'max_amount': max_amount, 'items': items, 'cast': cast})


def tuple_item_validation(val, key, item):
    return _collection_item_validation(val, key, item, tuple, 'tuple')


def tuple_validation(val, key=None, min_amount=None, max_amount=None, items=None, cast=None, *args, **kwargs):
    return tuple_item_validation(val, key, {'min_amount': min_amount, 'max_amount': max_amount, 'items': items, 'cast': cast})


def _is_valid_domain_host(host):
    if not host:
        return False
    dom_re = _COMPILE_RE(_ASCII_DOMAIN_PAT)
    if host.isascii():
        return dom_re.match(host) is not None
    if host[0] == '.' or host[-1] == '.' or '..' in host:
        return False
    try:
        ascii_host = host.encode('idna').decode('ascii')
    except UnicodeError:
        return False
    return dom_re.match(ascii_host) is not None


def email_item_validation(val, key, item):
    if not isinstance(val, str):
        raise Invalid(f'key: "{key}" contains invalid item "{val}" with type "{type(val).__name__}": not of type email')
    has_opts = len(item) > 1
    cast = has_opts and bool(item.get('cast'))
    s = val.strip() if cast else val
    at_idx = s.find('@')
    if len(s) > 254 or at_idx <= 0 or at_idx > 64 or s.find('@', at_idx + 1) != -1 or _COMPILE_RE(_CTL_WS_PAT).search(s) is not None:
        raise Invalid(f'key: "{key}" contains invalid item "{val}": invalid email address')
    local, domain = s[:at_idx], s[at_idx + 1:]
    if local[0] == '.' or local[-1] == '.' or '..' in local or not _COMPILE_RE(_EMAIL_LOCAL_PAT).match(local) or not _is_valid_domain_host(domain):
        raise Invalid(f'key: "{key}" contains invalid item "{val}": invalid email address')
    out = f'{local}@{domain.lower()}' if cast else s
    if has_opts:
        _check_str_bounds(out, key, item)
    return out


def email_validation(val, key=None, min_length=None, max_length=None, regex=None, choices=None, cast=None, full_regex=None, *args, **kwargs):
    return email_item_validation(val, key, {'min_length': min_length, 'max_length': max_length, 'regex': regex, 'full_regex': full_regex, 'choices': choices, 'cast': cast})


def _is_valid_ipv6_str(s):
    _ensure_ip()
    if '%' not in s:
        try:
            socket.inet_pton(socket.AF_INET6, s)
            return True
        except OSError:
            return False
    try:
        IPv6Address(s)
        return True
    except ValueError:
        return False


def _is_valid_url_host(host):
    if not host:
        return False
    if ':' in host:
        return _is_valid_ipv6_str(host)
    return host == 'localhost' or _COMPILE_RE(_IPV4_STR_PAT).match(host) is not None or _is_valid_domain_host(host)


def _scheme_allowed(scheme, allowed):
    if allowed == '*':
        return _COMPILE_RE(_URI_SCHEME_PAT).match(scheme) is not None
    low = scheme.lower()
    for sc in allowed:
        if low == sc.lower():
            return True
    return False


def url_item_validation(val, key, item):
    if urlsplit is None:
        _ensure_url()
    if not isinstance(val, str):
        raise Invalid(f'key: "{key}" contains invalid item "{val}" with type "{type(val).__name__}": not of type url')
    has_opts = len(item) > 1
    s = val.strip() if (has_opts and item.get('cast')) else val
    if not s or _COMPILE_RE(_CTL_WS_PAT).search(s) is not None:
        raise Invalid(f'key: "{key}" contains invalid item "{val}": invalid URL')
    try:
        parts = urlsplit(s)
        port = parts.port
    except ValueError:
        raise Invalid(f'key: "{key}" contains invalid item "{val}": invalid URL')
    schemes = item.get('schemes') if has_opts else None
    allowed = ('http', 'https') if schemes is None else schemes
    if not _scheme_allowed(parts.scheme, allowed) or (port is not None and not (1 <= port <= 65535)) or not _is_valid_url_host(parts.hostname):
        raise Invalid(f'key: "{key}" contains invalid item "{val}": invalid URL')
    if has_opts:
        _check_str_bounds(s, key, item)
    return s


def url_validation(val, key=None, schemes=('http', 'https'), min_length=None, max_length=None, regex=None, choices=None, cast=None, full_regex=None, *args, **kwargs):
    return url_item_validation(val, key, {'schemes': schemes, 'min_length': min_length, 'max_length': max_length, 'regex': regex, 'full_regex': full_regex, 'choices': choices, 'cast': cast})


def _ip_str_fast(val, version):
    if version == 4:
        return _COMPILE_RE(_IPV4_STR_PAT).match(val) is not None
    if version == 6:
        return _is_valid_ipv6_str(val)
    return _is_valid_ipv6_str(val) if ':' in val else (_COMPILE_RE(_IPV4_STR_PAT).match(val) is not None)


def _ip_parse_obj(val, key, version):
    try:
        if version == 4:
            return IPv4Address(val)
        if version == 6:
            return IPv6Address(val)
        return IPv6Address(val) if ':' in val else IPv4Address(val)
    except ValueError:
        suffix = f'IPv{version}' if version is not None else 'IP'
        raise Invalid(f'key: "{key}" contains invalid item "{val}": invalid {suffix} address')


def _ip_validate(val, key, version, cast):
    _ensure_ip()
    if isinstance(val, (IPv4Address, IPv6Address)):
        if version is not None and val.version != version:
            raise Invalid(f'key: "{key}" contains invalid item "{val}": not an IPv{version} address')
        return val
    if not isinstance(val, str):
        raise Invalid(f'key: "{key}" contains invalid item "{val}" with type "{type(val).__name__}": invalid IP address')
    if cast:
        return _ip_parse_obj(val, key, version)
    if _ip_str_fast(val, version):
        return val
    suffix = f'IPv{version}' if version is not None else 'IP'
    raise Invalid(f'key: "{key}" contains invalid item "{val}": invalid {suffix} address')


def ip_item_validation(val, key, item):
    return _ip_validate(val, key, None if item is None else item.get('version'), bool(item and item.get('cast')))


def ip_validation(val, key=None, version=None, cast=None, *args, **kwargs):
    return _ip_validate(val, key, version, bool(cast))


def ipv4_item_validation(val, key, item):
    if type(val) is str and (item is None or len(item) == 1) and _COMPILE_RE(_IPV4_STR_PAT).match(val) is not None:
        return val
    return _ip_validate(val, key, 4, bool(item and item.get('cast')))


def ipv4_validation(val, key=None, cast=None, *args, **kwargs):
    return _ip_validate(val, key, 4, bool(cast))


def ipv6_item_validation(val, key, item):
    if type(val) is str and (item is None or len(item) == 1) and _is_valid_ipv6_str(val):
        return val
    return _ip_validate(val, key, 6, bool(item and item.get('cast')))


def ipv6_validation(val, key=None, cast=None, *args, **kwargs):
    return _ip_validate(val, key, 6, bool(cast))


def path_item_validation(val, key, item):
    _ensure_path()
    if isinstance(val, PurePath) and len(item) == 1:
        return val
    if item.get('cast') and isinstance(val, str):
        if '\x00' in val:
            raise Invalid(f'key: "{key}" contains invalid path with NUL byte')
        val = Path(val)
    if not isinstance(val, PurePath):
        raise Invalid(f'key: "{key}" contains invalid item "{val}" with type "{type(val).__name__}": not of type Path')
    if item.get('allow_relative') is False and not val.is_absolute():
        raise Invalid(f'key: "{key}" contains relative path "{val}": absolute path required')
    return val


def path_validation(val, key=None, allow_relative=True, cast=None, *args, **kwargs):
    return path_item_validation(val, key, {'allow_relative': allow_relative, 'cast': cast})


def _try_union_branch(val, key, bspec, cast_mode):
    if val is None and isinstance(bspec, dict) and bspec.get('nullable'):
        return True, None
    vfn = _lookup_elem_validator(bspec, key)
    if cast_mode and bspec.get('type') == 'str' and not bspec.get('cast') and isinstance(val, (list, dict, set, frozenset, tuple)):
        return False, None
    eff = bspec
    if not cast_mode and bspec.get('cast'):
        eff = {k: v for k, v in bspec.items() if k != 'cast'}
    elif cast_mode and not bspec.get('cast'):
        eff = {**bspec, 'cast': True}
    try:
        return True, vfn(val, key, eff)
    except Invalid:
        return False, None


def _match_exact_union_branch(val, key, branches):
    vtp = type(val)
    for bspec in branches:
        if isinstance(bspec, dict) and _EXACT_SCALAR_TYPES.get(bspec.get('type')) is vtp:
            if len(bspec) == 1 and not (vtp is float and math.isnan(val)):
                return True, val
            ok, out = _try_union_branch(val, key, bspec, False)
            if ok:
                return True, out
    return False, None


def union_item_validation(val, key, item):
    branches = item.get('any_of')
    if not branches or not isinstance(branches, (list, tuple)):
        raise Invalid(f'key: "{key}" union validation requires non-empty any_of sequence')
    ok_ex, out_ex = _match_exact_union_branch(val, key, branches)
    if ok_ex:
        return out_ex
    for bspec in branches:
        ok, out = _try_union_branch(val, key, bspec, False)
        if ok:
            return out
    top_cast = bool(item.get('cast'))
    for bspec in branches:
        if top_cast or (isinstance(bspec, dict) and bspec.get('cast')):
            ok, out = _try_union_branch(val, key, bspec, True)
            if ok:
                return out
    raise Invalid(f'key: "{key}" contains invalid item "{val}": does not match any union type')


def union_validation(val, key=None, any_of=None, cast=None, *args, **kwargs):
    return union_item_validation(val, key, {'any_of': any_of, 'cast': cast})


item_validations = {
    int_validation: int_item_validation,
    str_validation: str_item_validation,
    float_validation: float_item_validation,
    uuid_validation: uuid_item_validation,
    list_validation: list_item_validation,
    dict_validation: dict_item_validation,
    bool_validation: bool_item_validation,
    bytes_validation: bytes_item_validation,
    decimal_validation: decimal_item_validation,
    datetime_validation: datetime_item_validation,
    date_validation: date_item_validation,
    time_validation: time_item_validation,
    timedelta_validation: timedelta_item_validation,
    enum_validation: enum_item_validation,
    set_validation: set_item_validation,
    frozenset_validation: frozenset_item_validation,
    tuple_validation: tuple_item_validation,
    union_validation: union_item_validation,
    email_validation: email_item_validation,
    url_validation: url_item_validation,
    ip_validation: ip_item_validation,
    ipv4_validation: ipv4_item_validation,
    ipv6_validation: ipv6_item_validation,
    path_validation: path_item_validation,
}
for _orig, _fn in item_validations.items():
    setattr(_fn, 'takes_item', True)
    setattr(_fn, '__wrapped__', _orig)


class ValidatorDict(dict):
    def __setitem__(self, key, validation_func):
        if validation_func in item_validations:
            fn = item_validations[validation_func]
        elif getattr(validation_func, 'takes_item', False):
            fn = validation_func
        else:
            fn = lambda val, k, item, f=validation_func: f(key=k, val=val, **item)  # noqa: E731
            setattr(fn, 'takes_item', True)
            setattr(fn, '__wrapped__', validation_func)
        super().__setitem__(key, fn)

    def update(self, *args, **kwargs):
        for key, validation_func in dict(*args, **kwargs).items():
            self[key] = validation_func


types = ValidatorDict()
types.update({
    'int': int_validation,
    'str': str_validation,
    'float': float_validation,
    'uuid': uuid_validation,
    'list': list_validation,
    'list_dicts': list_validation,
    'dict': dict_validation,
    'aso_array': dict_validation,
    'bool': bool_validation,
    'bytes': bytes_validation,
    'decimal': decimal_validation,
    'datetime': datetime_validation,
    'date': date_validation,
    'time': time_validation,
    'timedelta': timedelta_validation,
    'enum': enum_validation,
    'set': set_validation,
    'frozenset': frozenset_validation,
    'tuple': tuple_validation,
    'union': union_validation,
    'email': email_validation,
    'url': url_validation,
    'ip': ip_validation,
    'ipv4': ipv4_validation,
    'ipv6': ipv6_validation,
    'path': path_validation,
})
