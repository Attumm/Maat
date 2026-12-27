from datetime import date, datetime, time, timedelta, timezone
import decimal
import enum
import math
import re
from typing import Any, Callable, Dict, Optional, Set, Tuple, Union
from uuid import UUID

from ..exceptions import Invalid
from .classes import _FactorySentinel

_WATERSHED = 20_000_000_000
_ISO_DATE_RE = re.compile(r'^(\d{4})-(\d{2})-(\d{2})\Z')
_ISO_TIME_RE = re.compile(
    r'^(\d{2}):(\d{2})(?::(\d{2})(?:\.(\d+))?)?(?:([Zz])|([+-])(\d{2}):?(\d{2}))?\Z'
)
_ISO_DT_RE = re.compile(
    r'^(\d{4})-(\d{2})-(\d{2})'
    r'(?:[Tt_ ](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d+))?)?(?:([Zz])|([+-])(\d{2}):?(\d{2}))?)?\Z'
)
_NUM_STR_RE = re.compile(r'^[+-]?\d+(?:\.\d+)?\Z')
_UUID_HEX_RE = re.compile(
    r'^(?:[0-9a-fA-F]{32}|'
    r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}|'
    r'\{[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\})\Z'
)
_ISO_TD_RE = re.compile(
    r'^([+-])?P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?)?\Z'
)

_SCALAR_JSON_TYPES = {
    '__pyd_str__': {'type': 'string'},
    '__pyd_bytes__': {'type': 'string', 'format': 'binary'},
    '__pyd_int__': {'type': 'integer'},
    '__pyd_float__': {'type': 'number'},
    '__pyd_bool__': {'type': 'boolean'},
    '__pyd_uuid__': {'type': 'string', 'format': 'uuid'},
    '__pyd_datetime__': {'type': 'string', 'format': 'date-time'},
    '__pyd_date__': {'type': 'string', 'format': 'date'},
    '__pyd_time__': {'type': 'string', 'format': 'time'},
    '__pyd_timedelta__': {'type': 'string', 'format': 'duration'},
    '__pyd_decimal__': {'type': 'string'},
    '__pyd_none__': {'type': 'null'},
    '__pyd_any__': {},
}


class _PydFieldError(Invalid):
    def __init__(
        self,
        err_type: str,
        msg: str,
        input_val: Any,
        ctx: Optional[Dict[str, Any]] = None,
        sub_loc: Tuple[Union[str, int], ...] = (),
    ):
        super().__init__(msg)
        self.err_type = err_type
        self.err_msg = msg
        self.input_val = input_val
        self.ctx = ctx
        self.sub_loc = sub_loc

    def to_dict(self, base_loc: Tuple[Union[str, int], ...]) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            'type': self.err_type,
            'loc': (*base_loc, *self.sub_loc),
            'msg': self.err_msg,
            'input': self.input_val,
        }
        if self.ctx is not None:
            out['ctx'] = dict(self.ctx)
        return out


class _PydMultiError(Invalid):
    def __init__(self, errors: list):
        super().__init__('multiple validation errors')
        self.errors = errors


def _decode_utf8(raw: Union[str, bytes, bytearray]) -> str:
    return raw if isinstance(raw, str) else bytes(raw).decode('utf-8', 'replace')


def _parse_tz_parts(
    z_flag: Optional[str],
    sign: Optional[str],
    hh_s: Optional[str],
    mm_s: Optional[str],
) -> Optional[timezone]:
    if z_flag:
        return timezone.utc
    if not sign:
        return None
    hh, mm = int(hh_s or '0'), int(mm_s or '0')
    if hh > 23 or mm > 59:
        raise ValueError('timezone offset out of range')
    mult = 1 if sign == '+' else -1
    return timezone(timedelta(minutes=mult * (hh * 60 + mm)))


