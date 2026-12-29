import dataclasses
from datetime import date, datetime, time, timedelta
from decimal import Decimal
import enum
import inspect
from ipaddress import IPv4Address, IPv6Address
from pathlib import Path, PosixPath, PurePath, PurePosixPath, PureWindowsPath, WindowsPath
import sys
import types as _py_types
from typing import Any, ClassVar, Dict, ForwardRef, Generic, Literal, Optional, Tuple, Type, TypeVar, Union, get_args, get_origin, get_type_hints
from uuid import UUID
import weakref

from ..maat import scale as _scale, validate as _validate
from ..validations import Email, HttpUrl, Url, types as _maat_types

T = TypeVar('T')

_NONE_TYPE = type(None)
_HEAPTYPE_FLAG = 1 << 9
_KW_ONLY = getattr(dataclasses, 'KW_ONLY', None)
_UNION_ORIGINS = (Union, getattr(_py_types, 'UnionType', Union))
_TYPE_NAMES = {
    int: 'int', str: 'str', float: 'float', bool: 'bool', bytes: 'bytes', UUID: 'uuid',
    Decimal: 'decimal', datetime: 'datetime', date: 'date', time: 'time', timedelta: 'timedelta',
    Path: 'path', PurePath: 'path', PosixPath: 'path', WindowsPath: 'path', PurePosixPath: 'path', PureWindowsPath: 'path',
    IPv4Address: 'ipv4', IPv6Address: 'ipv6', Email: 'email', Url: 'url', HttpUrl: 'url',
    list: 'list', dict: 'dict', set: 'set', frozenset: 'frozenset', tuple: 'tuple',
}
_BUILTIN_NON_LIST_TYPES = {
    'int', 'str', 'float', 'bool', 'bytes', 'uuid', 'decimal', 'datetime', 'date', 'time', 'timedelta',
    'enum', 'set', 'frozenset', 'tuple', 'union', 'email', 'url', 'ip', 'ipv4', 'ipv6', 'path', 'dict',
}
_CONTAINER_TYPES = {'list', 'dict', 'list_dicts', 'aso_array', 'set', 'frozenset', 'tuple'}
_TRANSFORM_KEYS = {'pre_transform', 'transform'}
_CONSTRAINTS_CACHE = '__maat_constraints__'

_NON_SCHEMA_BASES = (
    dict, list, tuple, set, frozenset, bytes, str, int, float, BaseException, enum.Enum,
    Decimal, date, time, timedelta, PurePath, IPv4Address, IPv6Address,
)
_NON_PLAIN_INSTANCES = (
    type, _py_types.FunctionType, _py_types.BuiltinFunctionType,
    _py_types.MethodType, _py_types.ModuleType, BaseException,
)
_IGNORED_CLASS_ATTRS = (
    _py_types.FunctionType, _py_types.BuiltinFunctionType,
    _py_types.MemberDescriptorType, classmethod, staticmethod, property,
)
_FORBIDDEN_CONSTRAINT_KEYS = {'type', 'val', 'key', 'self', 'dict', 'list', 'aso_array'}
_FIELD_OPTION_KEYS = {
    'optional', 'nullable', 'default', 'empty_list',
    'transform', 'pre_transform', 'skip_failed', 'list_dicts',
}
_VALIDATOR_KWARGS = {'min_amount', 'max_amount', 'min_length', 'max_length', 'regex', 'full_regex', 'choices', 'cast', 'key_regex', 'keys', 'values', 'any_of'}
_BASE_CONSTRAINT_KEYS = _FIELD_OPTION_KEYS | _VALIDATOR_KWARGS

_CACHE: 'weakref.WeakKeyDictionary[type, ClassAdaptor[Any]]' = weakref.WeakKeyDictionary()


class _DeletedDefault:
    def __get__(self, obj, owner=None):
        raise AttributeError


class _MutableDefaultDescriptor:
    def __init__(self, val):
        self._val = _copy_tree(val)

    def __get__(self, obj, owner=None):
        return _copy_tree(self._val)


class _FactorySentinel:
    def __init__(self, factory):
        self.factory = factory


_DELETED_DEFAULT = _DeletedDefault()


