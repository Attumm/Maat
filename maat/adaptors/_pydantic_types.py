import collections.abc as _cabc
import dataclasses
from datetime import date, datetime, time, timedelta
import decimal
import enum
import math
import re
from typing import Any, Dict, List, Literal, Optional, Tuple, TypeVar, Union, get_args, get_origin
from uuid import UUID

from ..exceptions import Invalid
from ..validations import types as _maat_types
from ._pydantic_iso import (
    _PydFieldError,
    _PydMultiError,
    parse_pyd_date,
    parse_pyd_datetime,
    parse_pyd_decimal,
    parse_pyd_time,
    parse_pyd_timedelta,
    parse_pyd_uuid,
    spec_to_json_schema as _spec_to_json_schema,
)
from .classes import _NONE_TYPE, _UNION_ORIGINS, _is_nested_class, _resolve_ref

_TRUE_STRINGS = {'true', '1', 'yes', 'on', 't', 'y'}
_FALSE_STRINGS = {'false', '0', 'no', 'off', 'f', 'n'}
_NON_SEQ_ITERABLES = (str, bytes, bytearray, _cabc.Mapping)
_INT_FLOAT_STR_RE = re.compile(r'^[+-]?\d+\.0+\Z')
_STRICT_INT_STR_RE = re.compile(r'^[+-]?\d+\Z')
_I64_MAX_EXCLUSIVE = 9223372036854775808.0
_I64_MIN_INCLUSIVE = -9223372036854775808.0

_SEQ_ORIGINS = (list, set, frozenset, _cabc.Sequence)
_MAP_ORIGINS = (dict, _cabc.Mapping)


def _err_to_list(exc: Invalid, prefix: Tuple[Union[str, int], ...]) -> List[Dict[str, Any]]:
    if isinstance(exc, _PydMultiError):
        return [{**e, 'loc': (*prefix, *e['loc'])} for e in exc.errors]
    return [exc.to_dict(prefix)]  # type: ignore[attr-defined]


def _format_expected(items: Tuple[Any, ...]) -> str:
    parts = [repr(x) for x in items]
    return parts[0] if len(parts) == 1 else (', '.join(parts[:-1]) + ' or ' + parts[-1])


def _match_literal_choice(val: Any, choices: Tuple[Any, ...], strict: bool) -> Tuple[bool, Any]:
    for c in choices:
        if val == c and type(val) is type(c):
            return True, c
    if not strict and isinstance(val, (int, bool)):
        ival = int(val)
        for c in choices:
            if type(c) is int and c == ival:
                return True, c
    return False, None


def _check_literal_values(
    val: Any,
    raw_val: Any,
    choices: Tuple[Any, ...],
    strict: bool = False,
    err_type: str = 'literal_error',
) -> Any:
    matched, out = _match_literal_choice(val, choices, strict)
    if matched:
        return out
    exp = _format_expected(choices)
    raise _PydFieldError(err_type, f'Input should be {exp}', raw_val, {'expected': exp})


def _is_valid_multiple(num: Union[int, float, decimal.Decimal], mult: Union[int, float]) -> bool:
    if isinstance(num, int) and isinstance(mult, int):
        return (num % mult) == 0
    d_num = num if isinstance(num, decimal.Decimal) else decimal.Decimal(str(num))
    return not (d_num.is_nan() or d_num.is_infinite()) and (d_num % decimal.Decimal(str(mult))) == 0