def _parse_iso_time_only(s: str) -> Optional[time]:
    m = _ISO_TIME_RE.match(s)
    if not m:
        return None
    hh, mm, ss_s, frac, z_f, sign, tzh, tzm = m.groups()
    us = int(frac[:6].ljust(6, '0')) if frac else 0
    tz = _parse_tz_parts(z_f, sign, tzh, tzm)
    return time(int(hh), int(mm), int(ss_s or '0'), us, tzinfo=tz)


def _parse_iso_dt_only(s: str) -> Optional[datetime]:
    m = _ISO_DT_RE.match(s)
    if not m:
        return None
    yy, mo, dd, hh, mm, ss_s, frac, z_f, sign, tzh, tzm = m.groups()
    if hh is None:
        return datetime(int(yy), int(mo), int(dd))
    us = int(frac[:6].ljust(6, '0')) if frac else 0
    tz = _parse_tz_parts(z_f, sign, tzh, tzm)
    return datetime(int(yy), int(mo), int(dd), int(hh), int(mm), int(ss_s or '0'), us, tzinfo=tz)


def _num_to_float_checked(num: Union[int, float], type_err_code: str, label: str, raw_val: Any) -> float:
    try:
        fnum = float(num)
    except OverflowError as exc:
        raise _PydFieldError(type_err_code, f'Input should be a valid {label}', raw_val) from exc
    if math.isnan(fnum) or math.isinf(fnum):
        raise _PydFieldError(f'{label}_parsing', f'Input should be a valid {label}', raw_val)
    return fnum


def _epoch_to_utc_dt(
    num: Union[int, float],
    type_err_code: str,
    parse_err_code: str,
    label: str,
    raw_val: Any,
) -> datetime:
    fnum = _num_to_float_checked(num, type_err_code, label, raw_val)
    sec = (fnum / 1000.0) if abs(fnum) > _WATERSHED else fnum
    try:
        return datetime.fromtimestamp(sec, tz=timezone.utc)
    except (OverflowError, OSError, ValueError) as exc:
        raise _PydFieldError(parse_err_code, f'Input should be a valid {label}, {exc}', raw_val) from exc


def _exact_midnight_date(dt_val: datetime, raw_val: Any) -> date:
    if dt_val.hour == 0 and dt_val.minute == 0 and dt_val.second == 0 and dt_val.microsecond == 0:
        return dt_val.date()
    raise _PydFieldError(
        'date_from_datetime_inexact',
        'Datetimes provided to dates should have zero time - e.g. be exact dates',
        raw_val,
    )


def _parse_dt_text(s: str, strict: bool, orig_val: Any) -> datetime:
    try:
        parsed = _parse_iso_dt_only(s)
    except ValueError as exc:
        raise _PydFieldError('datetime_from_date_parsing', f'Input should be a valid datetime or date, {exc}', orig_val, {'error': str(exc)}) from exc
    if parsed is not None:
        return parsed
    if not strict and _NUM_STR_RE.match(s):
        num: Union[int, float] = float(s) if '.' in s else int(s)
        return _epoch_to_utc_dt(num, 'datetime_type', 'datetime_parsing', 'datetime', orig_val)
    raise _PydFieldError('datetime_from_date_parsing', 'Input should be a valid datetime or date', orig_val)


def parse_pyd_datetime(val: Any, strict: bool = False, from_json: bool = False) -> datetime:
    if isinstance(val, datetime):
        return val
    if not strict:
        if type(val) is date:
            return datetime(val.year, val.month, val.day)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            return _epoch_to_utc_dt(val, 'datetime_type', 'datetime_parsing', 'datetime', val)
    ok_text = (from_json and isinstance(val, str)) if strict else isinstance(val, (str, bytes))
    if ok_text:
        return _parse_dt_text(_decode_utf8(val), strict, val)
    raise _PydFieldError('datetime_type', 'Input should be a valid datetime', val)


