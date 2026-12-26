import dataclasses
from datetime import date, datetime, time, timezone
import enum
import math
import re
from typing import Any, Dict, List, Literal, Optional, Tuple, Union, get_args, get_origin
from uuid import UUID

from ..exceptions import Invalid
from ..validations import types as _maat_types
from .classes import _NONE_TYPE, _UNION_ORIGINS, _FactorySentinel, _copy_tree, _is_nested_class, _resolve_ref

_TRUE_STRINGS = {'true', '1', 'yes', 'on', 't', 'y'}
_FALSE_STRINGS = {'false', '0', 'no', 'off', 'f', 'n'}
_LIST_ORIGINS = (list, tuple, set, frozenset)
_WATERSHED = 20_000_000_000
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


def _format_expected(items: Tuple[Any, ...]) -> str:
    parts = [repr(x) for x in items]
    if len(parts) == 1:
        return parts[0]
    return ', '.join(parts[:-1]) + ' or ' + parts[-1]


def _check_literal_values(val: Any, raw_val: Any, choices: Tuple[Any, ...], err_type: str = 'literal_error') -> None:
    if any(val == c and type(val) is type(c) for c in choices):
        return
    exp = _format_expected(choices)
    raise _PydFieldError(err_type, f'Input should be {exp}', raw_val, {'expected': exp})


def _check_num_bounds(
    num: Union[int, float],
    raw_val: Any,
    ge: Optional[Union[int, float]] = None,
    gt: Optional[Union[int, float]] = None,
    le: Optional[Union[int, float]] = None,
    lt: Optional[Union[int, float]] = None,
    multiple_of: Optional[Union[int, float]] = None,
) -> None:
    if ge is not None and num < ge:
        raise _PydFieldError('greater_than_equal', f'Input should be greater than or equal to {ge}', raw_val, {'ge': ge})
    if gt is not None and num <= gt:
        raise _PydFieldError('greater_than', f'Input should be greater than {gt}', raw_val, {'gt': gt})
    if le is not None and num > le:
        raise _PydFieldError('less_than_equal', f'Input should be less than or equal to {le}', raw_val, {'le': le})
    if lt is not None and num >= lt:
        raise _PydFieldError('less_than', f'Input should be less than {lt}', raw_val, {'lt': lt})
    if multiple_of is not None and (num % multiple_of) != 0:
        raise _PydFieldError('multiple_of', f'Input should be a multiple of {multiple_of}', raw_val, {'multiple_of': multiple_of})


def _coerce_str_input(val: Any, strict: bool, coerce_numbers: bool) -> str:
    if isinstance(val, str):
        return val
    if not strict:
        if isinstance(val, (bytes, bytearray)):
            try:
                return bytes(val).decode('utf-8')
            except UnicodeDecodeError as exc:
                raise _PydFieldError('string_unicode', 'Input should be a valid string, unable to parse raw data as a unicode string', val) from exc
        if coerce_numbers and type(val) in (int, float) and not (type(val) is float and (math.isnan(val) or math.isinf(val))):
            return str(val)
    raise _PydFieldError('string_type', 'Input should be a valid string', val)


def _pyd_str(
    val: Any,
    key: Any = None,
    strict: bool = False,
    strip_ws: bool = False,
    coerce_numbers_to_str: bool = False,
    min_length: Optional[int] = None,
    max_length: Optional[int] = None,
    regex: Optional[str] = None,
    choices: Optional[Tuple[Any, ...]] = None,
    **kw: Any,
) -> str:
    s = _coerce_str_input(val, strict, coerce_numbers_to_str)
    if strip_ws:
        s = s.strip()
    if min_length is not None and len(s) < min_length:
        raise _PydFieldError('string_too_short', f'String should have at least {min_length} characters', val, {'min_length': min_length})
    if max_length is not None and len(s) > max_length:
        raise _PydFieldError('string_too_long', f'String should have at most {max_length} characters', val, {'max_length': max_length})
    if regex is not None and not re.search(regex, s):
        raise _PydFieldError('string_pattern_mismatch', f"String should match pattern '{regex}'", val, {'pattern': regex})
    if choices is not None:
        _check_literal_values(s, val, tuple(choices))
    return s