def _copy_tree(root, materialize=False):
    if materialize and isinstance(root, _FactorySentinel):
        return root.factory()
    if isinstance(root, dict):
        return {k: _copy_tree(v, materialize) for k, v in root.items()}
    if isinstance(root, list):
        return [_copy_tree(x, materialize) for x in root]
    if isinstance(root, set):
        return {_copy_tree(x, materialize) for x in root}
    return root


def _is_plain_instance(obj):
    if isinstance(obj, _NON_PLAIN_INSTANCES):
        return False
    return type(getattr(obj, '__dict__', None)) is dict or dataclasses.is_dataclass(obj)


def _instance_to_shallow_dict(obj):
    d = getattr(obj, '__dict__', None)
    if type(d) is dict:
        return dict(d)
    return {f.name: getattr(obj, f.name) for f in dataclasses.fields(obj) if hasattr(obj, f.name)}


def _bind_instance_data(cls, is_slotted, validated):
    inst = object.__new__(cls)
    if not is_slotted:
        object.__setattr__(inst, '__dict__', validated)
    else:
        for k, v in validated.items():
            object.__setattr__(inst, k, v)
    return inst


def _is_valid_schema_type(tp):
    return (
        isinstance(tp, type)
        and tp.__module__ not in ('typing', 'typing_extensions')
        and bool(tp.__flags__ & _HEAPTYPE_FLAG)
        and not issubclass(tp, _NON_SCHEMA_BASES)
        and not getattr(tp, '_is_protocol', False)
    )


def _has_instance_dict(cls):
    return any('__dict__' in b.__dict__ for b in cls.__mro__ if b is not object)


def _is_nested_class(tp):
    return (
        _is_valid_schema_type(tp)
        and tp not in _TYPE_NAMES
        and tp.__name__ not in _maat_types
        and (_has_instance_dict(tp) or dataclasses.is_dataclass(tp))
    )


def _get_caller_frames(frames_box):
    if not frames_box:
        frames = []
        frame = sys._getframe(2)
        while frame is not None:
            frames.append(frame.f_locals)
            frame = frame.f_back
        frames_box.append(tuple(frames))
    return frames_box[0]


def _resolve_ref(tp, module_name, frames_box):
    if isinstance(tp, ForwardRef):
        tp = tp.__forward_arg__
    if not isinstance(tp, str) or tp in _maat_types:
        return tp
    if len(tp) >= 2 and tp[0] == tp[-1] and tp[0] in ("'", '"') and tp[1:-1] in _maat_types:
        return tp[1:-1]
    holder = type('_H', (), {'__annotations__': {'x': tp}, '__module__': module_name})
    try:
        return get_type_hints(holder, localns=None)['x']
    except Exception:
        pass
    custom_proxies = {k: type(k, (), {}) for k in _maat_types if k not in _BUILTIN_NON_LIST_TYPES and k not in _CONTAINER_TYPES}
    for ns in (*_get_caller_frames(frames_box), custom_proxies):
        try:
            return get_type_hints(holder, localns=ns)['x']
        except Exception:
            continue
    raise TypeError(f'Unsupported or unresolved string annotation: {tp!r}')


def _unwrap_annotated(tp, module_name, frames_box):
    tp = _resolve_ref(tp, module_name, frames_box)
    constraints = []
    while getattr(tp, '__metadata__', None) is not None and getattr(tp, '__origin__', None) is not None:
        for meta in tp.__metadata__:
            if isinstance(meta, dict):
                constraints.append(dict(meta))
        args = get_args(tp)
        tp = _resolve_ref(args[0] if args else tp.__origin__, module_name, frames_box)
    return tp, constraints


def _validator_params(spec_type):
    sig = inspect.signature(_maat_types[spec_type])
    return {
        name for name, p in sig.parameters.items()
        if p.kind not in (p.VAR_POSITIONAL, p.VAR_KEYWORD)
    } - _FORBIDDEN_CONSTRAINT_KEYS