def _check_num_bounds(
    num: Union[int, float, decimal.Decimal],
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
    if multiple_of is not None and not _is_valid_multiple(num, multiple_of):
        raise _PydFieldError('multiple_of', f'Input should be a multiple of {multiple_of}', raw_val, {'multiple_of': multiple_of})


def _coerce_str_input(val: Any, strict: bool, coerce_numbers: bool) -> str:
    if isinstance(val, str):
        return val if type(val) is str else str(val)
    if not strict:
        if isinstance(val, (bytes, bytearray)):
            try:
                return bytes(val).decode('utf-8')
            except UnicodeDecodeError as exc:
                raise _PydFieldError('string_unicode', 'Input should be a valid string, unable to parse raw data as a unicode string', val) from exc
        if coerce_numbers and isinstance(val, (int, float)) and not isinstance(val, bool):
            if not (isinstance(val, float) and (math.isnan(val) or math.isinf(val))):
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
        _check_literal_values(s, val, tuple(choices), strict=True)
    return s


def _pyd_bytes(
    val: Any,
    key: Any = None,
    strict: bool = False,
    from_json: bool = False,
    min_length: Optional[int] = None,
    max_length: Optional[int] = None,
    **kw: Any,
) -> bytes:
    if isinstance(val, (bytes, bytearray)):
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


def _parse_int_str(val: Union[str, bytes, bytearray]) -> int:
    try:
        return int(val)
    except ValueError:
        s = (val if isinstance(val, str) else bytes(val).decode('utf-8', 'ignore')).strip()
        if _INT_FLOAT_STR_RE.match(s):
            return int(s.split('.', 1)[0])
        raise _PydFieldError('int_parsing', 'Input should be a valid integer, unable to parse string as an integer', val) from None


def _coerce_int(val: Any, strict: bool) -> int:
    if isinstance(val, int) and not isinstance(val, bool):
        return val if type(val) is int else int(val)
    if strict:
        raise _PydFieldError('int_type', 'Input should be a valid integer', val)
    if isinstance(val, bool):
        return int(val)
    if isinstance(val, float):
        if math.isnan(val) or math.isinf(val):
            raise _PydFieldError('finite_number', 'Input should be a finite number', val)
        if val >= _I64_MAX_EXCLUSIVE or val < _I64_MIN_INCLUSIVE:
            raise _PydFieldError('int_parsing_size', 'Input should be a valid integer, unable to parse a number outside 64-bit range', val)
        if not val.is_integer():
            raise _PydFieldError('int_from_float', 'Input should be a valid integer, got a number with a fractional part', val)
        return int(val)
    if isinstance(val, (str, bytes, bytearray)):
        return _parse_int_str(val)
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
        _check_literal_values(num, val, tuple(choices), strict=True)
    return num


def _int_to_float(val: int, from_json: bool) -> float:
    try:
        return float(val)
    except OverflowError as exc:
        if from_json:
            return float('inf') if val > 0 else float('-inf')
        raise _PydFieldError('float_type', 'Input should be a valid number', val) from exc


def _coerce_float(val: Any, strict: bool, from_json: bool) -> float:
    if isinstance(val, float):
        return val if type(val) is float else float(val)
    if isinstance(val, int) and not isinstance(val, bool):
        return _int_to_float(val, from_json)
    if not strict:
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
    from_json: bool = False,
    allow_inf_nan: bool = True,
    min_amount: Optional[Union[int, float]] = None,
    max_amount: Optional[Union[int, float]] = None,
    gt: Optional[Union[int, float]] = None,
    lt: Optional[Union[int, float]] = None,
    multiple_of: Optional[Union[int, float]] = None,
    **kw: Any,
) -> float:
    num = _coerce_float(val, strict, from_json)
    if not allow_inf_nan and (math.isnan(num) or math.isinf(num)):
        raise _PydFieldError('finite_number', 'Input should be a finite number', val)
    _check_num_bounds(num, val, min_amount, gt, max_amount, lt, multiple_of)
    return num


def _pyd_bool(val: Any, key: Any = None, strict: bool = False, **kw: Any) -> bool:
    if isinstance(val, bool):
        return val
    if not strict:
        if isinstance(val, (int, float)):
            if val in (0, 1):
                return bool(val)
            raise _PydFieldError('bool_parsing', 'Input should be a valid boolean, unable to interpret input', val)
        if isinstance(val, (str, bytes, bytearray)):
            s = (bytes(val).decode('utf-8', 'ignore') if not isinstance(val, str) else val).lower()
            if s in _TRUE_STRINGS:
                return True
            if s in _FALSE_STRINGS:
                return False
            raise _PydFieldError('bool_parsing', 'Input should be a valid boolean, unable to interpret input', val)
    raise _PydFieldError('bool_type', 'Input should be a valid boolean', val)


