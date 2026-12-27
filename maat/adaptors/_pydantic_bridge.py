import copy
from datetime import date, datetime, time, timedelta
import decimal
import enum
import importlib.abc
import json
import math
import sys
from typing import Any, Callable, Dict, Optional, Tuple, TypeVar, Union, get_args, get_origin
from uuid import UUID
import weakref

from .classes import _FactorySentinel, _instance_to_shallow_dict, _is_plain_instance

_FIELDS_SET: 'Dict[int, Tuple[weakref.ref[Any], frozenset]]' = {}
_SLOTTED_FIELDS_SET: 'Dict[int, frozenset]' = {}
_EXTRA_DATA: 'Dict[int, Tuple[weakref.ref[Any], Dict[str, Any]]]' = {}


def _cleanup_slotted(self: Any) -> None:
    _SLOTTED_FIELDS_SET.pop(id(self), None)


def record_fields_set(inst: Any, keys: frozenset) -> None:
    oid = id(inst)
    try:
        ref = weakref.ref(inst, lambda _r, i=oid: _FIELDS_SET.pop(i, None))
    except TypeError:
        cls = type(inst)
        if '__del__' not in cls.__dict__:
            setattr(cls, '__del__', _cleanup_slotted)
        _SLOTTED_FIELDS_SET[oid] = keys
        return
    _FIELDS_SET[oid] = (ref, keys)


def lookup_fields_set(inst: Any) -> Optional[frozenset]:
    oid = id(inst)
    entry = _FIELDS_SET.get(oid)
    if entry is not None and entry[0]() is inst:
        return entry[1]
    return _SLOTTED_FIELDS_SET.get(oid)


def add_field_to_set(inst: Any, fname: str) -> None:
    cur = lookup_fields_set(inst)
    base = set(cur) if cur is not None else set(_instance_to_shallow_dict(inst).keys())
    base.add(fname)
    record_fields_set(inst, frozenset(base))