def _validate_constraints(name, spec, ref_info, constraint_dict):
    if not constraint_dict:
        raise ValueError(
            f'Empty constraint dict {{}} on {name!r} is ambiguous; '
            "omit '= {}' or use {'default': {}} for an empty dict default"
        )
    forbidden = set(constraint_dict) & _FORBIDDEN_CONSTRAINT_KEYS
    if forbidden:
        raise ValueError(f'Forbidden Maat constraint keys on {name!r}: {sorted(forbidden)}')
    allowed = _BASE_CONSTRAINT_KEYS | _validator_params(spec['type'])
    if 'nested' in constraint_dict:
        _validate_nested_constraint(name, spec, ref_info, constraint_dict['nested'])
        allowed = allowed | {'nested'}
    unknown = set(constraint_dict) - allowed
    if unknown:
        raise ValueError(
            f'Unknown Maat constraint keys on {name!r}: {sorted(unknown)}; '
            "wrap dictionary default values as {'default': {...}}"
        )


def _validate_nested_constraint(name, spec, ref_info, inner):
    if ref_info is not None or spec['type'] in _BUILTIN_NON_LIST_TYPES:
        raise ValueError(f"Cannot override 'nested' constraint directly on {name!r}")
    if spec['type'] == 'list' and 'nested' in spec:
        if not isinstance(inner, dict) or not inner:
            raise ValueError(f"Invalid 'nested' element constraint dict on {name!r}")
        elem_type = spec['nested']['type']
        if 'type' in inner and inner['type'] != elem_type:
            raise ValueError(f"Cannot override list element type {elem_type!r} on {name!r}")
        rem = {k: v for k, v in inner.items() if k != 'type'}
        if rem:
            _validate_constraints(name, spec['nested'], None, rem)


def _compile_list_type(args, module_name, frames_box):
    if not args or isinstance(args[0], TypeVar):
        return {'type': 'list'}, None
    inner, elem_constraints = _unwrap_annotated(args[0], module_name, frames_box)
    if _is_nested_class(inner):
        if elem_constraints:
            raise TypeError(f'Unsupported element metadata on nested class list: {args[0]!r}')
        return {'type': 'list_dicts'}, ('list', inner)
    inner_spec, inner_ref = _compile_field_type(inner, module_name, frames_box)
    if inner_ref is not None or 'nullable' in inner_spec or 'nested' in inner_spec or inner_spec['type'] in _CONTAINER_TYPES:
        raise TypeError(f'Unsupported nested list element type in Maat: {args[0]!r}')
    for cdict in elem_constraints:
        _validate_constraints('<list_item>', inner_spec, None, cdict)
        _merge_constraint_dict(inner_spec, cdict)
    return {'type': 'list', 'nested': inner_spec}, None


def _compile_dict_type(args, module_name, frames_box):
    if not args or all(isinstance(a, TypeVar) for a in args) or args in ((str, Any), (Any, Any)):
        return {'type': 'dict'}, None
    if len(args) == 2 and args[0] is str:
        val_tp = _resolve_ref(args[1], module_name, frames_box)
        if _is_nested_class(val_tp):
            return {'type': 'aso_array'}, ('aso', val_tp)
        val_spec, val_ref = _compile_field_type(args[1], module_name, frames_box)
        if val_ref is None and 'nested' not in val_spec:
            return {'type': 'dict', 'keys': {'type': 'str'}, 'values': val_spec}, None
    raise TypeError(f'Unsupported parameterized dict annotation in Maat: dict[{args!r}]')


def _compile_field_type(tp, module_name, frames_box):
    tp, ann_constraints = _unwrap_annotated(tp, module_name, frames_box)
    spec, ref_info = _compile_core_type(tp, module_name, frames_box)
    for cdict in ann_constraints:
        _validate_constraints('<annotated>', spec, ref_info, cdict)
        _merge_constraint_dict(spec, cdict)
    return spec, ref_info


def _compile_set_type(origin, args, module_name, frames_box):
    tp_name = 'frozenset' if origin is frozenset else 'set'
    if not args or isinstance(args[0], TypeVar):
        return {'type': tp_name}, None
    inner_spec, inner_ref = _compile_field_type(args[0], module_name, frames_box)
    if inner_ref is not None or inner_spec['type'] in _CONTAINER_TYPES:
        raise TypeError(f'Unsupported nested {tp_name} element type in Maat: {args[0]!r}')
    return {'type': tp_name, 'items': inner_spec}, None


