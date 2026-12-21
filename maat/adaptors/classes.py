import sys
import types as _py_types
from typing import Any, ForwardRef, TypeVar, Union, get_args, get_origin, get_type_hints
from uuid import UUID

from ..maat import scale as _scale, special_arguments as _special_args, validate as _validate
from ..validations import types as _maat_types

_NONE_TYPE = type(None)
_UNION_ORIGINS = (Union, getattr(_py_types, 'UnionType', Union))
_TYPE_NAMES = {int: 'int', str: 'str', float: 'float', UUID: 'uuid', list: 'list', dict: 'dict'}
_TRANSFORM_KEYS = {'pre_transform', 'transform'}
_CONSTRAINTS_CACHE = '__maat_constraints__'
_CONTAINER_TYPES = {'list', 'dict', 'list_dicts', 'aso_array'}
_VALIDATOR_KWARGS = {'min_amount', 'max_amount', 'min_length', 'max_length', 'regex', 'choices', 'cast', 'key_regex'}
_BASE_CONSTRAINT_KEYS = _special_args | _VALIDATOR_KWARGS


def _is_nested_class(tp):
    return (
        isinstance(tp, type)
        and tp not in _TYPE_NAMES
        and tp.__name__ not in _maat_types
        and any('__annotations__' in b.__dict__ for b in tp.__mro__ if b is not object)
    )


def _resolve_ref(tp, module_name, localns):
    if isinstance(tp, ForwardRef):
        tp = tp.__forward_arg__
    if not isinstance(tp, str) or tp in _maat_types:
        return tp
    holder = type('_H', (), {'__annotations__': {'x': tp}, '__module__': module_name})
    try:
        return get_type_hints(holder, localns=localns)['x']
    except Exception as exc:
        raise TypeError(f'Unsupported or unresolved string annotation: {tp!r}') from exc


def _validate_constraints(name, spec_type, constraint_dict):
    if not constraint_dict:
        raise ValueError(
            f'Empty constraint dict {{}} on {name!r} is ambiguous; '
            "omit '= {}' or use {'default': {}} for an empty dict default"
        )
    fn = _maat_types.get(spec_type)
    code = getattr(fn, '__code__', None)
    fn_params = set(code.co_varnames[:code.co_argcount + code.co_kwonlyargcount]) if code else set()
    unknown = set(constraint_dict) - (_BASE_CONSTRAINT_KEYS | fn_params)
    if unknown:
        raise ValueError(
            f'Unknown Maat constraint keys on {name!r}: {sorted(unknown)}; '
            "wrap dictionary default values as {'default': {...}}"
        )


def _compile_list_type(args, module_name, localns):
    if not args or isinstance(args[0], TypeVar):
        return {'type': 'list'}, None
    inner = _resolve_ref(args[0], module_name, localns)
    if _is_nested_class(inner):
        return {'type': 'list_dicts'}, ('list', inner)
    inner_spec, inner_ref = _compile_field_type(inner, module_name, localns)
    if inner_ref is not None or 'nullable' in inner_spec or 'nested' in inner_spec or inner_spec['type'] in _CONTAINER_TYPES:
        raise TypeError(f'Unsupported nested list element type in Maat: {args[0]!r}')
    return {'type': 'list', 'nested': inner_spec}, None


def _compile_dict_type(args, module_name, localns):
    if not args or all(isinstance(a, TypeVar) for a in args) or args == (str, Any):
        return {'type': 'dict'}, None
    if len(args) == 2 and args[0] is str:
        val_tp = _resolve_ref(args[1], module_name, localns)
        if _is_nested_class(val_tp):
            return {'type': 'aso_array'}, ('aso', val_tp)
    raise TypeError(f'Unsupported parameterized dict annotation in Maat: dict[{args!r}]')