def _pyd_uuid(val: Any, key: Any = None, strict: bool = False, from_json: bool = False, **kw: Any) -> UUID:
    return parse_pyd_uuid(val, strict=strict, from_json=from_json)


def _pyd_datetime(val: Any, key: Any = None, strict: bool = False, from_json: bool = False, **kw: Any) -> datetime:
    return parse_pyd_datetime(val, strict=strict, from_json=from_json)


def _pyd_date(val: Any, key: Any = None, strict: bool = False, from_json: bool = False, **kw: Any) -> date:
    return parse_pyd_date(val, strict=strict, from_json=from_json)


def _pyd_time(val: Any, key: Any = None, strict: bool = False, from_json: bool = False, **kw: Any) -> time:
    return parse_pyd_time(val, strict=strict, from_json=from_json)


def _pyd_timedelta(val: Any, key: Any = None, strict: bool = False, from_json: bool = False, **kw: Any) -> timedelta:
    return parse_pyd_timedelta(val, strict=strict, from_json=from_json)


def _pyd_decimal(
    val: Any,
    key: Any = None,
    strict: bool = False,
    from_json: bool = False,
    min_amount: Optional[Union[int, float]] = None,
    max_amount: Optional[Union[int, float]] = None,
    gt: Optional[Union[int, float]] = None,
    lt: Optional[Union[int, float]] = None,
    multiple_of: Optional[Union[int, float]] = None,
    **kw: Any,
) -> decimal.Decimal:
    num = parse_pyd_decimal(val, strict=strict, from_json=from_json)
    _check_num_bounds(num, val, min_amount, gt, max_amount, lt, multiple_of)
    return num


def _pyd_none(val: Any, key: Any = None, **kw: Any) -> None:
    if val is None:
        return None
    raise _PydFieldError('none_required', 'Input should be None', val)


def _pyd_literal(
    val: Any,
    key: Any = None,
    choices: Tuple[Any, ...] = (),
    strict: bool = False,
    **kw: Any,
) -> Any:
    return _check_literal_values(val, val, choices, strict=strict, err_type='literal_error')


def _try_int_enum_str(enum_cls: Any, val: Any) -> Optional[Any]:
    if issubclass(enum_cls, int) and isinstance(val, (str, bytes, bytearray)):
        s = (val if isinstance(val, str) else bytes(val).decode('utf-8', 'ignore')).strip()
        if _STRICT_INT_STR_RE.match(s):
            try:
                return enum_cls(int(s))
            except ValueError:
                return None
    return None


def _pyd_enum(
    val: Any,
    key: Any = None,
    enum_cls: Any = None,
    strict: bool = False,
    from_json: bool = False,
    **kw: Any,
) -> Any:
    if isinstance(val, enum_cls):
        return val
    if (not strict) or from_json:
        try:
            return enum_cls(val)
        except ValueError:
            if not strict:
                coerced = _try_int_enum_str(enum_cls, val)
                if coerced is not None:
                    return coerced
    choices = tuple(m.value for m in enum_cls)
    exp = _format_expected(choices)
    raise _PydFieldError('enum', f'Input should be {exp}', val, {'expected': exp})


def _pyd_any(val: Any, key: Any = None, **kw: Any) -> Any:
    return val


def _pyd_model_field(
    val: Any,
    key: Any = None,
    sub_pa: Any = None,
    strict_override: Optional[bool] = None,
    from_json: bool = False,
    from_attributes: Optional[bool] = None,
    context: Any = None,
    **kw: Any,
) -> Any:
    return sub_pa._validate_raw_for_container(
        val,
        strict=strict_override,
        from_json=from_json,
        from_attributes=from_attributes,
        context=context,
    )