def _pyd_bytes(
    val: Any,
    key: Any = None,
    strict: bool = False,
    min_length: Optional[int] = None,
    max_length: Optional[int] = None,
    **kw: Any,
) -> bytes:
    if isinstance(val, bytes):
        b = val
    elif isinstance(val, bytearray):
        b = bytes(val)
    elif not strict and isinstance(val, str):
        b = val.encode('utf-8')
    else:
        raise _PydFieldError('bytes_type', 'Input should be a valid bytes', val)
    if min_length is not None and len(b) < min_length:
        raise _PydFieldError('bytes_too_short', f'Data should have at least {min_length} bytes', val, {'min_length': min_length})
    if max_length is not None and len(b) > max_length:
        raise _PydFieldError('bytes_too_long', f'Data should have at most {max_length} bytes', val, {'max_length': max_length})
    return b


def _coerce_int(val: Any, strict: bool) -> int:
    if type(val) is int:
        return val
    if strict:
        raise _PydFieldError('int_type', 'Input should be a valid integer', val)
    if isinstance(val, bool):
        return int(val)
    if isinstance(val, float):
        if math.isnan(val) or math.isinf(val):
            raise _PydFieldError('finite_number', 'Input should be a finite number', val)
        if not val.is_integer():
            raise _PydFieldError('int_from_float', 'Input should be a valid integer, got a number with a fractional part', val)
        return int(val)
    if isinstance(val, (str, bytes, bytearray)):
        try:
            return int(val)
        except ValueError as exc:
            raise _PydFieldError('int_parsing', 'Input should be a valid integer, unable to parse string as an integer', val) from exc
    raise _PydFieldError('int_type', 'Input should be a valid integer', val)


def _pyd_int(
    val: Any,
    key: Any = None,
    strict: bool = False,
    min_amount: Optional[Union[int, float]] = None,
    max_amount: Optional[Union[int, float]] = None,
    gt: Optional[Union[int, float]] = None,
    lt: Optional[Union[int, float]] = None,
    multiple_of: Optional[Union[int, float]] = None,
    choices: Optional[Tuple[Any, ...]] = None,
    **kw: Any,
) -> int:
    num = _coerce_int(val, strict)
    _check_num_bounds(num, val, min_amount, gt, max_amount, lt, multiple_of)
    if choices is not None:
        _check_literal_values(num, val, tuple(choices))
    return num


def _coerce_float(val: Any, strict: bool) -> float:
    if type(val) is float:
        return val
    if type(val) is int:
        return float(val)
    if strict:
        raise _PydFieldError('float_type', 'Input should be a valid number', val)
    if isinstance(val, bool):
        return float(val)
    if isinstance(val, (str, bytes, bytearray)):
        try:
            return float(val)
        except ValueError as exc:
            raise _PydFieldError('float_parsing', 'Input should be a valid number, unable to parse string as a number', val) from exc
    raise _PydFieldError('float_type', 'Input should be a valid number', val)


def _pyd_float(
    val: Any,
    key: Any = None,
    strict: bool = False,
    allow_inf_nan: bool = True,
    min_amount: Optional[Union[int, float]] = None,
    max_amount: Optional[Union[int, float]] = None,
    gt: Optional[Union[int, float]] = None,
    lt: Optional[Union[int, float]] = None,
    multiple_of: Optional[Union[int, float]] = None,
    **kw: Any,
) -> float:
    num = _coerce_float(val, strict)
    if not allow_inf_nan and (math.isnan(num) or math.isinf(num)):
        raise _PydFieldError('finite_number', 'Input should be a finite number', val)
    _check_num_bounds(num, val, min_amount, gt, max_amount, lt, multiple_of)
    return num