def get_or_init_extra_dict(inst: Any, initial: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    oid = id(inst)
    entry = _EXTRA_DATA.get(oid)
    if entry is not None and entry[0]() is inst:
        entry[1].update(initial or ())
        return entry[1]
    store = dict(initial) if initial else {}
    ref = weakref.ref(inst, lambda _r, i=oid: _EXTRA_DATA.pop(i, None))
    _EXTRA_DATA[oid] = (ref, store)
    return store


def lookup_extra_live(inst: Any) -> Optional[Dict[str, Any]]:
    entry = _EXTRA_DATA.get(id(inst))
    return entry[1] if (entry is not None and entry[0]() is inst) else None


def is_mutable_default(val: Any, base_model_cls: type) -> bool:
    return isinstance(val, (dict, list, set, _FactorySentinel, base_model_cls)) or _is_plain_instance(val)


def clone_default(val: Any, base_model_cls: type, materialize: bool = False) -> Any:
    if isinstance(val, _FactorySentinel):
        return val.factory() if materialize else val
    if isinstance(val, base_model_cls):
        return val.model_copy(deep=True)
    if isinstance(val, dict):
        return {k: clone_default(v, base_model_cls, materialize) for k, v in val.items()}
    if isinstance(val, list):
        return [clone_default(x, base_model_cls, materialize) for x in val]
    if isinstance(val, set):
        return {clone_default(x, base_model_cls, materialize) for x in val}
    if _is_plain_instance(val):
        return copy.deepcopy(val)
    return val


def normalize_json_scalar(val: Any) -> Any:
    if isinstance(val, float):
        return None if (math.isnan(val) or math.isinf(val)) else val
    if isinstance(val, decimal.Decimal):
        return None if (val.is_nan() or val.is_infinite()) else str(val)
    if isinstance(val, enum.Enum):
        return normalize_json_scalar(val.value)
    if isinstance(val, (bytes, bytearray)):
        return bytes(val).decode('utf-8', 'replace')
    if isinstance(val, UUID):
        return str(val)
    if isinstance(val, (datetime, date, time)):
        iso = val.isoformat()
        return (iso[:-6] + 'Z') if iso.endswith('+00:00') else iso
    if isinstance(val, timedelta):
        return f'PT{td_secs:g}S' if (td_secs := val.total_seconds()) >= 0 else f'-PT{abs(td_secs):g}S'
    return val


def split_inc_exc(rule: Any, key: Any) -> Tuple[bool, Any]:
    if isinstance(rule, dict):
        if key in rule:
            sub = rule[key]
            return (True, True) if sub is True else (True, sub)
        if '__all__' in rule:
            sub = rule['__all__']
            return (True, True) if sub is True else (True, sub)
        return False, None
    return (key in rule or '__all__' in rule), True


def should_skip_by_inc_exc(fname: str, include: Any, exclude: Any) -> Tuple[bool, Any, Any]:
    sub_inc, sub_exc = None, None
    if include is not None:
        in_inc, raw_si = split_inc_exc(include, fname)
        if not in_inc:
            return True, None, None
        sub_inc = None if raw_si is True else raw_si
    if exclude is not None:
        in_exc, raw_se = split_inc_exc(exclude, fname)
        if in_exc:
            if raw_se is True:
                return True, None, None
            sub_exc = raw_se
    return False, sub_inc, sub_exc


def dump_any_value(
    val: Any,
    *,
    mode: str,
    by_alias: bool,
    include: Any,
    exclude: Any,
    exclude_none: bool,
    exclude_unset: bool,
    exclude_defaults: bool,
    adapter_lookup: Callable[[Any], Optional[Any]],
) -> Any:
    pa = adapter_lookup(val)
    if pa is not None:
        return pa._dump_model_dict(
            val,
            mode=mode,
            by_alias=by_alias,
            include=include,
            exclude=exclude,
            exclude_none=exclude_none,
            exclude_unset=exclude_unset,
            exclude_defaults=exclude_defaults,
        )
    if isinstance(val, dict):
        out_d = {}
        for k, v in val.items():
            skip_k, sub_i, sub_x = should_skip_by_inc_exc(k, include, exclude)
            if skip_k:
                continue
            out_d[str(k) if mode == 'json' else k] = dump_any_value(
                v, mode=mode, by_alias=by_alias, include=sub_i, exclude=sub_x,
                exclude_none=exclude_none, exclude_unset=exclude_unset,
                exclude_defaults=exclude_defaults, adapter_lookup=adapter_lookup,
            )
        return out_d
    if isinstance(val, (list, tuple, set, frozenset)):
        items = []
        for idx, x in enumerate(val):
            skip_x, sub_i, sub_x = should_skip_by_inc_exc(idx, include, exclude)
            if skip_x:
                continue
            items.append(
                dump_any_value(
                    x, mode=mode, by_alias=by_alias, include=sub_i, exclude=sub_x,
                    exclude_none=exclude_none, exclude_unset=exclude_unset,
                    exclude_defaults=exclude_defaults, adapter_lookup=adapter_lookup,
                )
            )
        if mode == 'json' or isinstance(val, list):
            return items
        if isinstance(val, tuple):
            return tuple(items)
        return frozenset(items) if isinstance(val, frozenset) else set(items)
    return normalize_json_scalar(val) if mode == 'json' else val


def compact_or_indented_json(obj: Any, indent: Optional[int]) -> str:
    seps = (',', ':') if indent is None else None
    return json.dumps(obj, indent=indent, separators=seps, ensure_ascii=False)


def json_safe_err_val(val: Any) -> Any:
    if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
        return str(val)
    if isinstance(val, (str, int, float, bool)) or val is None:
        return val
    if isinstance(val, (list, tuple)):
        return [json_safe_err_val(x) for x in val]
    if isinstance(val, dict):
        return {str(k): json_safe_err_val(v) for k, v in val.items()}
    return str(val)


def substitute_typevars(ann: Any, tmap: Dict[Any, Any]) -> Any:
    if ann in tmap:
        return tmap[ann]
    origin = get_origin(ann)
    args = get_args(ann) if origin is not None else ()
    if not args:
        return ann
    new_args = tuple(substitute_typevars(a, tmap) for a in args)
    if new_args == args:
        return ann
    copy_with = getattr(ann, 'copy_with', None)
    if callable(copy_with):
        return copy_with(new_args)
    return Union[new_args] if (origin is Union or type(ann).__name__ == 'UnionType') else origin[new_args]  # type: ignore[valid-type]


def parameterize_generic_model(cls: type, params: Any) -> type:
    type_params = getattr(cls, '__parameters__', ())
    args = params if isinstance(params, tuple) else (params,)
    cache = cls.__dict__.get('__maat_generic_cache__')
    if cache is None:
        cache = {}
        setattr(cls, '__maat_generic_cache__', cache)
    if args in cache:
        return cache[args]
    tmap = dict(zip(type_params, args))
    new_anns: Dict[str, Any] = {}
    ns: Dict[str, Any] = {'__module__': cls.__module__}
    for base in reversed(cls.__mro__):
        if base is object:
            continue
        for k, ann in base.__dict__.get('__annotations__', {}).items():
            new_anns[k] = substitute_typevars(ann, tmap)
            if k in base.__dict__ and not isinstance(base.__dict__[k], TypeVar):
                ns[k] = clone_default(base.__dict__[k], cls)
    ns['__annotations__'] = new_anns
    arg_names = ','.join(getattr(a, '__name__', str(a)) for a in args)
    sub_cls = type(f'{cls.__name__}[{arg_names}]', (cls,), ns)
    cache[args] = sub_cls
    return sub_cls


def bind_state(inst: Any, raw_dict: Dict[str, Any], fset: frozenset, extra: Optional[Dict[str, Any]]) -> None:
    object.__setattr__(inst, '__dict__', dict(raw_dict))
    record_fields_set(inst, fset)
    if extra is not None:
        get_or_init_extra_dict(inst, extra)


_BRIDGE_STATE = {'installed': False}


def install_pydantic_bridge(base_model_cls: type, pyd_mod: Any = None) -> None:
    mod = pyd_mod if pyd_mod is not None else sys.modules.get('pydantic')
    pyd_bm = getattr(mod, 'BaseModel', None)
    if pyd_bm is None or _BRIDGE_STATE['installed']:
        return
    mc_cls = type(pyd_bm)
    orig_sub = mc_cls.__dict__.get('__subclasscheck__', type.__subclasscheck__)
    orig_inst = mc_cls.__dict__.get('__instancecheck__', type.__instancecheck__)
    mc_cls.__subclasscheck__ = lambda c, sub: bool(orig_sub(c, sub) or (c is pyd_bm and isinstance(sub, type) and issubclass(sub, base_model_cls)))  # type: ignore[method-assign]
    mc_cls.__instancecheck__ = lambda c, inst: bool(orig_inst(c, inst) or (c is pyd_bm and isinstance(inst, base_model_cls)))  # type: ignore[method-assign]
    _BRIDGE_STATE['installed'] = True


class _PydanticImportHook(importlib.abc.MetaPathFinder):
    def __init__(self, base_model_cls: type):
        self._bm = base_model_cls
        self._busy = False

    def find_spec(self, fullname: str, path: Any, target: Any = None) -> Any:
        if fullname != 'pydantic' or self._busy or _BRIDGE_STATE['installed']:
            return None
        self._busy = True
        try:
            for finder in sys.meta_path:
                if finder is not self and hasattr(finder, 'find_spec'):
                    spec = finder.find_spec(fullname, path, target)
                    if spec is not None and spec.loader is not None and hasattr(spec.loader, 'exec_module'):
                        orig_exec = spec.loader.exec_module
                        bm = self._bm

                        def _wrapped_exec(module: Any) -> None:
                            orig_exec(module)
                            install_pydantic_bridge(bm, module)

                        spec.loader.exec_module = _wrapped_exec  # type: ignore[method-assign]
                        return spec
            return None
        finally:
            self._busy = False