def _eval_item_spec(
    val: Any,
    item_spec: Dict[str, Any],
    strict_override: Optional[bool] = None,
    from_json: bool = False,
    context: Any = None,
) -> Any:
    if val is None and item_spec.get('nullable'):
        return None
    sub_pa = item_spec.get('sub_pa')
    if sub_pa is not None:
        return sub_pa._validate_raw_for_container(val, strict=strict_override, from_json=from_json, context=context)
    fn = _maat_types[item_spec['type']]
    if strict_override is not None or from_json:
        eff_strict = item_spec.get('strict', False) if strict_override is None else strict_override
        call_spec = {**item_spec, 'strict': eff_strict, 'from_json': from_json}
        return fn(val=val, **call_spec)
    return fn(val=val, **item_spec)


_EXACT_SCALAR_MATCHERS = {
    '__pyd_int__': lambda v: isinstance(v, int) and not isinstance(v, bool),
    '__pyd_float__': lambda v: isinstance(v, float),
    '__pyd_bool__': lambda v: isinstance(v, bool),
    '__pyd_str__': lambda v: isinstance(v, str),
    '__pyd_bytes__': lambda v: isinstance(v, bytes),
    '__pyd_uuid__': lambda v: isinstance(v, UUID),
    '__pyd_datetime__': lambda v: isinstance(v, datetime),
    '__pyd_date__': lambda v: type(v) is date,
    '__pyd_time__': lambda v: isinstance(v, time),
    '__pyd_timedelta__': lambda v: isinstance(v, timedelta),
    '__pyd_decimal__': lambda v: isinstance(v, decimal.Decimal),
    '__pyd_none__': lambda v: v is None,
}


def _is_exact_union_match(val: Any, b_spec: Dict[str, Any]) -> bool:
    sub_pa = b_spec.get('sub_pa')
    if sub_pa is not None:
        return isinstance(val, sub_pa.cls)
    matcher = _EXACT_SCALAR_MATCHERS.get(b_spec['type'])
    return bool(matcher and matcher(val))


def _try_union_pass(
    val: Any,
    branches: Tuple[Dict[str, Any], ...],
    strict_override: Optional[bool],
    from_json: bool,
) -> Tuple[bool, Any, List[Dict[str, Any]]]:
    errs: List[Dict[str, Any]] = []
    for b_spec in branches:
        try:
            return True, _eval_item_spec(val, b_spec, strict_override=strict_override, from_json=from_json), errs
        except (_PydFieldError, _PydMultiError) as exc:
            errs.extend(_err_to_list(exc, (b_spec.get('union_label', b_spec['type']),)))
    return False, None, errs


def _pyd_union(
    val: Any,
    key: Any = None,
    strict: bool = False,
    from_json: bool = False,
    branches: Tuple[Dict[str, Any], ...] = (),
    **kw: Any,
) -> Any:
    for b_spec in branches:
        if _is_exact_union_match(val, b_spec):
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


def _is_valid_seq_input(val: Any, exact_tp: type, strict: bool, from_json: bool) -> bool:
    if strict:
        return isinstance(val, list) if from_json else isinstance(val, exact_tp)
    return isinstance(val, _cabc.Iterable) and not isinstance(val, _NON_SEQ_ITERABLES)


def _check_len_bounds(
    n: int,
    val: Any,
    field_label: str,
    min_amount: Optional[int],
    max_amount: Optional[int],
) -> None:
    if min_amount is not None and n < min_amount:
        raise _PydFieldError('too_short', f'{field_label} should have at least {min_amount} items after validation, not {n}', val, {'field_type': field_label, 'min_length': min_amount, 'actual_length': n})
    if max_amount is not None and n > max_amount:
        raise _PydFieldError('too_long', f'{field_label} should have at most {max_amount} items after validation, not {n}', val, {'field_type': field_label, 'max_length': max_amount, 'actual_length': n})