def _compile_field_type(tp, module_name, localns):
    tp = _resolve_ref(tp, module_name, localns)
    if isinstance(tp, str):
        return {'type': tp}, None
    origin = get_origin(tp)
    if origin in _UNION_ORIGINS:
        raw_args = get_args(tp)
        non_none = [a for a in raw_args if a is not _NONE_TYPE]
        if len(non_none) != 1 or len(non_none) == len(raw_args):
            raise TypeError(f'Only Optional[T] / T | None unions are supported, got {tp!r}')
        spec, ref_info = _compile_field_type(non_none[0], module_name, localns)
        spec['nullable'] = True
        return spec, ref_info
    if origin is list:
        return _compile_list_type(get_args(tp), module_name, localns)
    if origin is dict:
        return _compile_dict_type(get_args(tp), module_name, localns)
    if _is_nested_class(tp):
        return {'type': 'dict'}, ('single', tp)
    if tp is not bool and tp in _TYPE_NAMES:
        return {'type': _TYPE_NAMES[tp]}, None
    if isinstance(tp, type) and tp is not bool and tp.__name__ in _maat_types:
        return {'type': tp.__name__}, None
    raise TypeError(f'Unsupported field annotation: {tp!r}')


def _peek_mro_fields(cls):
    fields = {}
    for base in reversed(cls.__mro__):
        if base is object:
            continue
        own = base.__dict__
        cached = own.get(_CONSTRAINTS_CACHE)
        for name, ann in own.get('__annotations__', {}).items():
            if not name.startswith('__'):
                if cached is not None and name in cached:
                    val_info = ('constraint', dict(cached[name]))
                elif name in own and isinstance(own[name], dict):
                    val_info = ('constraint', dict(own[name]))
                elif name in own:
                    val_info = ('default', own[name])
                else:
                    val_info = None
                fields[name] = (ann, base.__module__, val_info)
    return fields


def _commit_mro_constraints(cls):
    for base in reversed(cls.__mro__):
        if base is object or _CONSTRAINTS_CACHE in base.__dict__:
            continue
        own = base.__dict__
        constraints = {}
        for name in own.get('__annotations__', ()):
            if not name.startswith('__') and name in own and isinstance(own[name], dict):
                constraints[name] = dict(own[name])
                delattr(base, name)
        setattr(base, _CONSTRAINTS_CACHE, constraints)


def _parse_class_node(cls, localns, visiting, adaptors, stack):
    if getattr(cls, '__dictoffset__', 0) == 0:
        raise TypeError(f'{cls.__name__} defines __slots__ without __dict__ and cannot be hydrated via __dict__')
    visiting.add(cls)
    stack.append((cls, True))
    compiled_fields = []
    for name, (ann, mod_name, val_info) in _peek_mro_fields(cls).items():
        spec, ref_info = _compile_field_type(ann, mod_name, localns)
        if val_info is not None and val_info[0] == 'constraint':
            _validate_constraints(name, spec['type'], val_info[1])
        compiled_fields.append((name, spec, ref_info, val_info))
        if ref_info is not None:
            sub_cls = ref_info[1]
            if sub_cls in visiting:
                raise TypeError(f'Cyclic class definition involving {sub_cls.__name__}')
            if sub_cls not in adaptors:
                stack.append((sub_cls, False))
    return compiled_fields


def _finalize_adaptor(target, cls, compiled_fields, adaptors):
    counter_dict, nested, has_transforms = {}, [], False
    for name, spec, ref_info, val_info in compiled_fields:
        if ref_info is not None:
            kind, sub_cls = ref_info
            sub_ad = adaptors[sub_cls]
            if kind == 'aso' and sub_ad._has_transforms:
                raise TypeError(f'Transforms are not supported inside Dict[str, {sub_cls.__name__}] (aso_array)')
            spec['nested'] = sub_ad.counter_dict
            nested.append((name, kind, sub_ad))
            has_transforms = has_transforms or sub_ad._has_transforms
        if val_info is not None:
            if val_info[0] == 'constraint':
                spec.update(val_info[1])
            else:
                spec['default'] = val_info[1]
        has_transforms = has_transforms or bool(_TRANSFORM_KEYS & spec.keys())
        counter_dict[name] = spec

    target.cls = cls
    target.counter_dict = counter_dict
    target._nested = tuple(nested)
    target._has_transforms = has_transforms
    target._runner = _scale if has_transforms else _validate
    return target