def _compile_tuple_type(tp, args, module_name, frames_box):
    if tp is not Tuple and (args == ((),) or (not args and getattr(tp, '__args__', None) == ())):
        return {'type': 'tuple', 'max_amount': 0}, None
    if not args or all(isinstance(a, TypeVar) for a in args):
        return {'type': 'tuple'}, None
    if len(args) == 2 and args[1] is Ellipsis:
        inner_spec, inner_ref = _compile_field_type(args[0], module_name, frames_box)
        if inner_ref is not None or 'nested' in inner_spec:
            raise TypeError(f'Unsupported nested tuple element type in Maat: {args[0]!r}')
        return {'type': 'tuple', 'items': inner_spec}, None
    pos_specs = []
    for a in args:
        sp, rinfo = _compile_field_type(a, module_name, frames_box)
        if rinfo is not None or 'nested' in sp:
            raise TypeError(f'Unsupported nested tuple element type in Maat: {a!r}')
        pos_specs.append(sp)
    return {'type': 'tuple', 'items': tuple(pos_specs)}, None


def _compile_union_type(tp, module_name, frames_box):
    raw_args = get_args(tp)
    non_none = [a for a in raw_args if a is not _NONE_TYPE]
    has_none = len(non_none) < len(raw_args)
    if len(non_none) == 1:
        spec, ref_info = _compile_field_type(non_none[0], module_name, frames_box)
        if has_none:
            spec['nullable'] = True
        return spec, ref_info
    branches = []
    for a in non_none:
        bspec, bref = _compile_field_type(a, module_name, frames_box)
        if bref is not None or 'nested' in bspec:
            raise TypeError(f'Unsupported nested class or container in Union: {tp!r}')
        branches.append(bspec)
    out_spec = {'type': 'union', 'any_of': tuple(branches)}
    if has_none:
        out_spec['nullable'] = True
    return out_spec, None


def _compile_origin_type(origin, tp, module_name, frames_box):
    if origin is Literal:
        return {'type': 'enum', 'choices': tuple(get_args(tp))}, None
    if origin in _UNION_ORIGINS:
        return _compile_union_type(tp, module_name, frames_box)
    if origin is list:
        return _compile_list_type(get_args(tp), module_name, frames_box)
    if origin is dict:
        return _compile_dict_type(get_args(tp), module_name, frames_box)
    if origin in (set, frozenset):
        return _compile_set_type(origin, get_args(tp), module_name, frames_box)
    if origin is tuple:
        return _compile_tuple_type(tp, get_args(tp), module_name, frames_box)
    return None


def _compile_core_type(tp, module_name, frames_box):
    if isinstance(tp, str):
        return {'type': tp}, None
    by_origin = _compile_origin_type(get_origin(tp), tp, module_name, frames_box)
    if by_origin is not None:
        return by_origin
    if tp is Url:
        return {'type': 'url', 'schemes': '*'}, None
    if tp in _TYPE_NAMES:
        return {'type': _TYPE_NAMES[tp]}, None
    if isinstance(tp, type) and issubclass(tp, enum.Enum):
        return {'type': 'enum', 'enum_cls': tp}, None
    if isinstance(tp, type) and tp.__name__ in _maat_types:
        return {'type': tp.__name__}, None
    if _is_nested_class(tp):
        return {'type': 'dict'}, ('single', tp)
    raise TypeError(f'Unsupported field annotation: {tp!r}')


def _parse_dc_field(dc_field):
    cdict = None
    if dc_field.metadata:
        maat_meta = dc_field.metadata.get('maat')
        cdict = (dict(maat_meta) or None) if isinstance(maat_meta, dict) else dict(dc_field.metadata)
    has_def, def_val = False, None
    if dc_field.default is not dataclasses.MISSING:
        has_def, def_val = True, _copy_tree(dc_field.default)
    elif dc_field.default_factory is not dataclasses.MISSING:
        has_def = True
        if dc_field.default_factory is dict:
            def_val = {}
        elif dc_field.default_factory is list:
            def_val = []
        elif dc_field.default_factory is set:
            def_val = set()
        else:
            def_val = _FactorySentinel(dc_field.default_factory)
    return (cdict, has_def, def_val)


def _clone_val_info(info):
    cdict, has_def, def_val = info
    return (dict(cdict) if cdict is not None else None, has_def, _copy_tree(def_val) if has_def else None)