def _pyd_bool(val: Any, key: Any = None, strict: bool = False, **kw: Any) -> bool:
    if isinstance(val, bool):
        return val
    if strict:
        raise _PydFieldError('bool_type', 'Input should be a valid boolean', val)
    if type(val) is int or type(val) is float:
        if val == 1:
            return True
        if val == 0:
            return False
        raise _PydFieldError('bool_parsing', 'Input should be a valid boolean, unable to interpret input', val)
    if isinstance(val, (str, bytes, bytearray)):
        s = (bytes(val).decode('utf-8', 'ignore') if not isinstance(val, str) else val).strip().lower()
        if s in _TRUE_STRINGS:
            return True
        if s in _FALSE_STRINGS:
            return False
        raise _PydFieldError('bool_parsing', 'Input should be a valid boolean, unable to interpret input', val)
    raise _PydFieldError('bool_type', 'Input should be a valid boolean', val)


def _pyd_uuid(val: Any, key: Any = None, strict: bool = False, **kw: Any) -> UUID:
    if isinstance(val, UUID):
        return val
    if strict or not isinstance(val, (str, bytes)):
        raise _PydFieldError('uuid_type', 'UUID input should be a string, bytes or UUID object', val)
    s = val.decode('utf-8', 'replace') if isinstance(val, bytes) else val
    try:
        return UUID(s)
    except ValueError as exc:
        raise _PydFieldError('uuid_parsing', f'Input should be a valid UUID, {exc}', val, {'error': str(exc)}) from exc


def _normalize_iso_tz(raw: Union[str, bytes]) -> str:
    s = raw.decode('utf-8', 'replace') if isinstance(raw, bytes) else raw
    return (s[:-1] + '+00:00') if s.endswith(('Z', 'z')) else s


def _epoch_to_utc_datetime(num: Union[int, float], err_type: str, label: str, raw_val: Any) -> datetime:
    if isinstance(num, float) and (math.isnan(num) or math.isinf(num)):
        raise _PydFieldError(err_type, f'Input should be a valid {label}', raw_val)
    sec = (num / 1000.0) if abs(num) > _WATERSHED else float(num)
    try:
        return datetime.fromtimestamp(sec, tz=timezone.utc)
    except (OverflowError, OSError, ValueError) as exc:
        raise _PydFieldError(err_type, f'Input should be a valid {label}, {exc}', raw_val) from exc


def _parse_datetime_str(raw: Union[str, bytes], orig_val: Any) -> datetime:
    norm = _normalize_iso_tz(raw)
    try:
        return datetime.fromisoformat(norm)
    except ValueError as iso_exc:
        try:
            num = float(norm)
        except ValueError:
            raise _PydFieldError('datetime_from_date_parsing', f'Input should be a valid datetime or date, {iso_exc}', orig_val, {'error': str(iso_exc)}) from iso_exc
        return _epoch_to_utc_datetime(num, 'datetime_parsing', 'datetime', orig_val)


def _pyd_datetime(val: Any, key: Any = None, strict: bool = False, **kw: Any) -> datetime:
    if isinstance(val, datetime):
        return val
    if not strict:
        if type(val) is date:
            return datetime(val.year, val.month, val.day)
        if type(val) in (int, float):
            return _epoch_to_utc_datetime(val, 'datetime_parsing', 'datetime', val)
        if isinstance(val, (str, bytes)):
            return _parse_datetime_str(val, val)
    raise _PydFieldError('datetime_type', 'Input should be a valid datetime', val)


def _exact_midnight_date(dt: datetime, raw_val: Any) -> date:
    if dt.hour == 0 and dt.minute == 0 and dt.second == 0 and dt.microsecond == 0:
        return dt.date()
    raise _PydFieldError('date_from_datetime_inexact', 'Datetimes provided to dates should have zero time - e.g. be exact dates', raw_val)


def _pyd_date(val: Any, key: Any = None, strict: bool = False, **kw: Any) -> date:
    if type(val) is date:
        return val
    if not strict:
        if isinstance(val, datetime):
            return _exact_midnight_date(val, val)
        if type(val) in (int, float):
            return _exact_midnight_date(_epoch_to_utc_datetime(val, 'date_parsing', 'date or datetime', val), val)
        if isinstance(val, (str, bytes)):
            try:
                return date.fromisoformat(_normalize_iso_tz(val))
            except ValueError as exc:
                raise _PydFieldError('date_from_datetime_parsing', f'Input should be a valid date or datetime, {exc}', val, {'error': str(exc)}) from exc
    raise _PydFieldError('date_type', 'Input should be a valid date', val)