def _parse_date_text(s: str, strict: bool, orig_val: Any) -> date:
    m = _ISO_DATE_RE.match(s)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError as exc:
            raise _PydFieldError('date_from_datetime_parsing', f'Input should be a valid date or datetime, {exc}', orig_val, {'error': str(exc)}) from exc
    if not strict:
        dt_val = _parse_iso_dt_only(s)
        if dt_val is not None:
            return _exact_midnight_date(dt_val, orig_val)
        if _NUM_STR_RE.match(s):
            num: Union[int, float] = float(s) if '.' in s else int(s)
            return _exact_midnight_date(_epoch_to_utc_dt(num, 'date_type', 'date_parsing', 'date', orig_val), orig_val)
    raise _PydFieldError('date_from_datetime_parsing', 'Input should be a valid date or datetime', orig_val)


def parse_pyd_date(val: Any, strict: bool = False, from_json: bool = False) -> date:
    if type(val) is date:
        return val
    if not strict:
        if isinstance(val, datetime):
            return _exact_midnight_date(val, val)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            return _exact_midnight_date(_epoch_to_utc_dt(val, 'date_type', 'date_parsing', 'date', val), val)
    ok_text = (from_json and isinstance(val, str)) if strict else isinstance(val, (str, bytes))
    if ok_text:
        return _parse_date_text(_decode_utf8(val), strict, val)
    raise _PydFieldError('date_type', 'Input should be a valid date', val)


def _seconds_to_utc_time(val: Union[int, float], raw_val: Any) -> time:
    fval = _num_to_float_checked(val, 'time_type', 'time', raw_val)
    if fval < 0 or fval >= 86400:
        raise _PydFieldError('time_parsing', 'Input should be in a valid time range', raw_val)
    total_us = int(round(fval * 1_000_000))
    hh, rem = divmod(total_us, 3_600_000_000)
    mm, rem = divmod(rem, 60_000_000)
    ss, us = divmod(rem, 1_000_000)
    return time(hh, mm, ss, us, tzinfo=timezone.utc)


def parse_pyd_time(val: Any, strict: bool = False, from_json: bool = False) -> time:
    if isinstance(val, time):
        return val
    if not strict and isinstance(val, (int, float)) and not isinstance(val, bool):
        return _seconds_to_utc_time(val, val)
    ok_text = (from_json and isinstance(val, str)) if strict else isinstance(val, (str, bytes))
    if ok_text:
        try:
            parsed = _parse_iso_time_only(_decode_utf8(val))
        except ValueError as exc:
            raise _PydFieldError('time_parsing', f'Input should be a valid time, {exc}', val, {'error': str(exc)}) from exc
        if parsed is not None:
            return parsed
        raise _PydFieldError('time_parsing', 'Input should be a valid time', val)
    raise _PydFieldError('time_type', 'Input should be a valid time', val)


def _parse_td_text(s: str, orig_val: Any) -> timedelta:
    if _NUM_STR_RE.match(s):
        return timedelta(seconds=float(s))
    m = _ISO_TD_RE.match(s)
    if m and any(m.groups()[1:]):
        sign, days, hrs, mins, secs = m.groups()
        mult = -1 if sign == '-' else 1
        total = int(days or 0) * 86400 + int(hrs or 0) * 3600 + int(mins or 0) * 60 + float(secs or 0)
        return timedelta(seconds=mult * total)
    raise _PydFieldError('time_delta_parsing', 'Input should be a valid timedelta', orig_val)


def parse_pyd_timedelta(val: Any, strict: bool = False, from_json: bool = False) -> timedelta:
    if isinstance(val, timedelta):
        return val
    if not strict and isinstance(val, (int, float)) and not isinstance(val, bool):
        fval = _num_to_float_checked(val, 'time_delta_type', 'time_delta', val)
        return timedelta(seconds=fval)
    ok_text = (from_json and isinstance(val, str)) if strict else isinstance(val, (str, bytes))
    if ok_text:
        return _parse_td_text(_decode_utf8(val), val)
    raise _PydFieldError('time_delta_type', 'Input should be a valid timedelta', val)