def _pyd_pos_tuple(
    val: Any,
    key: Any = None,
    strict: bool = False,
    from_json: bool = False,
    strict_override: Optional[bool] = None,
    pos_specs: Tuple[Dict[str, Any], ...] = (),
    **kw: Any,
) -> Tuple[Any, ...]:
    if not _is_valid_seq_input(val, tuple, strict, from_json):
        raise _PydFieldError('tuple_type', 'Input should be a valid tuple', val)
    seq = list(val)
    exp_n = len(pos_specs)
    if len(seq) < exp_n:
        errs = [{'type': 'missing', 'loc': (i,), 'msg': 'Field required', 'input': val} for i in range(len(seq), exp_n)]
        raise _PydMultiError(errs)
    _check_len_bounds(len(seq), val, 'Tuple', None, exp_n)
    out = []
    errs = []
    for idx, (elem, espec) in enumerate(zip(seq, pos_specs)):
        try:
            out.append(_eval_item_spec(elem, espec, strict_override=strict_override, from_json=from_json))
        except (_PydFieldError, _PydMultiError) as exc:
            errs.extend(_err_to_list(exc, (idx,)))
    if errs:
        raise _PydMultiError(errs)
    return tuple(out)


_CONTAINER_META = {
    'list': (list, 'list_type', 'list', 'List'),
    'tuple': (tuple, 'tuple_type', 'tuple', 'Tuple'),
    'set': (set, 'set_type', 'set', 'Set'),
    'frozenset': (frozenset, 'frozenset_type', 'frozenset', 'FrozenSet'),
}


def _build_set_checked(
    valid_pairs: List[Tuple[int, Any, Any]],
    is_frozen: bool,
    errs: List[Dict[str, Any]],
) -> Any:
    out_set = set()
    for idx, item, raw_elem in valid_pairs:
        try:
            out_set.add(item)
        except TypeError:
            errs.append({
                'type': 'set_item_not_hashable',
                'loc': (idx,),
                'msg': 'Input should be a valid set, item is not hashable',
                'input': raw_elem,
            })
    return frozenset(out_set) if is_frozen else out_set


def _validate_seq_items(
    val: Any,
    item_spec: Optional[Dict[str, Any]],
    strict_override: Optional[bool],
    from_json: bool,
) -> Tuple[List[Tuple[int, Any, Any]], List[Dict[str, Any]]]:
    if item_spec is None:
        return [(idx, elem, elem) for idx, elem in enumerate(val)], []
    errs: List[Dict[str, Any]] = []
    pairs: List[Tuple[int, Any, Any]] = []
    for idx, elem in enumerate(val):
        try:
            pairs.append((idx, _eval_item_spec(elem, item_spec, strict_override=strict_override, from_json=from_json), elem))
        except (_PydFieldError, _PydMultiError) as exc:
            errs.extend(_err_to_list(exc, (idx,)))
    return pairs, errs


def _pyd_list_box(
    val: Any,
    key: Any = None,
    strict: bool = False,
    from_json: bool = False,
    strict_override: Optional[bool] = None,
    container_kind: str = 'list',
    min_amount: Optional[int] = None,
    max_amount: Optional[int] = None,
    item_spec: Optional[Dict[str, Any]] = None,
    **kw: Any,
) -> Any:
    exact_tp, err_tp, label, field_label = _CONTAINER_META[container_kind]
    if not _is_valid_seq_input(val, exact_tp, strict, from_json):
        raise _PydFieldError(err_tp, f'Input should be a valid {label}', val)
    valid_pairs, errs = _validate_seq_items(val, item_spec, strict_override, from_json)
    if container_kind in ('set', 'frozenset'):
        out_seq: Any = _build_set_checked(valid_pairs, container_kind == 'frozenset', errs)
    elif container_kind == 'tuple':
        out_seq = tuple(x[1] for x in valid_pairs)
    else:
        out_seq = [x[1] for x in valid_pairs]
    if errs:
        raise _PydMultiError(errs)
    _check_len_bounds(len(out_seq), val, field_label, min_amount, max_amount)
    return out_seq