def _pyd_time(val: Any, key: Any = None, strict: bool = False, **kw: Any) -> time:
    if isinstance(val, time):
        return val
    if not strict and isinstance(val, (str, bytes)):
        try:
            return time.fromisoformat(_normalize_iso_tz(val))
        except ValueError as exc:
            raise _PydFieldError('time_parsing', f'Input should be a valid time, {exc}', val, {'error': str(exc)}) from exc
    raise _PydFieldError('time_type', 'Input should be a valid time', val)


def _pyd_literal(val: Any, key: Any = None, choices: Tuple[Any, ...] = (), **kw: Any) -> Any:
    _check_literal_values(val, val, choices, 'literal_error')
    return val


def _pyd_enum(val: Any, key: Any = None, enum_cls: Any = None, strict: bool = False, **kw: Any) -> Any:
    if isinstance(val, enum_cls):
        return val
    if not strict:
        try:
            return enum_cls(val)
        except ValueError:
            pass
    choices = tuple(m.value for m in enum_cls)
    exp = _format_expected(choices)
    raise _PydFieldError('enum', f'Input should be {exp}', val, {'expected': exp})


def _pyd_any(val: Any, key: Any = None, **kw: Any) -> Any:
    return val


def _eval_item_spec(val: Any, item_spec: Dict[str, Any], strict_override: Optional[bool] = None) -> Any:
    if val is None and item_spec.get('nullable'):
        return None
    sub_pa = item_spec.get('sub_pa')
    if sub_pa is not None:
        return sub_pa._validate_raw_for_container(val, strict=strict_override)
    fn = _maat_types[item_spec['type']]
    if strict_override is not None:
        call_spec = {**item_spec, 'strict': strict_override}
        return fn(val=val, **call_spec)
    return fn(val=val, **item_spec)


def _pyd_union(
    val: Any,
    key: Any = None,
    strict: bool = False,
    branches: Tuple[Dict[str, Any], ...] = (),
    **kw: Any,
) -> Any:
    first_err: Optional[_PydFieldError] = None
    for b_spec in branches:
        try:
            return _eval_item_spec(val, b_spec, strict_override=True)
        except _PydFieldError as exc:
            if first_err is None:
                first_err = exc
    if not strict:
        first_err = None
        for b_spec in branches:
            try:
                return _eval_item_spec(val, b_spec, strict_override=False)
            except _PydFieldError as exc:
                if first_err is None:
                    first_err = exc
    raise first_err if first_err is not None else _PydFieldError('union_error', 'Invalid union input', val)


def _pyd_pos_tuple(
    val: Any,
    key: Any = None,
    strict: bool = False,
    pos_specs: Tuple[Dict[str, Any], ...] = (),
    **kw: Any,
) -> Tuple[Any, ...]:
    ok_types = (tuple,) if strict else _LIST_ORIGINS
    if not isinstance(val, ok_types):
        raise _PydFieldError('tuple_type', 'Input should be a valid tuple', val)
    seq = list(val)
    exp_n = len(pos_specs)
    if len(seq) < exp_n:
        raise _PydFieldError('missing', 'Field required', val, None, (len(seq),))
    if len(seq) > exp_n:
        raise _PydFieldError('too_long', f'Tuple should have at most {exp_n} items after validation, not {len(seq)}', val, {'field_type': 'Tuple', 'max_length': exp_n, 'actual_length': len(seq)})
    out = []
    for idx, (elem, espec) in enumerate(zip(seq, pos_specs)):
        try:
            out.append(_eval_item_spec(elem, espec, strict_override=strict if strict else None))
        except _PydFieldError as exc:
            raise _PydFieldError(exc.err_type, exc.err_msg, exc.input_val, exc.ctx, (idx, *exc.sub_loc)) from exc
    return tuple(out)