def _extract_attr_value(own, cached, dc_fields, name):
    if cached is not None and name in cached:
        return _clone_val_info(cached[name]), False
    if dc_fields is not None and name in dc_fields:
        return _parse_dc_field(dc_fields[name]), False
    if name in own and own[name] is not _DELETED_DEFAULT:
        val = own[name]
        if isinstance(val, _py_types.MemberDescriptorType):
            return None, False
        if isinstance(val, dataclasses.Field):
            return _parse_dc_field(val), True
        if isinstance(val, _MutableDefaultDescriptor):
            return (None, True, _copy_tree(val._val)), False
        if isinstance(val, dict):
            return (dict(val), False, None), True
        return (None, True, _copy_tree(val)), False
    return None, False


def _is_ignored_annotation(resolved):
    return (
        resolved is ClassVar
        or get_origin(resolved) is ClassVar
        or resolved is dataclasses.InitVar
        or isinstance(resolved, dataclasses.InitVar)
        or (_KW_ONLY is not None and resolved is _KW_ONLY)
    )


def _validate_val_info(name, spec, ref_info, val_info):
    if val_info is not None and val_info[0] is not None:
        _validate_constraints(name, spec, ref_info, val_info[0])


def _collect_base_overrides(own, cached, dc_fields, fields, base_to_cache, frames_box):
    candidates = list(own.keys())
    if cached is not None:
        candidates.extend(k for k in cached if k not in own)
    anns = own.get('__annotations__', {})
    for name in candidates:
        if name in anns or name not in fields or name == _CONSTRAINTS_CACHE or name.startswith('__'):
            continue
        if name in own and isinstance(own[name], _IGNORED_CLASS_ATTRS):
            continue
        prev_ann, prev_mod, _ = fields[name]
        val_info, strip_attr = _extract_attr_value(own, cached, dc_fields, name)
        if val_info is not None and val_info[0] is not None:
            spec, ref_info = _compile_field_type(prev_ann, prev_mod, frames_box)
            _validate_val_info(name, spec, ref_info, val_info)
        if strip_attr:
            base_to_cache[name] = _clone_val_info(val_info)
        fields[name] = (prev_ann, prev_mod, val_info)


def _peek_mro_fields(cls, frames_box):
    fields = {}
    commit_plan = []
    for base in reversed(cls.__mro__):
        if base is object:
            continue
        own = base.__dict__
        cached = own.get(_CONSTRAINTS_CACHE)
        dc_fields = own.get('__dataclass_fields__')
        base_to_cache = {}
        declared_names = []
        for name, ann in own.get('__annotations__', {}).items():
            if name.startswith('__'):
                continue
            resolved = _resolve_ref(ann, base.__module__, frames_box)
            if _is_ignored_annotation(resolved):
                continue
            val_info, strip_attr = _extract_attr_value(own, cached, dc_fields, name)
            spec, ref_info = _compile_field_type(resolved, base.__module__, frames_box)
            _validate_val_info(name, spec, ref_info, val_info)
            if strip_attr:
                base_to_cache[name] = _clone_val_info(val_info)
            fields[name] = (resolved, base.__module__, val_info)
            declared_names.append(name)
        _collect_base_overrides(own, cached, dc_fields, fields, base_to_cache, frames_box)
        commit_plan.append((base, base_to_cache, declared_names))
    return fields, commit_plan


def _check_descriptor_conflicts(cls, field_names):
    is_slotted_dc = not _has_instance_dict(cls) and dataclasses.is_dataclass(cls)
    for base in cls.__mro__:
        if base is object:
            continue
        own = base.__dict__
        for name in field_names:
            if name in own and hasattr(own[name], '__set__'):
                if not (is_slotted_dc and isinstance(own[name], _py_types.MemberDescriptorType)):
                    raise TypeError(f'Field {name!r} on {cls.__name__} is shadowed by a slot or data descriptor')


def _commit_base(base, base_to_cache, declared_names):
    if base_to_cache and _CONSTRAINTS_CACHE not in base.__dict__:
        for name in base_to_cache:
            if name in base.__dict__:
                delattr(base, name)
        setattr(base, _CONSTRAINTS_CACHE, base_to_cache)
    own = base.__dict__
    ancestors = [a for a in base.__mro__[1:] if a is not object]
    for name in set(declared_names) | set(base_to_cache):
        if name in own and isinstance(own[name], (list, set)):
            setattr(base, name, _MutableDefaultDescriptor(own[name]))
        elif name not in own and any(
            name in a.__dict__ and not isinstance(a.__dict__[name], (_DeletedDefault, _py_types.MemberDescriptorType))
            for a in ancestors
        ):
            setattr(base, name, _DELETED_DEFAULT)