def _validate_dict_entry(
    k: Any,
    v: Any,
    key_spec: Optional[Dict[str, Any]],
    val_spec: Optional[Dict[str, Any]],
    key_strict: Optional[bool],
    strict_override: Optional[bool],
    from_json: bool,
    out: Dict[Any, Any],
    errs: List[Dict[str, Any]],
) -> None:
    ck, ok_k = k, True
    if key_spec is not None:
        try:
            ck = _eval_item_spec(k, key_spec, strict_override=key_strict, from_json=from_json)
        except (_PydFieldError, _PydMultiError) as exc:
            errs.extend(_err_to_list(exc, (k, '[key]')))
            ok_k = False
    if val_spec is not None:
        try:
            cv = _eval_item_spec(v, val_spec, strict_override=strict_override, from_json=from_json)
            if ok_k:
                out[ck] = cv
        except (_PydFieldError, _PydMultiError) as exc:
            errs.extend(_err_to_list(exc, (k,)))
    elif ok_k:
        out[ck] = v


def _pyd_dict_box(
    val: Any,
    key: Any = None,
    strict: bool = False,
    from_json: bool = False,
    strict_override: Optional[bool] = None,
    min_amount: Optional[int] = None,
    max_amount: Optional[int] = None,
    key_spec: Optional[Dict[str, Any]] = None,
    val_spec: Optional[Dict[str, Any]] = None,
    **kw: Any,
) -> Dict[Any, Any]:
    ok_dict = isinstance(val, dict) if strict else isinstance(val, _cabc.Mapping)
    if not ok_dict:
        raise _PydFieldError('dict_type', 'Input should be a valid dictionary', val)
    _check_len_bounds(len(val), val, 'Dict', min_amount, max_amount)
    if key_spec is None and val_spec is None:
        return dict(val)
    key_strict = False if from_json else strict_override
    out: Dict[Any, Any] = {}
    errs: List[Dict[str, Any]] = []
    for k, v in val.items():
        _validate_dict_entry(k, v, key_spec, val_spec, key_strict, strict_override, from_json, out, errs)
    if errs:
        raise _PydMultiError(errs)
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
    '__pyd_timedelta__': _pyd_timedelta,
    '__pyd_decimal__': _pyd_decimal,
    '__pyd_none__': _pyd_none,
    '__pyd_literal__': _pyd_literal,
    '__pyd_enum__': _pyd_enum,
    '__pyd_any__': _pyd_any,
    '__pyd_model__': _pyd_model_field,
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
    timedelta: '__pyd_timedelta__',
    decimal.Decimal: '__pyd_decimal__',
    _NONE_TYPE: '__pyd_none__',
    None: '__pyd_none__',
    Any: '__pyd_any__',
    object: '__pyd_any__',
}

_ORIGIN_LABELS = {
    list: 'list',
    set: 'set',
    frozenset: 'frozenset',
    tuple: 'tuple',
    dict: 'dict',
    _cabc.Sequence: 'list',
    _cabc.Mapping: 'dict',
}


def _type_branch_label(tp: Any) -> str:
    origin = get_origin(tp)
    if origin in _ORIGIN_LABELS:
        args = get_args(tp)
        base = _ORIGIN_LABELS[origin]
        inner = ','.join('...' if a is Ellipsis else _type_branch_label(a) for a in args)
        return f'{base}[{inner}]' if args else base
    if tp in _ORIGIN_LABELS:
        return _ORIGIN_LABELS[tp]
    return getattr(tp, '__name__', str(tp))


def _resolve_pyd_ref(tp: Any, module_name: str, frames_box: List[Any], extra_ns: Optional[Dict[str, Any]] = None) -> Any:
    return extra_ns[tp] if (isinstance(tp, str) and extra_ns and tp in extra_ns) else _resolve_ref(tp, module_name, frames_box)