def _pyd_list_box(
    val: Any,
    key: Any = None,
    strict: bool = False,
    container_kind: str = 'list',
    min_amount: Optional[int] = None,
    max_amount: Optional[int] = None,
    item_spec: Optional[Dict[str, Any]] = None,
    **kw: Any,
) -> Any:
    exact_tp = set if container_kind == 'set' else (tuple if container_kind == 'tuple' else list)
    ok_types = (exact_tp,) if strict else _LIST_ORIGINS
    if not isinstance(val, ok_types):
        err_tp = 'set_type' if container_kind == 'set' else ('tuple_type' if container_kind == 'tuple' else 'list_type')
        label = 'set' if container_kind == 'set' else ('tuple' if container_kind == 'tuple' else 'list')
        raise _PydFieldError(err_tp, f'Input should be a valid {label}', val)
    items = list(val) if item_spec is None else []
    if item_spec is not None:
        child_strict = True if strict else None
        for idx, elem in enumerate(val):
            try:
                items.append(_eval_item_spec(elem, item_spec, strict_override=child_strict))
            except _PydFieldError as exc:
                raise _PydFieldError(exc.err_type, exc.err_msg, exc.input_val, exc.ctx, (idx, *exc.sub_loc)) from exc
    out_seq: Any = set(items) if container_kind == 'set' else (tuple(items) if container_kind == 'tuple' else items)
    n = len(out_seq)
    field_label = 'Set' if container_kind == 'set' else ('Tuple' if container_kind == 'tuple' else 'List')
    if min_amount is not None and n < min_amount:
        raise _PydFieldError('too_short', f'{field_label} should have at least {min_amount} items after validation, not {n}', val, {'field_type': field_label, 'min_length': min_amount, 'actual_length': n})
    if max_amount is not None and n > max_amount:
        raise _PydFieldError('too_long', f'{field_label} should have at most {max_amount} items after validation, not {n}', val, {'field_type': field_label, 'max_length': max_amount, 'actual_length': n})
    return out_seq


def _pyd_dict_box(
    val: Any,
    key: Any = None,
    strict: bool = False,
    min_amount: Optional[int] = None,
    max_amount: Optional[int] = None,
    key_spec: Optional[Dict[str, Any]] = None,
    val_spec: Optional[Dict[str, Any]] = None,
    **kw: Any,
) -> Dict[Any, Any]:
    if not isinstance(val, dict):
        raise _PydFieldError('dict_type', 'Input should be a valid dictionary', val)
    n = len(val)
    if min_amount is not None and n < min_amount:
        raise _PydFieldError('too_short', f'Dict should have at least {min_amount} items after validation, not {n}', val, {'field_type': 'Dict', 'min_length': min_amount, 'actual_length': n})
    if max_amount is not None and n > max_amount:
        raise _PydFieldError('too_long', f'Dict should have at most {max_amount} items after validation, not {n}', val, {'field_type': 'Dict', 'max_length': max_amount, 'actual_length': n})
    if key_spec is None and val_spec is None:
        return dict(val)
    child_strict = True if strict else None
    out: Dict[Any, Any] = {}
    for k, v in val.items():
        try:
            ck = _eval_item_spec(k, key_spec, strict_override=child_strict) if key_spec is not None else k
        except _PydFieldError as exc:
            raise _PydFieldError(exc.err_type, exc.err_msg, exc.input_val, exc.ctx, (k, '[key]', *exc.sub_loc)) from exc
        try:
            cv = _eval_item_spec(v, val_spec, strict_override=child_strict) if val_spec is not None else v
        except _PydFieldError as exc:
            raise _PydFieldError(exc.err_type, exc.err_msg, exc.input_val, exc.ctx, (k, *exc.sub_loc)) from exc
        out[ck] = cv
    return out


_maat_types.update({
    '__pyd_str__': _pyd_str,
    '__pyd_bytes__': _pyd_bytes,
    '__pyd_int__': _pyd_int,
    '__pyd_float__': _pyd_float,
    '__pyd_bool__': _pyd_bool,
    '__pyd_uuid__': _pyd_uuid,
    '__pyd_datetime__': _pyd_datetime,
    '__pyd_date__': _pyd_date,
    '__pyd_time__': _pyd_time,
    '__pyd_literal__': _pyd_literal,
    '__pyd_enum__': _pyd_enum,
    '__pyd_any__': _pyd_any,
    '__pyd_union__': _pyd_union,
    '__pyd_pos_tuple__': _pyd_pos_tuple,
    '__pyd_list__': _pyd_list_box,
    '__pyd_dict__': _pyd_dict_box,
})