def parse_pyd_uuid(val: Any, strict: bool = False, from_json: bool = False) -> UUID:
    if isinstance(val, UUID):
        return val
    if not strict and isinstance(val, (bytes, bytearray)) and len(val) == 16:
        return UUID(bytes=bytes(val))
    ok_text = (from_json and isinstance(val, str)) if strict else isinstance(val, (str, bytes, bytearray))
    if ok_text:
        s = _decode_utf8(val)
        if _UUID_HEX_RE.match(s):
            return UUID(s)
        raise _PydFieldError('uuid_parsing', 'Input should be a valid UUID', val)
    raise _PydFieldError('uuid_type', 'UUID input should be a string, bytes or UUID object', val)


def _parse_decimal_text(raw: Union[str, bytes, bytearray], orig_val: Any) -> decimal.Decimal:
    try:
        d = decimal.Decimal(_decode_utf8(raw).strip())
    except decimal.InvalidOperation as exc:
        raise _PydFieldError('decimal_parsing', 'Input should be a valid decimal', orig_val) from exc
    if d.is_nan() or d.is_infinite():
        raise _PydFieldError('finite_number', 'Input should be a finite number', orig_val)
    return d


def parse_pyd_decimal(val: Any, strict: bool = False, from_json: bool = False) -> decimal.Decimal:
    if isinstance(val, decimal.Decimal):
        return val
    if (not strict) or from_json:
        if isinstance(val, int) and not isinstance(val, bool):
            return decimal.Decimal(val)
        if isinstance(val, float):
            if math.isnan(val) or math.isinf(val):
                raise _PydFieldError('finite_number', 'Input should be a finite number', val)
            return decimal.Decimal(str(val))
        if isinstance(val, (str, bytes, bytearray)):
            return _parse_decimal_text(val, val)
    raise _PydFieldError('decimal_type', 'Input should be a valid decimal', val)


def literal_json_schema(choices: Tuple[Any, ...], use_const: bool = True) -> Dict[str, Any]:
    raw_vals = [c.value if isinstance(c, enum.Enum) else c for c in choices]
    out: Dict[str, Any] = {'const': raw_vals[0]} if (use_const and len(raw_vals) == 1) else {'enum': raw_vals}
    types_seen = {type(v) for v in raw_vals}
    if types_seen == {str}:
        out['type'] = 'string'
    elif types_seen == {int}:
        out['type'] = 'integer'
    elif types_seen <= {int, float} and bool not in types_seen:
        out['type'] = 'number'
    elif types_seen == {bool}:
        out['type'] = 'boolean'
    return out


def _apply_schema_bounds(spec: Dict[str, Any], prop: Dict[str, Any]) -> None:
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
        min_k = 'minProperties' if tp == '__pyd_dict__' else 'minItems'
        max_k = 'maxProperties' if tp == '__pyd_dict__' else 'maxItems'
        if 'min_amount' in spec:
            prop[min_k] = spec['min_amount']
        if 'max_amount' in spec:
            prop[max_k] = spec['max_amount']


def _ref_sub_pa(
    sub_pa: Any,
    by_alias: bool,
    strict_tool: bool,
    defs: Dict[str, Dict[str, Any]],
    visiting: Set[str],
    json_default_normalizer: Callable[[Any], Any],
) -> Dict[str, Any]:
    name = sub_pa.cls.__name__
    if name not in defs and name not in visiting:
        visiting.add(name)
        defs[name] = sub_pa._build_object_json_schema(by_alias, strict_tool, defs, visiting, json_default_normalizer)
        visiting.discard(name)
    return {'$ref': f'#/$defs/{name}'}