def _unwrap_pyd_annotated(
    tp: Any,
    module_name: str,
    frames_box: List[Any],
    extra_ns: Optional[Dict[str, Any]] = None,
) -> Tuple[Any, List[Dict[str, Any]], List[Dict[str, Any]]]:
    tp = _resolve_pyd_ref(tp, module_name, frames_box, extra_ns)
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
        tp = _resolve_pyd_ref(args[0] if args else tp.__origin__, module_name, frames_box, extra_ns)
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
    extra_ns: Optional[Dict[str, Any]] = None,
) -> Tuple[Dict[str, Any], Optional[Any], Dict[str, Any]]:
    tp, c_metas, p_metas = _unwrap_pyd_annotated(tp, module_name, frames_box, extra_ns)
    spec, sub_pa = _compile_pyd_core(tp, module_name, frames_box, cfg, adapter_factory, extra_ns)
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
    extra_ns: Optional[Dict[str, Any]],
) -> Tuple[Dict[str, Any], Optional[Any]]:
    non_none = [a for a in raw_args if a is not _NONE_TYPE]
    has_none = len(non_none) < len(raw_args)
    if len(non_none) == 1:
        spec, sub_pa, _ = _compile_pyd_type(non_none[0], module_name, frames_box, cfg, adapter_factory, extra_ns)
        if has_none:
            spec['nullable'] = True
        return spec, sub_pa
    branches = []
    for arg in non_none:
        resolved_arg, _, _ = _unwrap_pyd_annotated(arg, module_name, frames_box, extra_ns)
        bspec, bpa, _ = _compile_pyd_type(arg, module_name, frames_box, cfg, adapter_factory, extra_ns)
        if bpa is not None:
            bspec['sub_pa'] = bpa
        bspec['union_label'] = _type_branch_label(resolved_arg)
        branches.append(bspec)
    out_spec: Dict[str, Any] = {'type': '__pyd_union__', 'strict': bool(cfg['strict']), 'branches': tuple(branches)}
    if has_none:
        out_spec['nullable'] = True
    return out_spec, None


def _compile_pyd_tuple(
    is_bare_tuple: bool,
    args: Tuple[Any, ...],
    module_name: str,
    frames_box: List[Any],
    cfg: Dict[str, Any],
    adapter_factory: Any,
    extra_ns: Optional[Dict[str, Any]],
) -> Tuple[Dict[str, Any], Optional[Any]]:
    strict_def = bool(cfg['strict'])
    if is_bare_tuple or (len(args) == 2 and args[1] is Ellipsis):
        spec: Dict[str, Any] = {'type': '__pyd_list__', 'strict': strict_def, 'container_kind': 'tuple'}
        if args and args[0] is not Any and not isinstance(args[0], TypeVar):
            espec, epa, _ = _compile_pyd_type(args[0], module_name, frames_box, cfg, adapter_factory, extra_ns)
            if epa is not None:
                espec['sub_pa'] = epa
            spec['item_spec'] = espec
        return spec, None
    pos_args = () if args == ((),) else args
    pos_specs = []
    for a in pos_args:
        ps, ppa, _ = _compile_pyd_type(a, module_name, frames_box, cfg, adapter_factory, extra_ns)
        if ppa is not None:
            ps['sub_pa'] = ppa
        pos_specs.append(ps)
    return {'type': '__pyd_pos_tuple__', 'strict': strict_def, 'pos_specs': tuple(pos_specs)}, None