_DIRECT_TYPE_MAP = {
    str: '__pyd_str__',
    bytes: '__pyd_bytes__',
    int: '__pyd_int__',
    float: '__pyd_float__',
    bool: '__pyd_bool__',
    UUID: '__pyd_uuid__',
    datetime: '__pyd_datetime__',
    date: '__pyd_date__',
    time: '__pyd_time__',
    Any: '__pyd_any__',
    object: '__pyd_any__',
}


def _unwrap_pyd_annotated(tp: Any, module_name: str, frames_box: List[Any]) -> Tuple[Any, List[Dict[str, Any]], List[Dict[str, Any]]]:
    tp = _resolve_ref(tp, module_name, frames_box)
    c_metas: List[Dict[str, Any]] = []
    p_metas: List[Dict[str, Any]] = []
    while getattr(tp, '__metadata__', None) is not None and getattr(tp, '__origin__', None) is not None:
        for meta in tp.__metadata__:
            if isinstance(meta, dict):
                c_metas.append(dict(meta))
            elif isinstance(meta, dataclasses.Field) and meta.metadata:
                pc = meta.metadata.get('pyd_constraints')
                pm = meta.metadata.get('pydantic')
                if isinstance(pc, dict) and pc:
                    c_metas.append(dict(pc))
                if isinstance(pm, dict) and pm:
                    p_metas.append(dict(pm))
        args = get_args(tp)
        tp = _resolve_ref(args[0] if args else tp.__origin__, module_name, frames_box)
    return tp, c_metas, p_metas


def _apply_constraint_meta(spec: Dict[str, Any], meta: Dict[str, Any]) -> None:
    tp = spec.get('type')
    for k, v in meta.items():
        if k in ('min_length', 'max_length') and tp in ('__pyd_list__', '__pyd_dict__'):
            spec['min_amount' if k == 'min_length' else 'max_amount'] = v
        elif k == 'pattern':
            spec['regex'] = v
        elif k == 'ge':
            spec['min_amount'] = v
        elif k == 'le':
            spec['max_amount'] = v
        else:
            spec[k] = v


def _compile_pyd_type(
    tp: Any,
    module_name: str,
    frames_box: List[Any],
    cfg: Dict[str, Any],
    adapter_factory: Any,
) -> Tuple[Dict[str, Any], Optional[Any], Dict[str, Any]]:
    tp, c_metas, p_metas = _unwrap_pyd_annotated(tp, module_name, frames_box)
    spec, sub_pa = _compile_pyd_core(tp, module_name, frames_box, cfg, adapter_factory)
    for meta in c_metas:
        _apply_constraint_meta(spec, meta)
    merged_p: Dict[str, Any] = {}
    for pm in p_metas:
        merged_p.update(pm)
    return spec, sub_pa, merged_p


def _compile_pyd_union(
    raw_args: Tuple[Any, ...],
    module_name: str,
    frames_box: List[Any],
    cfg: Dict[str, Any],
    adapter_factory: Any,
) -> Tuple[Dict[str, Any], Optional[Any]]:
    non_none = [a for a in raw_args if a is not _NONE_TYPE]
    has_none = len(non_none) < len(raw_args)
    if len(non_none) == 1:
        spec, sub_pa, _ = _compile_pyd_type(non_none[0], module_name, frames_box, cfg, adapter_factory)
        if has_none:
            spec['nullable'] = True
        return spec, sub_pa
    branches = []
    for arg in non_none:
        bspec, bpa, _ = _compile_pyd_type(arg, module_name, frames_box, cfg, adapter_factory)
        if bpa is not None:
            bspec['sub_pa'] = bpa
        branches.append(bspec)
    out_spec: Dict[str, Any] = {'type': '__pyd_union__', 'strict': bool(cfg['strict']), 'branches': tuple(branches)}
    if has_none:
        out_spec['nullable'] = True
    return out_spec, None