def _hydrate_field(cur, key, kind, sub, stack):
    val = cur.get(key)
    if val is None:
        return
    sub_cls, sub_nested = sub.cls, sub._nested
    if kind == 'single':
        inst = object.__new__(sub_cls)
        inst.__dict__ = val
        cur[key] = inst
        if sub_nested:
            stack.append((sub_nested, val))
    elif kind == 'list':
        items = []
        for item in val:
            inst = object.__new__(sub_cls)
            inst.__dict__ = item
            items.append(inst)
            if sub_nested:
                stack.append((sub_nested, item))
        cur[key] = items
    else:
        mapped = {}
        for k, v in val.items():
            inst = object.__new__(sub_cls)
            inst.__dict__ = v
            mapped[k] = inst
            if sub_nested:
                stack.append((sub_nested, v))
        cur[key] = mapped


def _unwrap_field(cur, key, kind, sub_nested, stack):
    val = cur.get(key)
    if val is None:
        return
    if kind == 'single':
        d = dict(val if isinstance(val, dict) else val.__dict__)
        cur[key] = d
        if sub_nested:
            stack.append((sub_nested, d))
    elif kind == 'list':
        items = [dict(v if isinstance(v, dict) else v.__dict__) for v in val]
        cur[key] = items
        if sub_nested:
            for d in items:
                stack.append((sub_nested, d))
    else:
        mapped = {k: dict(v if isinstance(v, dict) else v.__dict__) for k, v in val.items()}
        cur[key] = mapped
        if sub_nested:
            for d in mapped.values():
                stack.append((sub_nested, d))


class ClassAdaptor:
    def __init__(self, cls, _localns=None):
        if _localns is None:
            _localns = sys._getframe(1).f_locals
        adaptors, parsed, visiting, touched = {}, {}, set(), []
        stack = [(cls, False)]

        while stack:
            cur_cls, ready = stack.pop()
            if cur_cls in adaptors:
                continue
            if not ready:
                touched.append(cur_cls)
                parsed[cur_cls] = _parse_class_node(cur_cls, _localns, visiting, adaptors, stack)
            else:
                visiting.discard(cur_cls)
                target = self if cur_cls is cls else object.__new__(ClassAdaptor)
                adaptors[cur_cls] = _finalize_adaptor(target, cur_cls, parsed[cur_cls], adaptors)

        for touched_cls in touched:
            _commit_mro_constraints(touched_cls)

    def validate(self, data):
        return _validate(data if type(data) is dict else self.to_dict(data), self.counter_dict)

    def scale(self, data):
        return _scale(data if type(data) is dict else self.to_dict(data), self.counter_dict)

    def _hydrate(self, validated):
        root = object.__new__(self.cls)
        root.__dict__ = validated
        if self._nested:
            stack = [(self._nested, validated)]
            while stack:
                nested_specs, cur = stack.pop()
                for key, kind, sub in nested_specs:
                    _hydrate_field(cur, key, kind, sub, stack)
        return root

    def to_instance(self, data):
        return self._hydrate(self._runner(data if type(data) is dict else self.to_dict(data), self.counter_dict))

    __call__ = to_instance

    def to_dict(self, obj):
        if not isinstance(obj, dict):
            if not hasattr(obj, '__dict__'):
                return obj
            obj = obj.__dict__
        root = dict(obj)
        if self._nested:
            stack = [(self._nested, root)]
            while stack:
                nested_specs, cur = stack.pop()
                for key, kind, sub in nested_specs:
                    _unwrap_field(cur, key, kind, sub._nested, stack)
        return root


def compile_class(cls):
    return ClassAdaptor(cls, _localns=sys._getframe(1).f_locals).counter_dict