def _parse_class_node(cls, frames_box, visiting, adaptors, stack):
    if not _is_valid_schema_type(cls):
        raise TypeError(f'Expected a plain Python class, got {cls!r}')
    if not _has_instance_dict(cls) and not dataclasses.is_dataclass(cls):
        raise TypeError(f'{cls.__name__} defines __slots__ without __dict__ and cannot be hydrated via __dict__')
    visiting.add(cls)
    stack.append((cls, True))
    fields, commit_plan = _peek_mro_fields(cls, frames_box)
    _check_descriptor_conflicts(cls, fields)
    compiled_fields = []
    for name, (resolved, mod_name, val_info) in fields.items():
        spec, ref_info = _compile_field_type(resolved, mod_name, frames_box)
        compiled_fields.append((name, spec, ref_info, val_info))
        if ref_info is not None:
            sub_cls = ref_info[1]
            if sub_cls in visiting:
                raise TypeError(f'Cyclic class definition involving {sub_cls.__name__}')
            if sub_cls not in adaptors:
                stack.append((sub_cls, False))
    return compiled_fields, commit_plan


def _merge_constraint_dict(spec, cdict):
    if 'nested' in cdict and spec['type'] == 'list' and 'nested' in spec:
        spec['nested'].update(cdict['nested'])
        spec.update({k: v for k, v in cdict.items() if k != 'nested'})
    else:
        spec.update(cdict)


def _merge_field_val_info(spec, val_info):
    if val_info is None:
        return
    cdict, has_def, def_val = val_info
    if cdict is not None:
        _merge_constraint_dict(spec, cdict)
    if has_def:
        spec['default'] = def_val


def _finalize_adaptor(target, cls, compiled_fields, adaptors, used_nested_dicts):
    counter_dict, nested, mut_defaults = {}, [], []
    has_transforms, has_mut_defaults = False, False
    for name, spec, ref_info, val_info in compiled_fields:
        if ref_info is not None:
            kind, sub_cls = ref_info
            sub_ad = adaptors[sub_cls]
            sub_cd = sub_ad.counter_dict
            spec['nested'] = _copy_tree(sub_cd) if id(sub_cd) in used_nested_dicts else sub_cd
            used_nested_dicts.add(id(sub_cd))
            nested.append((name, kind, sub_ad))
            has_transforms = has_transforms or sub_ad._has_transforms
            has_mut_defaults = has_mut_defaults or sub_ad._has_mutable_defaults
        _merge_field_val_info(spec, val_info)
        if 'default' in spec and isinstance(spec['default'], (dict, list, set, _FactorySentinel)):
            mut_defaults.append((name, spec['default']))
            has_mut_defaults = True
        has_transforms = has_transforms or bool(_TRANSFORM_KEYS & spec.keys())
        counter_dict[name] = spec

    target._cls_ref = weakref.ref(cls)
    target._is_slotted = not _has_instance_dict(cls)
    target.counter_dict = counter_dict
    target._nested = tuple(nested)
    target._mutable_defaults = tuple(mut_defaults)
    target._has_mutable_defaults = has_mut_defaults
    target._has_transforms = has_transforms
    target._runner = _scale if has_transforms else _validate
    return target


def _enqueue_nested_defaults(cur, cdict, key, kind, sub_ad, stack):
    val = cur.get(key)
    if val is None:
        return
    sub_cd = cdict[key]['nested']
    if kind == 'single' and isinstance(val, dict):
        stack.append((sub_ad, sub_cd, val))
    elif kind == 'list' and isinstance(val, list):
        stack.extend((sub_ad, sub_cd, item) for item in val if isinstance(item, dict))
    elif kind == 'aso' and isinstance(val, dict):
        stack.extend((sub_ad, sub_cd, v) for v in val.values() if isinstance(v, dict))


def _detach_mutable_defaults(adaptor, root_dict):
    stack = [(adaptor, adaptor.counter_dict, root_dict)]
    while stack:
        ad, cdict, cur = stack.pop()
        for key, _ in ad._mutable_defaults:
            val = cur.get(key)
            if isinstance(val, _FactorySentinel):
                cur[key] = val.factory()
            elif val is cdict[key]['default']:
                cur[key] = _copy_tree(val)
        for key, kind, sub_ad in ad._nested:
            if sub_ad._has_mutable_defaults:
                _enqueue_nested_defaults(cur, cdict, key, kind, sub_ad, stack)
    return root_dict