def _compile_pyd_tuple(
    args: Tuple[Any, ...],
    module_name: str,
    frames_box: List[Any],
    cfg: Dict[str, Any],
    adapter_factory: Any,
) -> Tuple[Dict[str, Any], Optional[Any]]:
    strict_def = bool(cfg['strict'])
    if not args or (len(args) == 2 and args[1] is Ellipsis):
        spec: Dict[str, Any] = {'type': '__pyd_list__', 'strict': strict_def, 'container_kind': 'tuple'}
        if args and args[0] is not Any:
            espec, epa, _ = _compile_pyd_type(args[0], module_name, frames_box, cfg, adapter_factory)
            if epa is not None:
                espec['sub_pa'] = epa
            spec['item_spec'] = espec
        return spec, None
    pos_args = () if args == ((),) else args
    pos_specs = []
    for a in pos_args:
        ps, ppa, _ = _compile_pyd_type(a, module_name, frames_box, cfg, adapter_factory)
        if ppa is not None:
            ps['sub_pa'] = ppa
        pos_specs.append(ps)
    return {'type': '__pyd_pos_tuple__', 'strict': strict_def, 'pos_specs': tuple(pos_specs)}, None


def _compile_pyd_container(
    origin: Any,
    args: Tuple[Any, ...],
    module_name: str,
    frames_box: List[Any],
    cfg: Dict[str, Any],
    adapter_factory: Any,
) -> Tuple[Dict[str, Any], Optional[Any]]:
    if origin is tuple:
        return _compile_pyd_tuple(args, module_name, frames_box, cfg, adapter_factory)
    strict_def = bool(cfg['strict'])
    if origin in (list, set):
        kind = 'set' if origin is set else 'list'
        spec: Dict[str, Any] = {'type': '__pyd_list__', 'strict': strict_def, 'container_kind': kind}
        if args and not isinstance(args[0], type(Any)) and args[0] is not Any:
            elem_spec, elem_pa, _ = _compile_pyd_type(args[0], module_name, frames_box, cfg, adapter_factory)
            if elem_pa is not None:
                elem_spec['sub_pa'] = elem_pa
            spec['item_spec'] = elem_spec
        return spec, None
    spec = {'type': '__pyd_dict__', 'strict': strict_def}
    if len(args) == 2:
        if args[0] is not Any:
            k_spec, _, _ = _compile_pyd_type(args[0], module_name, frames_box, cfg, adapter_factory)
            spec['key_spec'] = k_spec
        if args[1] is not Any:
            v_spec, v_pa, _ = _compile_pyd_type(args[1], module_name, frames_box, cfg, adapter_factory)
            if v_pa is not None:
                v_spec['sub_pa'] = v_pa
            spec['val_spec'] = v_spec
    return spec, None


def _compile_pyd_special(
    tp: Any,
    origin: Any,
    module_name: str,
    frames_box: List[Any],
    cfg: Dict[str, Any],
    adapter_factory: Any,
) -> Optional[Tuple[Dict[str, Any], Optional[Any]]]:
    if origin is Literal:
        return {'type': '__pyd_literal__', 'choices': tuple(get_args(tp))}, None
    if origin in _UNION_ORIGINS:
        return _compile_pyd_union(get_args(tp), module_name, frames_box, cfg, adapter_factory)
    if origin in (list, set, tuple, dict):
        return _compile_pyd_container(origin, get_args(tp), module_name, frames_box, cfg, adapter_factory)
    if tp in (list, set, tuple, dict):
        return _compile_pyd_container(tp, (), module_name, frames_box, cfg, adapter_factory)
    return None


def _compile_pyd_core(
    tp: Any,
    module_name: str,
    frames_box: List[Any],
    cfg: Dict[str, Any],
    adapter_factory: Any,
) -> Tuple[Dict[str, Any], Optional[Any]]:
    if isinstance(tp, str) and tp in _maat_types:
        return {'type': tp}, None
    special = _compile_pyd_special(tp, get_origin(tp), module_name, frames_box, cfg, adapter_factory)
    if special is not None:
        return special
    strict_def = bool(cfg['strict'])
    if tp in _DIRECT_TYPE_MAP:
        spec: Dict[str, Any] = {'type': _DIRECT_TYPE_MAP[tp], 'strict': strict_def}
        if tp is str:
            if cfg.get('str_strip_whitespace'):
                spec['strip_ws'] = True
            if cfg.get('coerce_numbers_to_str'):
                spec['coerce_numbers_to_str'] = True
        return spec, None
    if isinstance(tp, type) and issubclass(tp, enum.Enum):
        return {'type': '__pyd_enum__', 'enum_cls': tp, 'strict': strict_def}, None
    if isinstance(tp, type) and tp.__name__ in _maat_types:
        return {'type': tp.__name__}, None
    if _is_nested_class(tp):
        sub_pa = adapter_factory(tp)
        return {'type': 'dict', 'nested': sub_pa._counter_dict}, sub_pa
    raise TypeError(f'Unsupported field annotation: {tp!r}')