def _compile_pyd_container(
    origin: Any,
    is_bare: bool,
    args: Tuple[Any, ...],
    module_name: str,
    frames_box: List[Any],
    cfg: Dict[str, Any],
    adapter_factory: Any,
    extra_ns: Optional[Dict[str, Any]],
) -> Tuple[Dict[str, Any], Optional[Any]]:
    if origin is tuple:
        return _compile_pyd_tuple(is_bare, args, module_name, frames_box, cfg, adapter_factory, extra_ns)
    strict_def = bool(cfg['strict'])
    if origin in _SEQ_ORIGINS:
        kind = 'frozenset' if origin is frozenset else ('set' if origin is set else 'list')
        spec: Dict[str, Any] = {'type': '__pyd_list__', 'strict': strict_def, 'container_kind': kind}
        if args and args[0] is not Any and not isinstance(args[0], TypeVar):
            elem_spec, elem_pa, _ = _compile_pyd_type(args[0], module_name, frames_box, cfg, adapter_factory, extra_ns)
            if elem_pa is not None:
                elem_spec['sub_pa'] = elem_pa
            spec['item_spec'] = elem_spec
        return spec, None
    spec = {'type': '__pyd_dict__', 'strict': strict_def}
    if len(args) == 2:
        if args[0] is not Any and not isinstance(args[0], TypeVar):
            k_spec, _, _ = _compile_pyd_type(args[0], module_name, frames_box, cfg, adapter_factory, extra_ns)
            spec['key_spec'] = k_spec
        if args[1] is not Any and not isinstance(args[1], TypeVar):
            v_spec, v_pa, _ = _compile_pyd_type(args[1], module_name, frames_box, cfg, adapter_factory, extra_ns)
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
    extra_ns: Optional[Dict[str, Any]],
) -> Optional[Tuple[Dict[str, Any], Optional[Any]]]:
    if origin is Literal:
        return {'type': '__pyd_literal__', 'choices': tuple(get_args(tp)), 'strict': bool(cfg['strict'])}, None
    if origin in _UNION_ORIGINS:
        return _compile_pyd_union(get_args(tp), module_name, frames_box, cfg, adapter_factory, extra_ns)
    if origin in (*_SEQ_ORIGINS, *_MAP_ORIGINS, tuple):
        return _compile_pyd_container(origin, False, get_args(tp), module_name, frames_box, cfg, adapter_factory, extra_ns)
    if tp in (*_SEQ_ORIGINS, *_MAP_ORIGINS, tuple):
        return _compile_pyd_container(tp, True, (), module_name, frames_box, cfg, adapter_factory, extra_ns)
    return None


def _make_direct_scalar_spec(tp: Any, cfg: Dict[str, Any]) -> Dict[str, Any]:
    spec: Dict[str, Any] = {'type': _DIRECT_TYPE_MAP[tp], 'strict': bool(cfg['strict'])}
    if tp is str:
        if cfg.get('str_strip_whitespace'):
            spec['strip_ws'] = True
        if cfg.get('coerce_numbers_to_str'):
            spec['coerce_numbers_to_str'] = True
    return spec


def _compile_pyd_core(
    tp: Any,
    module_name: str,
    frames_box: List[Any],
    cfg: Dict[str, Any],
    adapter_factory: Any,
    extra_ns: Optional[Dict[str, Any]] = None,
) -> Tuple[Dict[str, Any], Optional[Any]]:
    if isinstance(tp, TypeVar):
        raise TypeError(f'Unparameterized TypeVar annotation: {tp!r}')
    if isinstance(tp, str) and tp in _maat_types:
        return {'type': tp}, None
    special = _compile_pyd_special(tp, get_origin(tp), module_name, frames_box, cfg, adapter_factory, extra_ns)
    if special is not None:
        return special
    if tp in _DIRECT_TYPE_MAP:
        return _make_direct_scalar_spec(tp, cfg), None
    if isinstance(tp, type) and issubclass(tp, enum.Enum):
        return {'type': '__pyd_enum__', 'enum_cls': tp, 'strict': bool(cfg['strict'])}, None
    if isinstance(tp, type) and tp.__name__ in _maat_types:
        return {'type': tp.__name__}, None
    if _is_nested_class(tp):
        sub_pa = adapter_factory(tp)
        return {'type': '__pyd_model__', 'sub_pa': sub_pa}, sub_pa
    raise TypeError(f'Unsupported field annotation: {tp!r}')


__all__ = [
    '_DIRECT_TYPE_MAP',
    '_PydFieldError',
    '_PydMultiError',
    '_apply_constraint_meta',
    '_compile_pyd_type',
    '_err_to_list',
    '_eval_item_spec',
    '_spec_to_json_schema',
]