def _wrap_dict(sub_cls, sub_slotted, sub_nested, d, stack):
    if not isinstance(d, dict):
        return d
    if sub_nested:
        stack.append((sub_nested, d))
    return _bind_instance_data(sub_cls, sub_slotted, d)


def _hydrate_field(cur, key, kind, sub, stack):
    val = cur.get(key)
    if val is None:
        return
    sub_cls, sub_slotted, sub_nested = sub._cls_ref(), sub._is_slotted, sub._nested
    if kind == 'single':
        cur[key] = _wrap_dict(sub_cls, sub_slotted, sub_nested, val, stack)
    elif kind == 'list' and isinstance(val, list):
        cur[key] = [_wrap_dict(sub_cls, sub_slotted, sub_nested, item, stack) for item in val]
    elif kind == 'aso' and isinstance(val, dict):
        cur[key] = {k: _wrap_dict(sub_cls, sub_slotted, sub_nested, v, stack) for k, v in val.items()}


def _unwrap_dict(v, sub_nested, stack):
    if isinstance(v, dict):
        d = dict(v)
    elif _is_plain_instance(v):
        d = _instance_to_shallow_dict(v)
    else:
        return v
    if sub_nested:
        stack.append((sub_nested, d))
    return d


def _unwrap_field(cur, key, kind, sub_nested, stack):
    val = cur.get(key)
    if val is None:
        return
    if kind == 'single':
        cur[key] = _unwrap_dict(val, sub_nested, stack)
    elif kind == 'list' and isinstance(val, list):
        cur[key] = [_unwrap_dict(v, sub_nested, stack) for v in val]
    elif kind == 'aso' and isinstance(val, dict):
        cur[key] = {k: _unwrap_dict(v, sub_nested, stack) for k, v in val.items()}


def _hydrate_with_post_init(ad, d):
    for key, kind, sub in ad._nested:
        val = d.get(key)
        if val is None:
            continue
        if kind == 'single':
            d[key] = _hydrate_with_post_init(sub, val)
        elif kind == 'list' and isinstance(val, list):
            d[key] = [_hydrate_with_post_init(sub, item) for item in val]
        elif kind == 'aso' and isinstance(val, dict):
            d[key] = {k: _hydrate_with_post_init(sub, v) for k, v in val.items()}
    inst = _bind_instance_data(ad._cls_ref(), ad._is_slotted, d)
    post_fn = getattr(inst, '__post_init__', None)
    if post_fn is not None:
        post_fn()
    return inst


def _build_adaptor_graph(adaptor_cls, cls, frames_box, mutate_class=True, call_post_init=False):
    root_target = object.__new__(adaptor_cls)
    adaptors, parsed, visiting, plans = {}, {}, set(), []
    used_nested_dicts = set()
    stack = [(cls, False)]

    while stack:
        cur_cls, ready = stack.pop()
        if cur_cls in adaptors:
            continue
        if not ready:
            fields_and_plan = _parse_class_node(cur_cls, frames_box, visiting, adaptors, stack)
            parsed[cur_cls] = fields_and_plan[0]
            plans.append(fields_and_plan[1])
        else:
            visiting.discard(cur_cls)
            target = root_target if cur_cls is cls else object.__new__(ClassAdaptor)
            fin = _finalize_adaptor(target, cur_cls, parsed[cur_cls], adaptors, used_nested_dicts)
            fin._call_post_init = call_post_init
            adaptors[cur_cls] = fin

    if mutate_class:
        for plan in plans:
            for base, base_to_cache, declared_names in plan:
                _commit_base(base, base_to_cache, declared_names)
        if not call_post_init:
            for compiled_cls, compiled_ad in adaptors.items():
                if type(compiled_ad) is ClassAdaptor:
                    _CACHE[compiled_cls] = compiled_ad
    return root_target