def _literal_json_schema(choices: Tuple[Any, ...]) -> Dict[str, Any]:
    out: Dict[str, Any] = {'enum': [c.value if isinstance(c, enum.Enum) else c for c in choices]}
    types_seen = {type(c) for c in choices}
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
    if tp in ('__pyd_int__', '__pyd_float__'):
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


def _container_or_union_json_prop(spec: Dict[str, Any], by_alias: bool, strict_tool: bool) -> Optional[Dict[str, Any]]:
    tp = spec['type']
    if tp == '__pyd_union__':
        return {'anyOf': [_spec_to_json_schema(b, b.get('sub_pa'), None, by_alias, strict_tool) for b in spec['branches']]}
    if tp == '__pyd_pos_tuple__':
        items = [_spec_to_json_schema(ps, ps.get('sub_pa'), None, by_alias, strict_tool) for ps in spec['pos_specs']]
        return {'type': 'array', 'prefixItems': items, 'minItems': len(items), 'maxItems': len(items)}
    if tp == '__pyd_list__':
        prop: Dict[str, Any] = {'type': 'array'}
        if spec.get('container_kind') == 'set':
            prop['uniqueItems'] = True
        if 'item_spec' in spec:
            ispec = spec['item_spec']
            prop['items'] = _spec_to_json_schema(ispec, ispec.get('sub_pa'), None, by_alias, strict_tool)
        return prop
    if tp == '__pyd_dict__':
        prop = {'type': 'object'}
        if 'val_spec' in spec:
            vspec = spec['val_spec']
            prop['additionalProperties'] = _spec_to_json_schema(vspec, vspec.get('sub_pa'), None, by_alias, strict_tool)
        return prop
    return None


def _base_json_prop(
    spec: Dict[str, Any],
    sub_pa: Optional[Any],
    by_alias: bool,
    strict_tool: bool,
) -> Dict[str, Any]:
    if sub_pa is not None:
        return sub_pa.json_schema(by_alias=by_alias, _strict_tool=strict_tool)
    tp = spec['type']
    if tp == '__pyd_literal__':
        return _literal_json_schema(tuple(spec['choices']))
    if tp == '__pyd_enum__':
        return _literal_json_schema(tuple(m.value for m in spec['enum_cls']))
    compound = _container_or_union_json_prop(spec, by_alias, strict_tool)
    if compound is not None:
        return compound
    return dict(_SCALAR_JSON_TYPES.get(tp, {'type': 'string'}))


def _spec_to_json_schema(
    spec: Dict[str, Any],
    sub_pa: Optional[Any] = None,
    extra_meta: Optional[Dict[str, Any]] = None,
    by_alias: bool = True,
    strict_tool: bool = False,
) -> Dict[str, Any]:
    prop = _base_json_prop(spec, sub_pa, by_alias, strict_tool)
    _apply_schema_bounds(spec, prop)
    if spec.get('nullable'):
        if 'anyOf' in prop:
            prop = {'anyOf': [*prop['anyOf'], {'type': 'null'}]}
        else:
            prop = {'anyOf': [prop, {'type': 'null'}]}
    if 'default' in spec:
        dv = spec['default']
        raw_def = dv.factory() if isinstance(dv, _FactorySentinel) else _copy_tree(dv)
        prop['default'] = raw_def.value if isinstance(raw_def, enum.Enum) else raw_def
    if extra_meta:
        for mk in ('title', 'description', 'examples'):
            if mk in extra_meta:
                prop[mk] = extra_meta[mk]
    return prop