def _container_json_prop(
    spec: Dict[str, Any],
    by_alias: bool,
    strict_tool: bool,
    defs: Dict[str, Dict[str, Any]],
    visiting: Set[str],
    norm_def: Callable[[Any], Any],
) -> Optional[Dict[str, Any]]:
    tp = spec['type']
    if tp == '__pyd_union__':
        return {'anyOf': [spec_to_json_schema(b, b.get('sub_pa'), None, by_alias, strict_tool, defs, visiting, norm_def) for b in spec['branches']]}
    if tp == '__pyd_pos_tuple__':
        items = [spec_to_json_schema(ps, ps.get('sub_pa'), None, by_alias, strict_tool, defs, visiting, norm_def) for ps in spec['pos_specs']]
        return {'type': 'array', 'prefixItems': items, 'minItems': len(items), 'maxItems': len(items)}
    if tp == '__pyd_list__':
        prop: Dict[str, Any] = {'type': 'array'}
        if spec.get('container_kind') in ('set', 'frozenset'):
            prop['uniqueItems'] = True
        if 'item_spec' in spec:
            ispec = spec['item_spec']
            prop['items'] = spec_to_json_schema(ispec, ispec.get('sub_pa'), None, by_alias, strict_tool, defs, visiting, norm_def)
        return prop
    if tp == '__pyd_dict__':
        prop = {'type': 'object'}
        if 'val_spec' in spec:
            vspec = spec['val_spec']
            prop['additionalProperties'] = spec_to_json_schema(vspec, vspec.get('sub_pa'), None, by_alias, strict_tool, defs, visiting, norm_def)
        return prop
    return None


def _base_json_prop(
    spec: Dict[str, Any],
    sub_pa: Optional[Any],
    by_alias: bool,
    strict_tool: bool,
    defs: Dict[str, Dict[str, Any]],
    visiting: Set[str],
    norm_def: Callable[[Any], Any],
) -> Dict[str, Any]:
    effective_sub = sub_pa or spec.get('sub_pa')
    if effective_sub is not None:
        return _ref_sub_pa(effective_sub, by_alias, strict_tool, defs, visiting, norm_def)
    tp = spec['type']
    if tp == '__pyd_literal__':
        return literal_json_schema(tuple(spec['choices']), use_const=True)
    if tp == '__pyd_enum__':
        enum_cls = spec['enum_cls']
        ename = enum_cls.__name__
        if ename not in defs:
            esch = literal_json_schema(tuple(m.value for m in enum_cls), use_const=False)
            esch['title'] = ename
            defs[ename] = esch
        return {'$ref': f'#/$defs/{ename}'}
    compound = _container_json_prop(spec, by_alias, strict_tool, defs, visiting, norm_def)
    if compound is not None:
        return compound
    return dict(_SCALAR_JSON_TYPES.get(tp, {'type': 'string'}))


def spec_to_json_schema(
    spec: Dict[str, Any],
    sub_pa: Optional[Any] = None,
    extra_meta: Optional[Dict[str, Any]] = None,
    by_alias: bool = True,
    strict_tool: bool = False,
    defs: Optional[Dict[str, Dict[str, Any]]] = None,
    visiting: Optional[Set[str]] = None,
    norm_def: Callable[[Any], Any] = lambda x: x,
    prop_name: Optional[str] = None,
) -> Dict[str, Any]:
    local_defs = defs if defs is not None else {}
    local_vis = visiting if visiting is not None else set()
    prop = _base_json_prop(spec, sub_pa, by_alias, strict_tool, local_defs, local_vis, norm_def)
    _apply_schema_bounds(spec, prop)
    if spec.get('nullable'):
        if 'anyOf' in prop:
            prop['anyOf'].append({'type': 'null'})
        else:
            prop = {'anyOf': [prop, {'type': 'null'}]}
    if 'default' in spec:
        dv = spec['default']
        raw_def = dv.factory() if isinstance(dv, _FactorySentinel) else dv
        prop['default'] = norm_def(raw_def)
    if extra_meta:
        for mk in ('title', 'description', 'examples'):
            if mk in extra_meta:
                prop[mk] = extra_meta[mk]
    if prop_name is not None and 'title' not in prop and '$ref' not in prop:
        prop['title'] = prop_name.replace('_', ' ').title()
    if defs is None and local_defs:
        prop['$defs'] = local_defs
    return prop