class ClassAdaptor(Generic[T]):
    counter_dict: Dict[str, Any]
    _cls_ref: Any
    _is_slotted: bool
    _nested: Tuple[Any, ...]
    _mutable_defaults: Tuple[Any, ...]
    _has_mutable_defaults: bool
    _has_transforms: bool
    _call_post_init: bool
    _runner: Any

    def __new__(adaptor_cls, cls: Type[T], *, mutate_class: bool = True, call_post_init: bool = False) -> 'ClassAdaptor[T]':
        if adaptor_cls is ClassAdaptor and mutate_class and not call_post_init:
            try:
                cached = _CACHE.get(cls)
            except TypeError:
                cached = None
            if cached is not None:
                return cached
        frames_box: list = []
        return _build_adaptor_graph(adaptor_cls, cls, frames_box, mutate_class=mutate_class, call_post_init=call_post_init)

    cls = property(lambda s: s._cls_ref())  # type: ignore[assignment]

    def validate(self, data: Any, handle_all_errors: bool = False) -> Dict[str, Any]:
        out = _validate(
            data if type(data) is dict else self.to_dict(data),
            self.counter_dict,
            handle_all_errors=handle_all_errors,
        )
        return _detach_mutable_defaults(self, out) if self._has_mutable_defaults else out

    def scale(self, data: Any, handle_all_errors: bool = False) -> Dict[str, Any]:
        out = _scale(
            data if type(data) is dict else self.to_dict(data),
            self.counter_dict,
            handle_all_errors=handle_all_errors,
        )
        return _detach_mutable_defaults(self, out) if self._has_mutable_defaults else out

    def _hydrate(self, validated: Dict[str, Any]) -> T:
        if self._nested:
            stack = [(self._nested, validated)]
            while stack:
                nested_specs, cur = stack.pop()
                for key, kind, sub in nested_specs:
                    _hydrate_field(cur, key, kind, sub, stack)
        return _bind_instance_data(self._cls_ref(), self._is_slotted, validated)

    def to_instance(self, data: Any, handle_all_errors: bool = False, *, call_post_init: Optional[bool] = None) -> T:
        out = self._runner(
            data if type(data) is dict else self.to_dict(data),
            self.counter_dict,
            handle_all_errors=handle_all_errors,
        )
        if self._has_mutable_defaults:
            _detach_mutable_defaults(self, out)
        use_post = self._call_post_init if call_post_init is None else call_post_init
        return _hydrate_with_post_init(self, out) if use_post else self._hydrate(out)

    __call__ = to_instance

    def to_dict(self, obj: Any) -> Dict[str, Any]:
        if isinstance(obj, dict):
            root = dict(obj)
        elif _is_plain_instance(obj):
            root = _instance_to_shallow_dict(obj)
        else:
            return obj
        if self._nested:
            stack = [(self._nested, root)]
            while stack:
                nested_specs, cur = stack.pop()
                for key, kind, sub in nested_specs:
                    _unwrap_field(cur, key, kind, sub._nested, stack)
        return root


ClassAdapter = ClassAdaptor


def _get_adaptor(cls: Type[T]) -> ClassAdaptor[T]:
    try:
        return _CACHE[cls]
    except (KeyError, TypeError):
        return ClassAdaptor(cls)


def compile_class(cls: Type[Any]) -> Dict[str, Any]:
    return _copy_tree(_get_adaptor(cls).counter_dict, materialize=True)


def validate_class(data: Any, cls: Type[Any], handle_all_errors: bool = False) -> Dict[str, Any]:
    return _get_adaptor(cls).validate(data, handle_all_errors=handle_all_errors)


def scale_class(data: Any, cls: Type[Any], handle_all_errors: bool = False) -> Dict[str, Any]:
    return _get_adaptor(cls).scale(data, handle_all_errors=handle_all_errors)


def to_instance(data: Any, cls: Type[T], handle_all_errors: bool = False, *, call_post_init: bool = False) -> T:
    return _get_adaptor(cls).to_instance(data, handle_all_errors=handle_all_errors, call_post_init=call_post_init)


def to_dict(obj: Any, cls: Optional[Type[Any]] = None) -> Dict[str, Any]:
    if cls is not None:
        return _get_adaptor(cls).to_dict(obj)
    if isinstance(obj, dict):
        return dict(obj)
    if _is_plain_instance(obj):
        return _get_adaptor(type(obj)).to_dict(obj)
    raise TypeError(f'Expected a plain instance or dict, got {type(obj).__name__}')
