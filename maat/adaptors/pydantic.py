import copy
import dataclasses
from datetime import date, datetime, time
import enum
from functools import cached_property
import inspect
import json
import sys
from typing import Any, Callable, ClassVar, Dict, Generic, Iterable, Iterator, List, Optional, Set, Tuple, Type, TypeVar, Union, get_origin
from uuid import UUID
import weakref

from ..exceptions import Invalid
from ..maat import scale as _scale, validate as _validate
from . import _pydantic_types as _pt
from ._pydantic_types import _PydFieldError, _apply_constraint_meta, _compile_pyd_type, _eval_item_spec, _spec_to_json_schema
from .classes import (
    _CONSTRAINTS_CACHE,
    _IGNORED_CLASS_ATTRS,
    _TRANSFORM_KEYS,
    _FactorySentinel,
    _MutableDefaultDescriptor,
    _bind_instance_data,
    _commit_base,
    _copy_tree,
    _has_instance_dict,
    _instance_to_shallow_dict,
    _is_ignored_annotation,
    _is_plain_instance,
    _is_valid_schema_type,
    _parse_dc_field,
    _resolve_ref,
)

T = TypeVar('T')

_PYDANTIC_CACHE: 'weakref.WeakKeyDictionary[type, PydanticAdapter[Any]]' = weakref.WeakKeyDictionary()
_FIELDS_SET: 'Dict[int, Tuple[weakref.ref[Any], frozenset]]' = {}
_EXTRA_DATA: 'Dict[int, Tuple[weakref.ref[Any], Dict[str, Any]]]' = {}


class _ValidationInfo:
    __slots__ = ('context', 'field_name')

    def __init__(self, field_name: Optional[str] = None, context: Any = None):
        self.field_name = field_name
        self.context = context


_DEFAULT_INFO = _ValidationInfo()


def ConfigDict(**kwargs: Any) -> Dict[str, Any]:  # noqa: N802
    return dict(kwargs)


def _record_fields_set(inst: Any, keys: frozenset) -> None:
    oid = id(inst)
    try:
        ref = weakref.ref(inst, lambda _r, i=oid: _FIELDS_SET.pop(i, None))
    except TypeError:
        return
    _FIELDS_SET[oid] = (ref, keys)


def _lookup_fields_set(inst: Any) -> Optional[frozenset]:
    entry = _FIELDS_SET.get(id(inst))
    return entry[1] if (entry is not None and entry[0]() is inst) else None


def _get_or_init_extra_dict(inst: Any, initial: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    oid = id(inst)
    entry = _EXTRA_DATA.get(oid)
    if entry is not None and entry[0]() is inst:
        return entry[1]
    store = dict(initial) if initial else {}
    ref = weakref.ref(inst, lambda _r, i=oid: _EXTRA_DATA.pop(i, None))
    _EXTRA_DATA[oid] = (ref, store)
    return store


def _lookup_extra_live(inst: Any) -> Optional[Dict[str, Any]]:
    entry = _EXTRA_DATA.get(id(inst))
    return entry[1] if (entry is not None and entry[0]() is inst) else None


def _is_real_dataclass(cls: type) -> bool:
    return any('__dataclass_params__' in b.__dict__ for b in cls.__mro__)


def _json_safe_err_val(val: Any) -> Any:
    if isinstance(val, (str, int, float, bool)) or val is None:
        return val
    if isinstance(val, (list, tuple)):
        return [_json_safe_err_val(x) for x in val]
    if isinstance(val, dict):
        return {str(k): _json_safe_err_val(v) for k, v in val.items()}
    return str(val)


def _compact_or_indented_json(obj: Any, indent: Optional[int]) -> str:
    seps = (',', ':') if indent is None else None
    return json.dumps(obj, indent=indent, separators=seps)


class ValidationError(Invalid, ValueError):
    def __init__(self, message: str, errors: List[Dict[str, Any]], title: str = 'ValidationError'):
        super().__init__(message)
        self.title = title
        self._errors = errors

    def errors(
        self,
        *,
        include_url: bool = False,
        include_context: bool = True,
        include_input: bool = True,
    ) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for err in self._errors:
            item = dict(err)
            if not include_context:
                item.pop('ctx', None)
            elif 'ctx' in item:
                item['ctx'] = dict(item['ctx'])
            if not include_input:
                item.pop('input', None)
            out.append(item)
        return out

    def error_count(self) -> int:
        return len(self._errors)

    def json(
        self,
        *,
        indent: Optional[int] = None,
        include_url: bool = False,
        include_context: bool = True,
        include_input: bool = True,
    ) -> str:
        raw_list = self.errors(include_url=include_url, include_context=include_context, include_input=include_input)
        serializable = [{k: (list(v) if k == 'loc' else _json_safe_err_val(v)) for k, v in e.items()} for e in raw_list]
        return _compact_or_indented_json(serializable, indent)


class FieldInfo:
    def __init__(
        self,
        annotation: Any,
        default: Any = dataclasses.MISSING,
        default_factory: Any = dataclasses.MISSING,
        optional: bool = False,
        alias: Optional[str] = None,
        frozen: bool = False,
        description: Optional[str] = None,
        title: Optional[str] = None,
        examples: Optional[List[Any]] = None,
    ):
        self.annotation = annotation
        self.default = default
        self.default_factory = default_factory
        self._optional = optional
        self.alias = alias
        self.frozen = frozen
        self.description = description
        self.title = title
        self.examples = examples

    def is_required(self) -> bool:
        return not self._optional and self.default is dataclasses.MISSING and self.default_factory is dataclasses.MISSING

    def __repr__(self) -> str:
        ann_name = self.annotation.__name__ if isinstance(self.annotation, type) else str(self.annotation)
        parts = [f'annotation={ann_name}', f'required={self.is_required()}']
        if self.default is not dataclasses.MISSING:
            parts.append(f'default={self.default!r}')
        if self.default_factory is not dataclasses.MISSING:
            fac_name = getattr(self.default_factory, '__name__', repr(self.default_factory))
            parts.append(f'default_factory={fac_name}')
        if self.alias is not None:
            parts.append(f'alias={self.alias!r}')
        if self.frozen:
            parts.append('frozen=True')
        return f"FieldInfo({', '.join(parts)})"


def Field(  # noqa: N802
    default: Any = dataclasses.MISSING,
    *,
    default_factory: Any = dataclasses.MISSING,
    alias: Optional[str] = None,
    strict: Optional[bool] = None,
    frozen: Optional[bool] = None,
    coerce_numbers_to_str: Optional[bool] = None,
    min_length: Optional[int] = None,
    max_length: Optional[int] = None,
    pattern: Optional[str] = None,
    regex: Optional[str] = None,
    ge: Optional[Union[int, float]] = None,
    gt: Optional[Union[int, float]] = None,
    le: Optional[Union[int, float]] = None,
    lt: Optional[Union[int, float]] = None,
    multiple_of: Optional[Union[int, float]] = None,
    allow_inf_nan: Optional[bool] = None,
    choices: Optional[List[Any]] = None,
    cast: Optional[bool] = None,
    optional: Optional[bool] = None,
    description: Optional[str] = None,
    title: Optional[str] = None,
    examples: Optional[List[Any]] = None,
) -> Any:
    if default is Ellipsis:
        default = dataclasses.MISSING
    maat_compat = {
        k: v for k, v in (
            ('min_length', min_length),
            ('max_length', max_length),
            ('regex', pattern if pattern is not None else regex),
            ('min_amount', ge),
            ('max_amount', le),
            ('choices', choices),
            ('cast', cast),
            ('optional', optional),
        ) if v is not None
    }
    pyd_constraints = {
        k: v for k, v in (
            ('strict', strict),
            ('coerce_numbers_to_str', coerce_numbers_to_str),
            ('min_length', min_length),
            ('max_length', max_length),
            ('pattern', pattern if pattern is not None else regex),
            ('ge', ge),
            ('gt', gt),
            ('le', le),
            ('lt', lt),
            ('multiple_of', multiple_of),
            ('allow_inf_nan', allow_inf_nan),
            ('choices', tuple(choices) if choices is not None else None),
            ('optional', optional),
        ) if v is not None
    }
    pyd_meta = {
        k: v for k, v in (
            ('alias', alias),
            ('frozen', frozen),
            ('description', description),
            ('title', title),
            ('examples', examples),
        ) if v is not None
    }
    metadata = {'maat': maat_compat, 'pyd_constraints': pyd_constraints, 'pydantic': pyd_meta}
    if default_factory is not dataclasses.MISSING:
        return dataclasses.field(default_factory=default_factory, metadata=metadata)
    if default is not dataclasses.MISSING:
        return dataclasses.field(default=default, metadata=metadata)
    return dataclasses.field(metadata=metadata)


def _accepts_info_arg(fn: Any, min_args_with_info: int) -> bool:
    sig = inspect.signature(fn)
    pos = [p for p in sig.parameters.values() if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
    has_var = any(p.kind == p.VAR_POSITIONAL for p in sig.parameters.values())
    return has_var or len(pos) >= min_args_with_info


def field_validator(*fields: str, mode: str = 'after') -> Callable[[Any], Any]:
    def decorator(fn: Any) -> Any:
        raw_fn = fn.__func__ if isinstance(fn, (classmethod, staticmethod)) else fn
        setattr(raw_fn, '__maat_field_validator__', (tuple(fields), mode, _accepts_info_arg(raw_fn, 3)))
        return classmethod(raw_fn)

    return decorator


def model_validator(*, mode: str = 'after') -> Callable[[Any], Any]:
    def decorator(fn: Any) -> Any:
        is_cm = isinstance(fn, classmethod) or mode == 'before'
        raw_fn = fn.__func__ if isinstance(fn, (classmethod, staticmethod)) else fn
        needs_info = _accepts_info_arg(raw_fn, 3 if mode == 'before' else 2)
        setattr(raw_fn, '__maat_model_validator__', (mode, needs_info))
        return classmethod(raw_fn) if is_cm else raw_fn

    return decorator


def _apply_v1_config_cls(cfg: Dict[str, Any], v1_cfg: type) -> None:
    for k in tuple(cfg.keys()):
        if hasattr(v1_cfg, k):
            cfg[k] = getattr(v1_cfg, k)
    if getattr(v1_cfg, 'allow_population_by_field_name', False):
        cfg['populate_by_name'] = True
    if getattr(v1_cfg, 'anystr_strip_whitespace', False):
        cfg['str_strip_whitespace'] = True
    if getattr(v1_cfg, 'orm_mode', False):
        cfg['from_attributes'] = True


def _read_model_config(cls: type) -> Dict[str, Any]:
    cfg: Dict[str, Any] = {
        'extra': 'ignore',
        'strict': False,
        'str_strip_whitespace': False,
        'coerce_numbers_to_str': False,
        'frozen': False,
        'populate_by_name': False,
        'from_attributes': False,
        'loc_by_alias': True,
        'alias_generator': None,
    }
    for base in reversed(cls.__mro__):
        if base is object:
            continue
        v1_cfg = base.__dict__.get('Config')
        if isinstance(v1_cfg, type):
            _apply_v1_config_cls(cfg, v1_cfg)
        mc = base.__dict__.get('model_config')
        if isinstance(mc, dict):
            cfg.update(mc)
            if mc.get('validate_by_name'):
                cfg['populate_by_name'] = True
    return cfg


def _collect_validators(cls: type):
    model_before: List[Tuple[Any, bool]] = []
    field_vals: Dict[str, List[Tuple[str, Any, bool]]] = {}
    model_after: List[Tuple[Any, bool]] = []
    seen: Set[Any] = set()
    for base in reversed(cls.__mro__):
        if base is object:
            continue
        for attr_val in base.__dict__.values():
            raw_fn = attr_val.__func__ if isinstance(attr_val, (classmethod, staticmethod)) else attr_val
            if not callable(raw_fn) or raw_fn in seen:
                continue
            fv = getattr(raw_fn, '__maat_field_validator__', None)
            if fv is not None:
                seen.add(raw_fn)
                fnames, fmode, finfo = fv
                for fn_name in fnames:
                    field_vals.setdefault(fn_name, []).append((fmode, raw_fn, finfo))
            mv = getattr(raw_fn, '__maat_model_validator__', None)
            if mv is not None:
                seen.add(raw_fn)
                mmode, minfo = mv
                (model_before if mmode == 'before' else model_after).append((raw_fn, minfo))
    return model_before, field_vals, model_after


def _extract_dc_or_field_obj(dcf: dataclasses.Field, strip: bool):
    meta = dcf.metadata or {}
    cdict = dict(meta.get('pyd_constraints') or meta.get('maat') or meta)
    pyd_meta = dict(meta.get('pydantic') or {})
    _, has_def, def_val = _parse_dc_field(dcf)
    return cdict, pyd_meta, has_def, def_val, dcf.default, dcf.default_factory, strip


def _extract_pyd_field_attr(
    own: Dict[str, Any],
    cached: Optional[Dict[str, Any]],
    dc_fields: Optional[Dict[str, Any]],
    name: str,
    is_bm: bool,
):
    if dc_fields and name in dc_fields:
        return _extract_dc_or_field_obj(dc_fields[name], False)
    if name in own:
        val = own[name]
        if val is Ellipsis:
            return {}, {}, False, None, dataclasses.MISSING, dataclasses.MISSING, True
        if isinstance(val, dataclasses.Field):
            return _extract_dc_or_field_obj(val, True)
        if isinstance(val, _MutableDefaultDescriptor):
            cp = _copy_tree(val._val)
            return {}, {}, True, cp, cp, dataclasses.MISSING, False
        if isinstance(val, dict):
            has_d = 'default' in val
            dv = _copy_tree(val['default']) if has_d else None
            cdict = {k: v for k, v in val.items() if k != 'default'}
            return cdict, {}, has_d, dv, (dv if has_d else dataclasses.MISSING), dataclasses.MISSING, True
        if not isinstance(val, _IGNORED_CLASS_ATTRS):
            cp = _copy_tree(val)
            return {}, {}, True, cp, cp, dataclasses.MISSING, is_bm
    if cached and name in cached:
        raw_c, has_def, def_val = cached[name]
        cdict = dict(raw_c) if isinstance(raw_c, dict) else {}
        if not has_def and 'default' in cdict:
            has_def, def_val = True, _copy_tree(cdict.pop('default'))
        raw_def = def_val if has_def else dataclasses.MISSING
        return cdict, {}, has_def, def_val, raw_def, dataclasses.MISSING, False
    return {}, {}, False, None, dataclasses.MISSING, dataclasses.MISSING, False


def _gather_mro_pyd_fields(cls: type, frames_box: List[Any]):
    fields: Dict[str, Any] = {}
    commit_plan = []
    is_bm = issubclass(cls, BaseModel)
    for base in reversed(cls.__mro__):
        if base is object:
            continue
        own = base.__dict__
        saved_pyd = own.get('__maat_pyd_fields__')
        if saved_pyd is not None and base is not cls:
            fields.update(saved_pyd)
            continue
        cached = own.get(_CONSTRAINTS_CACHE)
        dc_fields = own.get('__dataclass_fields__') or None
        to_strip: Dict[str, Any] = {}
        declared: List[str] = []
        for name, ann in own.get('__annotations__', {}).items():
            if name == 'model_config' or name.startswith('__') or (is_bm and name.startswith('_')):
                continue
            resolved = _resolve_ref(ann, base.__module__, frames_box)
            if _is_ignored_annotation(resolved) or resolved is ClassVar or get_origin(resolved) is ClassVar:
                continue
            extracted = _extract_pyd_field_attr(own, cached, dc_fields, name, is_bm)
            cdict, pyd_meta, has_def, def_val, raw_def, raw_fac, strip = extracted
            if strip:
                to_strip[name] = (dict(cdict) or None, has_def, _copy_tree(def_val) if has_def else None)
            fields[name] = (ann, resolved, base.__module__, cdict, pyd_meta, has_def, def_val, raw_def, raw_fac)
            declared.append(name)
        commit_plan.append((base, to_strip, declared))
    return fields, commit_plan


def _normalize_json_out(val: Any) -> Any:
    if isinstance(val, dict):
        return {str(k): _normalize_json_out(v) for k, v in val.items()}
    if isinstance(val, (list, tuple, set, frozenset)):
        return [_normalize_json_out(x) for x in val]
    if isinstance(val, enum.Enum):
        return _normalize_json_out(val.value)
    if isinstance(val, (bytes, bytearray)):
        return bytes(val).decode('utf-8', 'replace')
    if isinstance(val, UUID):
        return str(val)
    if isinstance(val, (datetime, date, time)):
        iso = val.isoformat()
        return (iso[:-6] + 'Z') if iso.endswith('+00:00') else iso
    return val


def _format_validation_message(title: str, errors: List[Dict[str, Any]]) -> str:
    lines = [f'{len(errors)} validation error{"s" if len(errors) != 1 else ""} for {title}']
    for e in errors:
        loc_str = '.'.join(str(x) for x in e['loc']) or '__root__'
        in_v = e.get('input')
        detail = f"type={e['type']}, input_value={in_v!r}, input_type={type(in_v).__name__}"
        lines.append(f"{loc_str}\n  {e['msg']} [{detail}]")
    return '\n'.join(lines)


def _call_field_validator(fn: Any, needs_info: bool, cls: type, val: Any, fname: str) -> Any:
    try:
        return fn(cls, val, _ValidationInfo(fname)) if needs_info else fn(cls, val)
    except (ValueError, AssertionError) as exc:
        if isinstance(exc, ValidationError):
            e0 = exc.errors()[0]
            raise _PydFieldError(e0['type'], e0['msg'], e0.get('input', val), e0.get('ctx'), tuple(e0['loc'])) from exc
        msg = f'Value error, {exc}' if isinstance(exc, ValueError) else f'Assertion failed, {exc}'
        err_tp = 'value_error' if isinstance(exc, ValueError) else 'assertion_error'
        raise _PydFieldError(err_tp, msg, val, {'error': exc}) from exc


def _resolve_field_alias(fname: str, pyd_meta: Dict[str, Any], alias_gen: Any) -> Optional[str]:
    if 'alias' in pyd_meta:
        return pyd_meta['alias']
    if alias_gen is not None:
        generated = alias_gen(fname)
        if not isinstance(generated, str):
            raise TypeError(f'alias_generator {alias_gen!r} must return str, not {type(generated)}')
        return generated
    return None


def _clone_cdict_with_strict(cdict: Dict[str, Dict[str, Any]], strict_val: bool) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for k, spec in cdict.items():
        ns = {**spec, 'strict': strict_val}
        if 'item_spec' in ns:
            ns['item_spec'] = {**ns['item_spec'], 'strict': strict_val}
        if 'val_spec' in ns:
            ns['val_spec'] = {**ns['val_spec'], 'strict': strict_val}
        if 'key_spec' in ns:
            ns['key_spec'] = {**ns['key_spec'], 'strict': strict_val}
        out[k] = ns
    return out


class _StandaloneTypeEngine:
    def __init__(self, tp: Any):
        self._tp = tp
        self._title = getattr(tp, '__name__', str(tp))
        frames: List[Any] = []
        default_cfg = {'strict': False, 'str_strip_whitespace': False, 'coerce_numbers_to_str': False}
        spec, sub_pa, _ = _compile_pyd_type(tp, getattr(tp, '__module__', '__main__'), frames, default_cfg, PydanticAdapter)
        if sub_pa is not None:
            spec['sub_pa'] = sub_pa
        self._spec = spec
        self._sub_pa = sub_pa

    def validate_python(self, data: Any, *, strict: Optional[bool] = None) -> Any:
        try:
            return _eval_item_spec(data, self._spec, strict_override=strict)
        except _PydFieldError as exc:
            errs = [exc.to_dict(())]
            raise ValidationError(_format_validation_message(self._title, errs), errors=errs, title=self._title) from exc

    def dump_python(self, val: Any, *, mode: str = 'python', **kw: Any) -> Any:
        if self._sub_pa is not None and val is not None:
            return self._sub_pa.dump_python(val, mode=mode, **kw)
        if isinstance(val, list) and 'item_spec' in self._spec and self._spec['item_spec'].get('sub_pa') is not None:
            spa = self._spec['item_spec']['sub_pa']
            return [spa.dump_python(x, mode=mode, **kw) for x in val]
        if isinstance(val, dict) and 'val_spec' in self._spec and self._spec['val_spec'].get('sub_pa') is not None:
            spa = self._spec['val_spec']['sub_pa']
            return {(str(k) if mode == 'json' else k): spa.dump_python(v, mode=mode, **kw) for k, v in val.items()}
        return _normalize_json_out(val) if mode == 'json' else val

    def json_schema(self, by_alias: bool = True, _strict_tool: bool = False) -> Dict[str, Any]:
        return _spec_to_json_schema(self._spec, self._sub_pa, None, by_alias, _strict_tool)


class PydanticAdapter(Generic[T]):
    def __new__(adapter_cls, tp: Any) -> 'PydanticAdapter[T]':
        is_cls = isinstance(tp, type) and _is_valid_schema_type(tp) and tp not in _pt._DIRECT_TYPE_MAP and not issubclass(tp, enum.Enum)
        if adapter_cls is PydanticAdapter and is_cls:
            cached = _PYDANTIC_CACHE.get(tp)
            if cached is not None:
                return cached
        inst = object.__new__(adapter_cls)
        if is_cls:
            if adapter_cls is PydanticAdapter:
                _PYDANTIC_CACHE[tp] = inst
            inst._standalone = None
            inst._init_for_class(tp)
        else:
            inst._standalone = _StandaloneTypeEngine(tp)
        return inst

    def _init_for_class(self, cls: Type[T]) -> None:
        has_d = _has_instance_dict(cls)
        if not has_d and not _is_real_dataclass(cls):
            raise TypeError(f'{cls.__name__} defines __slots__ without __dict__')
        self._cls_ref = weakref.ref(cls)
        self._is_slotted = not has_d
        cfg = _read_model_config(cls)
        self._config = cfg
        self._extra_mode = cfg['extra']
        self._frozen = bool(cfg['frozen'])
        self._populate_by_name = bool(cfg['populate_by_name'])
        self._from_attributes = bool(cfg['from_attributes'])
        self._loc_by_alias = bool(cfg['loc_by_alias'])

        frames_box: List[Any] = []
        raw_fields, commit_plan = _gather_mro_pyd_fields(cls, frames_box)
        if '__maat_pyd_fields__' not in cls.__dict__:
            setattr(cls, '__maat_pyd_fields__', dict(raw_fields))
        for base, to_strip, declared in commit_plan:
            _commit_base(base, to_strip, declared)
        self._compile_class_fields(cls, raw_fields, cfg, frames_box)

    def _compile_class_fields(self, cls: type, raw_fields: Dict[str, Any], cfg: Dict[str, Any], frames_box: List[Any]) -> None:
        cdict: Dict[str, Dict[str, Any]] = {}
        sub_models: Dict[str, PydanticAdapter[Any]] = {}
        mut_defaults: List[Tuple[str, Any]] = []
        field_infos: Dict[str, FieldInfo] = {}
        field_metas: Dict[str, Dict[str, Any]] = {}
        alias_to_field: Dict[str, str] = {}
        field_to_alias: Dict[str, str] = {}
        frozen_fields: Set[str] = set()
        has_transforms = False
        alias_gen = cfg.get('alias_generator')

        for fname, entry in raw_fields.items():
            ann, resolved, mod_name, c_over, raw_pmeta, has_def, def_val, raw_def, raw_fac = entry
            spec, sub_pa, ann_pmeta = _compile_pyd_type(resolved, mod_name, frames_box, cfg, PydanticAdapter)
            pyd_meta = {**ann_pmeta, **raw_pmeta}
            if c_over:
                _apply_constraint_meta(spec, c_over)
            if has_def:
                spec['default'] = def_val
                if isinstance(def_val, (dict, list, set, _FactorySentinel)):
                    mut_defaults.append((fname, def_val))
            if sub_pa is not None:
                sub_models[fname] = sub_pa
                has_transforms = has_transforms or sub_pa._has_transforms
            has_transforms = has_transforms or bool(_TRANSFORM_KEYS & spec.keys())
            cdict[fname] = spec
            field_metas[fname] = pyd_meta
            if pyd_meta.get('frozen'):
                frozen_fields.add(fname)
            alias = _resolve_field_alias(fname, pyd_meta, alias_gen)
            if alias:
                alias_to_field[alias] = fname
                field_to_alias[fname] = alias
            field_infos[fname] = FieldInfo(
                annotation=ann, default=raw_def, default_factory=raw_fac, optional=bool(spec.get('optional')),
                alias=alias, frozen=bool(pyd_meta.get('frozen')), description=pyd_meta.get('description'),
                title=pyd_meta.get('title'), examples=pyd_meta.get('examples'),
            )

        self._counter_dict = cdict
        self._strict_cdicts: Dict[bool, Dict[str, Dict[str, Any]]] = {}
        self._allowed_keys = frozenset(cdict.keys())
        self._frozen_fields = frozenset(frozen_fields)
        self._sub_models = sub_models
        self._mutable_defaults = tuple(mut_defaults)
        self._has_mutable_defaults = bool(mut_defaults) or any(s._has_mutable_defaults for s in sub_models.values())
        self._has_transforms = has_transforms
        self._runner = _scale if has_transforms else _validate
        self._model_fields = field_infos
        self._field_metas = field_metas
        self._alias_to_field = alias_to_field
        self._field_to_alias = field_to_alias
        self._has_aliases = bool(alias_to_field)

        mb, fv, ma = _collect_validators(cls)
        self._model_before = tuple(mb)
        self._field_validators = fv
        self._model_after = tuple(ma)
        self._has_hooks = bool(mb or fv or ma) or any(s._has_hooks for s in sub_models.values())

    @property
    def cls(self) -> Type[T]:
        return self._cls_ref()  # type: ignore[return-value]

    @property
    def model_fields(self) -> Dict[str, FieldInfo]:
        return dict(self._model_fields)

    def _remap_single_key(
        self,
        k: str,
        v: Any,
        mapped: Dict[str, Any],
        extras: Dict[str, Any],
        set_names: Set[str],
    ) -> None:
        if k in self._alias_to_field:
            fn = self._alias_to_field[k]
            if fn in mapped and self._extra_mode == 'forbid':
                mapped[k] = v
            else:
                mapped[fn] = v
                set_names.add(fn)
        elif k in self._allowed_keys and (not self._has_aliases or k not in self._field_to_alias or self._populate_by_name):
            if k not in mapped:
                mapped[k] = v
                set_names.add(k)
            elif self._extra_mode == 'forbid':
                mapped[f'__dup__{k}'] = v
        elif self._extra_mode == 'forbid':
            mapped[k] = v
        elif self._extra_mode == 'allow':
            extras[k] = v

    def _remap_input_dict(self, raw: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any], Set[str]]:
        if not self._has_aliases and self._extra_mode == 'forbid':
            return raw, {}, set(raw.keys())
        if not self._has_aliases and self._extra_mode == 'ignore' and raw.keys() <= self._allowed_keys:
            return raw, {}, set(raw.keys())
        mapped: Dict[str, Any] = {}
        extras: Dict[str, Any] = {}
        set_names: Set[str] = set()
        for k, v in raw.items():
            self._remap_single_key(k, v, mapped, extras, set_names)
        return mapped, extras, set_names

    def _detach_defaults(self, validated: Dict[str, Any]) -> None:
        for fname, _ in self._mutable_defaults:
            val = validated.get(fname)
            if isinstance(val, _FactorySentinel):
                validated[fname] = val.factory()
            elif val is self._counter_dict[fname].get('default'):
                validated[fname] = _copy_tree(val)
        for fname, sub_pa in self._sub_models.items():
            sub_val = validated.get(fname)
            if isinstance(sub_val, dict) and sub_pa._has_mutable_defaults:
                sub_pa._detach_defaults(sub_val)

    def _apply_before_hooks(self, raw_data: Any) -> Any:
        cls = self.cls
        cur = raw_data
        for mv_fn, needs_info in self._model_before:
            try:
                cur = mv_fn(cls, cur, _DEFAULT_INFO) if needs_info else mv_fn(cls, cur)
            except (ValueError, AssertionError) as exc:
                raise Invalid(str(exc)) from exc
        if isinstance(cur, dict) and self._field_validators:
            copied = False
            for fname, fhooks in self._field_validators.items():
                if fname in cur:
                    for fmode, fn, finfo in fhooks:
                        if fmode == 'before':
                            if not copied:
                                cur = dict(cur)
                                copied = True
                            cur[fname] = _call_field_validator(fn, finfo, cls, cur[fname], fname)
        return cur

    def _apply_after_field_hooks(self, validated: Dict[str, Any]) -> None:
        cls = self.cls
        for fname, fhooks in self._field_validators.items():
            if fname in validated:
                for fmode, fn, finfo in fhooks:
                    if fmode == 'after':
                        validated[fname] = _call_field_validator(fn, finfo, cls, validated[fname], fname)

    def _assign_target_data(self, validated: Dict[str, Any], target: Any) -> T:
        if target is None:
            return _bind_instance_data(self.cls, self._is_slotted, validated)
        if not self._is_slotted:
            object.__setattr__(target, '__dict__', validated)
        else:
            for k, v in validated.items():
                object.__setattr__(target, k, v)
        return target

    def _hydrate_dict(
        self,
        validated: Dict[str, Any],
        raw_keys: frozenset,
        extras: Dict[str, Any],
        preserved_subs: Optional[Dict[str, Any]] = None,
        target: Any = None,
    ) -> T:
        if self._field_validators:
            self._apply_after_field_hooks(validated)
        for fname, sub_pa in self._sub_models.items():
            if preserved_subs and fname in preserved_subs:
                validated[fname] = preserved_subs[fname]
            else:
                sub_v = validated.get(fname)
                if isinstance(sub_v, dict):
                    validated[fname] = sub_pa._hydrate_dict(sub_v, frozenset(sub_v.keys()), {})
        inst = self._assign_target_data(validated, target)
        if self._extra_mode == 'allow' and not self._is_slotted:
            _get_or_init_extra_dict(inst, extras)
        _record_fields_set(inst, raw_keys)
        for ma_fn, needs_info in self._model_after:
            res = ma_fn(inst, _DEFAULT_INFO) if needs_info else ma_fn(inst)
            if res is not None:
                inst = res
        return inst

    def _loc_key(self, fname: str, raw_dict: Dict[str, Any]) -> str:
        if not self._loc_by_alias:
            return fname
        alias = self._field_to_alias.get(fname)
        if alias and (alias in raw_dict or fname not in raw_dict or not self._populate_by_name):
            return alias
        return fname

    def _find_forbidden_extra_keys(self, cur: Dict[str, Any]) -> List[str]:
        bad_keys: List[str] = []
        for k in cur:
            if k in self._alias_to_field:
                continue
            if k in self._allowed_keys:
                alias = self._field_to_alias.get(k)
                if alias is None or (self._populate_by_name and alias not in cur):
                    continue
            bad_keys.append(k)
        return bad_keys

    def _collect_errors(
        self,
        raw_data: Any,
        prefix: Tuple[Union[str, int], ...],
        strict_override: Optional[bool] = None,
        from_attributes: Optional[bool] = None,
    ) -> List[Dict[str, Any]]:
        errors: List[Dict[str, Any]] = []
        cls = self.cls
        cur = raw_data
        for mv_fn, needs_info in self._model_before:
            try:
                cur = mv_fn(cls, cur, _DEFAULT_INFO) if needs_info else mv_fn(cls, cur)
            except (ValueError, AssertionError) as exc:
                if isinstance(exc, ValidationError):
                    return [{**e, 'loc': (*prefix, *e['loc'])} for e in exc.errors()]
                msg = f'Value error, {exc}' if isinstance(exc, ValueError) else f'Assertion failed, {exc}'
                tp = 'value_error' if isinstance(exc, ValueError) else 'assertion_error'
                return [{'type': tp, 'loc': prefix, 'msg': msg, 'input': raw_data, 'ctx': {'error': exc}}]

        if not isinstance(cur, dict):
            extracted = self._try_extract_object_dict(cur, from_attributes)
            if extracted is not None:
                cur = extracted
            else:
                return [{'type': 'model_type', 'loc': prefix, 'msg': f'Input should be a valid dictionary or instance of {cls.__name__}', 'input': cur}]

        mapped, _, _ = self._remap_input_dict(cur)
        self._collect_field_errors(cur, mapped, prefix, errors, strict_override)
        if self._extra_mode == 'forbid':
            for k in self._find_forbidden_extra_keys(cur):
                errors.append({'type': 'extra_forbidden', 'loc': (*prefix, k), 'msg': 'Extra inputs are not permitted', 'input': cur[k]})
        return errors

    def _run_field_hooks_safe(
        self,
        fname: str,
        val: Any,
        mode: str,
        loc: Tuple[Union[str, int], ...],
        errors: List[Dict[str, Any]],
    ) -> Any:
        cls = self.cls
        for fmode, fn, finfo in self._field_validators.get(fname, ()):
            if fmode == mode:
                try:
                    val = _call_field_validator(fn, finfo, cls, val, fname)
                except _PydFieldError as exc:
                    errors.append(exc.to_dict(loc))
                    return _SKIP_SENTINEL
        return val

    def _collect_single_field_error(
        self,
        fname: str,
        spec: Dict[str, Any],
        val: Any,
        loc: Tuple[Union[str, int], ...],
        errors: List[Dict[str, Any]],
        strict_override: Optional[bool],
    ) -> None:
        val = self._run_field_hooks_safe(fname, val, 'before', loc, errors)
        if val is _SKIP_SENTINEL:
            return
        if val is None and spec.get('nullable'):
            validated_val = None
        elif fname in self._sub_models:
            errors.extend(self._sub_models[fname]._collect_errors(val, loc, strict_override))
            return
        else:
            try:
                validated_val = _eval_item_spec(val, spec, strict_override=strict_override)
            except _PydFieldError as exc:
                errors.append(exc.to_dict(loc))
                return
            except Invalid as exc:
                errors.append({'type': 'value_error', 'loc': loc, 'msg': str(exc), 'input': val})
                return
        self._run_field_hooks_safe(fname, validated_val, 'after', loc, errors)

    def _collect_field_errors(
        self,
        raw_cur: Dict[str, Any],
        mapped: Dict[str, Any],
        prefix: Tuple[Union[str, int], ...],
        errors: List[Dict[str, Any]],
        strict_override: Optional[bool],
    ) -> None:
        for fname, spec in self._counter_dict.items():
            loc = (*prefix, self._loc_key(fname, raw_cur))
            if fname not in mapped:
                if 'default' not in spec and not spec.get('optional'):
                    errors.append({'type': 'missing', 'loc': loc, 'msg': 'Field required', 'input': raw_cur})
            else:
                self._collect_single_field_error(fname, spec, mapped[fname], loc, errors, strict_override)

    def _unwrap_instance(self, obj: Any) -> Dict[str, Any]:
        d = _instance_to_shallow_dict(obj)
        extra_live = _lookup_extra_live(obj)
        if extra_live:
            d.update(extra_live)
        for fname, sub_pa in self._sub_models.items():
            sv = d.get(fname)
            if sv is not None and not isinstance(sv, dict) and _is_plain_instance(sv):
                d[fname] = sub_pa._unwrap_instance(sv)
        return d

    def _extract_from_attributes(self, obj: Any) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        for fname in self._counter_dict:
            alias = self._field_to_alias.get(fname)
            if alias and hasattr(obj, alias):
                out[alias] = getattr(obj, alias)
            elif hasattr(obj, fname):
                out[fname] = getattr(obj, fname)
        return out

    def _try_extract_object_dict(self, obj: Any, from_attrs_override: Optional[bool]) -> Optional[Dict[str, Any]]:
        use_attrs = self._from_attributes if from_attrs_override is None else from_attrs_override
        if isinstance(obj, self.cls):
            return self._unwrap_instance(obj)
        if use_attrs and not isinstance(obj, (int, float, str, bytes, bytearray, list, tuple, set, frozenset)):
            return self._extract_from_attributes(obj)
        if not issubclass(self.cls, BaseModel) and _is_plain_instance(obj):
            return self._unwrap_instance(obj)
        return None

    def _validate_raw_for_container(self, data: Any, strict: Optional[bool] = None) -> T:
        try:
            return self.validate_python(data, strict=strict)
        except ValidationError as exc:
            e0 = exc.errors()[0]
            raise _PydFieldError(e0['type'], e0['msg'], e0.get('input', data), e0.get('ctx'), tuple(e0['loc'])) from exc

    def _prepare_input_dict(
        self,
        data: Any,
        cls_name: str,
        from_attributes: Optional[bool],
    ) -> Tuple[Dict[str, Any], Optional[frozenset]]:
        pre_data = self._apply_before_hooks(data) if (self._model_before or self._field_validators) else data
        if type(pre_data) is dict:
            return pre_data, None
        if isinstance(pre_data, dict):
            return dict(pre_data), None
        extracted = self._try_extract_object_dict(pre_data, from_attributes)
        if extracted is not None:
            preset = _lookup_fields_set(pre_data) if isinstance(pre_data, self.cls) else None
            return extracted, preset
        errs = [{'type': 'model_type', 'loc': (), 'msg': f'Input should be a valid dictionary or instance of {cls_name}', 'input': pre_data}]
        raise ValidationError(_format_validation_message(cls_name, errs), errors=errs, title=cls_name)

    def _can_skip_sub_preprocess(self, sub_pa: 'PydanticAdapter[Any]', sv: Any, strict: Optional[bool]) -> bool:
        return (
            strict is None
            and not sub_pa._has_aliases
            and not sub_pa._has_hooks
            and type(sv) is dict
            and (sub_pa._extra_mode == 'forbid' or (sub_pa._extra_mode == 'ignore' and sv.keys() <= sub_pa._allowed_keys))
        )

    def _preprocess_sub_models(
        self,
        raw_dict: Dict[str, Any],
        mapped: Dict[str, Any],
        strict: Optional[bool],
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        preserved: Dict[str, Any] = {}
        for fname, sub_pa in self._sub_models.items():
            sv = mapped.get(fname)
            if sv is None or self._can_skip_sub_preprocess(sub_pa, sv, strict):
                continue
            if mapped is raw_dict:
                mapped = dict(raw_dict)
            if strict is None and not sub_pa._has_aliases and not sub_pa._has_hooks and type(sv) is dict and sub_pa._extra_mode == 'ignore':
                mapped[fname] = {k: v for k, v in sv.items() if k in sub_pa._allowed_keys}
                continue
            if isinstance(sv, sub_pa.cls) and type(sv) is not sub_pa.cls:
                preserved[fname] = sv
                sub_inst = sv
            else:
                try:
                    sub_inst = sub_pa.validate_python(sv, strict=strict)
                except ValidationError as exc:
                    raise Invalid(str(exc)) from exc
            mapped[fname] = {k: v for k, v in sub_pa._unwrap_instance(sub_inst).items() if k in sub_pa._allowed_keys}
        return mapped, preserved

    def _get_active_cdict(self, strict: Optional[bool]) -> Dict[str, Dict[str, Any]]:
        if strict is None:
            return self._counter_dict
        cached = self._strict_cdicts.get(strict)
        if cached is None:
            cached = _clone_cdict_with_strict(self._counter_dict, strict)
            self._strict_cdicts[strict] = cached
        return cached

    def _run_validation_into(
        self,
        data: Any,
        target: Any = None,
        strict: Optional[bool] = None,
        from_attributes: Optional[bool] = None,
    ) -> T:
        cls_name = self.cls.__name__
        try:
            raw_dict, preset_keys = self._prepare_input_dict(data, cls_name, from_attributes)
            mapped, extras, set_names = self._remap_input_dict(raw_dict)
            preserved: Optional[Dict[str, Any]] = None
            if self._sub_models:
                mapped, preserved = self._preprocess_sub_models(raw_dict, mapped, strict)
            validated = self._runner(mapped, self._get_active_cdict(strict))
            if self._has_mutable_defaults:
                self._detach_defaults(validated)
            extra_keys = () if self._is_slotted else tuple(extras.keys())
            fset = preset_keys if preset_keys is not None else frozenset((*set_names, *extra_keys))
            return self._hydrate_dict(validated, fset, extras, preserved_subs=preserved, target=target)
        except ValidationError:
            raise
        except Invalid:
            errs = self._collect_errors(data, (), strict_override=strict, from_attributes=from_attributes)
            raise ValidationError(_format_validation_message(cls_name, errs), errors=errs, title=cls_name) from None
        except (ValueError, AssertionError) as exc:
            msg = f'Value error, {exc}' if isinstance(exc, ValueError) else f'Assertion failed, {exc}'
            tp = 'value_error' if isinstance(exc, ValueError) else 'assertion_error'
            errs = [{'type': tp, 'loc': (), 'msg': msg, 'input': data, 'ctx': {'error': exc}}]
            raise ValidationError(_format_validation_message(cls_name, errs), errors=errs, title=cls_name) from exc

    def validate_python(
        self,
        data: Any,
        *,
        strict: Optional[bool] = None,
        from_attributes: Optional[bool] = None,
    ) -> T:
        if self._standalone is not None:
            return self._standalone.validate_python(data, strict=strict)
        return self._run_validation_into(data, target=None, strict=strict, from_attributes=from_attributes)

    def validate_json(self, data: Union[str, bytes, bytearray], *, strict: Optional[bool] = None) -> T:
        title = self._standalone._title if self._standalone is not None else self.cls.__name__
        if not isinstance(data, (str, bytes, bytearray)):
            errs = [{'type': 'json_type', 'loc': (), 'msg': 'JSON input should be str, bytes or bytearray', 'input': data}]
            raise ValidationError(_format_validation_message(title, errs), errors=errs, title=title)
        try:
            parsed = json.loads(data)
        except ValueError as exc:
            errs = [{'type': 'json_invalid', 'loc': (), 'msg': f'Invalid JSON: {exc}', 'input': data, 'ctx': {'error': str(exc)}}]
            raise ValidationError(_format_validation_message(title, errs), errors=errs, title=title) from exc
        return self.validate_python(parsed, strict=strict)

    def validate_strings(self, data: Any, *, strict: Optional[bool] = None) -> T:
        if self._standalone is not None:
            return self._standalone.validate_python(data, strict=strict)
        cls_name = self.cls.__name__
        if not isinstance(data, dict):
            errs = [{'type': 'model_type', 'loc': (), 'msg': 'Input should be a valid dictionary', 'input': data}]
            raise ValidationError(_format_validation_message(cls_name, errs), errors=errs, title=cls_name)
        return self.validate_python(data, strict=strict)

    def _dump_field_value(
        self,
        fname: str,
        spec: Dict[str, Any],
        val: Any,
        *,
        mode: str,
        by_alias: bool,
        exclude_none: bool,
        exclude_unset: bool,
        exclude_defaults: bool,
    ) -> Any:
        if fname in self._sub_models and val is not None:
            val = self._sub_models[fname]._dump_model_dict(
                val, mode=mode, by_alias=by_alias, include=None, exclude=None,
                exclude_none=exclude_none, exclude_unset=exclude_unset, exclude_defaults=exclude_defaults,
            )
        elif isinstance(val, list) and 'item_spec' in spec and spec['item_spec'].get('sub_pa') is not None:
            spa = spec['item_spec']['sub_pa']
            val = [
                spa._dump_model_dict(
                    x, mode=mode, by_alias=by_alias, include=None, exclude=None,
                    exclude_none=exclude_none, exclude_unset=exclude_unset, exclude_defaults=exclude_defaults,
                ) if _is_plain_instance(x) else x
                for x in val
            ]
        elif isinstance(val, dict) and 'val_spec' in spec and spec['val_spec'].get('sub_pa') is not None:
            spa = spec['val_spec']['sub_pa']
            val = {
                k: spa._dump_model_dict(
                    v, mode=mode, by_alias=by_alias, include=None, exclude=None,
                    exclude_none=exclude_none, exclude_unset=exclude_unset, exclude_defaults=exclude_defaults,
                ) if _is_plain_instance(v) else v
                for k, v in val.items()
            }
        return _normalize_json_out(val) if mode == 'json' else val

    def _should_skip_dump_field(
        self,
        fname: str,
        spec: Dict[str, Any],
        val: Any,
        inc: Optional[Set[str]],
        exc: Optional[Set[str]],
        fset: Optional[frozenset],
        exclude_none: bool,
        exclude_unset: bool,
        exclude_defaults: bool,
    ) -> bool:
        if (inc is not None and fname not in inc) or (exc is not None and fname in exc):
            return True
        if (exclude_none and val is None) or (exclude_unset and fset is not None and fname not in fset):
            return True
        if exclude_defaults and 'default' in spec:
            dv = spec['default']
            exp = dv.factory() if isinstance(dv, _FactorySentinel) else dv
            return bool(val == exp)
        return False

    def _dump_model_dict(
        self,
        instance: Any,
        *,
        mode: str,
        by_alias: bool,
        include: Optional[Iterable[str]],
        exclude: Optional[Iterable[str]],
        exclude_none: bool,
        exclude_unset: bool,
        exclude_defaults: bool,
    ) -> Dict[str, Any]:
        raw = _instance_to_shallow_dict(instance) if _is_plain_instance(instance) else dict(instance)
        inc = set(include) if include is not None else None
        exc = set(exclude) if exclude is not None else None
        fset = _lookup_fields_set(instance) if exclude_unset else None
        out: Dict[str, Any] = {}
        for fname, spec in self._counter_dict.items():
            if fname not in raw:
                continue
            val = raw[fname]
            if self._should_skip_dump_field(fname, spec, val, inc, exc, fset, exclude_none, exclude_unset, exclude_defaults):
                continue
            out_key = self._field_to_alias.get(fname, fname) if by_alias else fname
            out[out_key] = self._dump_field_value(
                fname, spec, val, mode=mode, by_alias=by_alias,
                exclude_none=exclude_none, exclude_unset=exclude_unset, exclude_defaults=exclude_defaults,
            )
        if self._extra_mode == 'allow':
            extra_live = _lookup_extra_live(instance) if _is_plain_instance(instance) else None
            extra_src = extra_live if extra_live is not None else {k: v for k, v in raw.items() if k not in self._counter_dict}
            for ek, ev in extra_src.items():
                if (inc is None or ek in inc) and (exc is None or ek not in exc) and not (exclude_none and ev is None):
                    out[ek] = _normalize_json_out(ev) if mode == 'json' else ev
        return out

    def dump_python(
        self,
        instance: Any,
        *,
        mode: str = 'python',
        by_alias: bool = False,
        include: Optional[Iterable[str]] = None,
        exclude: Optional[Iterable[str]] = None,
        exclude_none: bool = False,
        exclude_unset: bool = False,
        exclude_defaults: bool = False,
    ) -> Any:
        if self._standalone is not None:
            return self._standalone.dump_python(instance, mode=mode)
        return self._dump_model_dict(
            instance,
            mode=mode,
            by_alias=by_alias,
            include=include,
            exclude=exclude,
            exclude_none=exclude_none,
            exclude_unset=exclude_unset,
            exclude_defaults=exclude_defaults,
        )

    def dump_json(
        self,
        instance: Any,
        *,
        by_alias: bool = False,
        include: Optional[Iterable[str]] = None,
        exclude: Optional[Iterable[str]] = None,
        exclude_none: bool = False,
        exclude_unset: bool = False,
        exclude_defaults: bool = False,
        indent: Optional[int] = None,
    ) -> bytes:
        dumped = self.dump_python(
            instance,
            mode='json',
            by_alias=by_alias,
            include=include,
            exclude=exclude,
            exclude_none=exclude_none,
            exclude_unset=exclude_unset,
            exclude_defaults=exclude_defaults,
        )
        return _compact_or_indented_json(dumped, indent).encode('utf-8')

    def json_schema(self, by_alias: bool = True, _strict_tool: bool = False) -> Dict[str, Any]:
        if self._standalone is not None:
            return self._standalone.json_schema(by_alias=by_alias, _strict_tool=_strict_tool)
        cls = self.cls
        properties: Dict[str, Any] = {}
        required: List[str] = []
        for fname, spec in self._counter_dict.items():
            out_key = self._field_to_alias.get(fname, fname) if by_alias else fname
            properties[out_key] = _spec_to_json_schema(
                spec, self._sub_models.get(fname), self._field_metas.get(fname), by_alias, _strict_tool
            )
            if not spec.get('optional') and 'default' not in spec:
                required.append(out_key)
        schema: Dict[str, Any] = {'title': cls.__name__, 'type': 'object', 'properties': properties}
        if _strict_tool or self._extra_mode == 'forbid':
            schema['additionalProperties'] = False
        elif self._extra_mode == 'allow':
            schema['additionalProperties'] = True
        doc = inspect.getdoc(cls)
        if doc and cls.__doc__:
            schema['description'] = doc
        if required:
            schema['required'] = required
        return schema

    def tool_schema(self, name: Optional[str] = None, description: Optional[str] = None) -> Dict[str, Any]:
        cls = self.cls
        desc = description if description is not None else (inspect.getdoc(cls) if cls.__doc__ else '') or ''
        return {
            'type': 'function',
            'function': {
                'name': name or cls.__name__,
                'description': desc,
                'parameters': self.json_schema(by_alias=True, _strict_tool=True),
                'strict': True,
            },
        }


_SKIP_SENTINEL = object()
TypeAdapter = PydanticAdapter


class _ModelFieldsDescriptor:
    def __get__(self, obj: Any, owner: Optional[type] = None) -> Dict[str, FieldInfo]:
        target_cls = owner if owner is not None else type(obj)
        return PydanticAdapter(target_cls).model_fields


def _make_pa_resolver(bound_cls: type):
    box: List[PydanticAdapter[Any]] = []

    def resolve(target_cls: type) -> PydanticAdapter[Any]:
        if target_cls is bound_cls and box:
            return box[0]
        pa = PydanticAdapter(target_cls)
        if target_cls is bound_cls:
            box.append(pa)
        return pa

    return resolve


def _make_model_init(resolve_pa):
    def __init__(self: Any, **kwargs: Any) -> None:
        resolve_pa(type(self))._run_validation_into(kwargs, target=self)

    return __init__


def _raise_frozen_err(cls_name: str, err_tp: str, msg: str, name: str, val: Any) -> None:
    errs = [{'type': err_tp, 'loc': (name,), 'msg': msg, 'input': val}]
    raise ValidationError(_format_validation_message(cls_name, errs), errors=errs, title=cls_name)


def _is_cached_prop_on_cls(cls: type, name: str) -> bool:
    return any(isinstance(b.__dict__.get(name), cached_property) for b in cls.__mro__)


def _has_cls_attr(cls: type, name: str) -> bool:
    return any(name in b.__dict__ for b in cls.__mro__ if b is not object)


def _make_model_setattr(resolve_pa):
    def __setattr__(self: Any, name: str, value: Any) -> None:
        cls = type(self)
        if _is_cached_prop_on_cls(cls, name):
            object.__setattr__(self, name, value)
            return
        pa = resolve_pa(cls)
        if pa._frozen:
            _raise_frozen_err(cls.__name__, 'frozen_instance', 'Instance is frozen', name, value)
        if name in pa._frozen_fields:
            _raise_frozen_err(cls.__name__, 'frozen_field', 'Field is frozen', name, value)
        if name in pa._allowed_keys or name.startswith('_') or _has_cls_attr(cls, name):
            object.__setattr__(self, name, value)
            return
        if pa._extra_mode == 'allow':
            _get_or_init_extra_dict(self)[name] = value
            return
        raise ValueError(f'"{cls.__name__}" object has no field "{name}"')

    return __setattr__


def _make_model_delattr(resolve_pa):
    def __delattr__(self: Any, name: str) -> None:
        cls = type(self)
        if _is_cached_prop_on_cls(cls, name):
            object.__delattr__(self, name)
            return
        pa = resolve_pa(cls)
        if pa._frozen:
            _raise_frozen_err(cls.__name__, 'frozen_instance', 'Instance is frozen', name, None)
        if name in pa._frozen_fields:
            _raise_frozen_err(cls.__name__, 'frozen_field', 'Field is frozen', name, None)
        object.__delattr__(self, name)

    return __delattr__


def _make_model_getattr(resolve_pa):
    def __getattr__(self: Any, name: str) -> Any:
        if not (name.startswith('__') and name.endswith('__')):
            pa = resolve_pa(type(self))
            if pa._extra_mode == 'allow':
                extra_live = _lookup_extra_live(self)
                if extra_live is not None and name in extra_live:
                    return extra_live[name]
        raise AttributeError(f'{type(self).__name__!r} object has no attribute {name!r}')

    return __getattr__


def _iter_model_items(self: Any) -> Iterator[Tuple[str, Any]]:
    pa = self._maat_resolve_pa(type(self))
    raw = self.__dict__ if not pa._is_slotted else _instance_to_shallow_dict(self)
    for fname in pa._counter_dict:
        if fname in raw:
            yield fname, raw[fname]
    if pa._extra_mode == 'allow':
        extra_live = _lookup_extra_live(self)
        if extra_live:
            for ek, ev in extra_live.items():
                yield ek, ev


def _model_str(self: Any) -> str:
    return ' '.join(f'{k}={v!r}' for k, v in _iter_model_items(self))


def _model_repr(self: Any) -> str:
    inner = ', '.join(f'{k}={v!r}' for k, v in _iter_model_items(self))
    return f'{type(self).__name__}({inner})'


def _model_eq(self: Any, other: Any) -> bool:
    if type(self) is not type(other):
        return NotImplemented
    return bool(self.__dict__ == other.__dict__ and _lookup_extra_live(self) == _lookup_extra_live(other))


def _frozen_model_hash(self: Any) -> int:
    pa = self._maat_resolve_pa(type(self))
    raw = self.__dict__ if not pa._is_slotted else _instance_to_shallow_dict(self)
    return hash((type(self), *(raw.get(k) for k in pa._counter_dict)))


def _model_construct(cls: Type[T], _fields_set: Optional[Set[str]] = None, **values: Any) -> T:
    inst = object.__new__(cls)
    if _has_instance_dict(cls):
        object.__setattr__(inst, '__dict__', dict(values))
    else:
        for k, v in values.items():
            object.__setattr__(inst, k, v)
    _record_fields_set(inst, frozenset(_fields_set if _fields_set is not None else values.keys()))
    return inst


def _get_model_fields_set(self: Any) -> Set[str]:
    fset = _lookup_fields_set(self)
    if fset is not None:
        return set(fset)
    return set(self._maat_resolve_pa(type(self)).dump_python(self).keys())


def _get_model_extra(self: Any) -> Optional[Dict[str, Any]]:
    pa = self._maat_resolve_pa(type(self))
    return _get_or_init_extra_dict(self) if pa._extra_mode == 'allow' else None


def _model_dump(
    self: Any,
    *,
    mode: str = 'python',
    by_alias: bool = False,
    include: Optional[Iterable[str]] = None,
    exclude: Optional[Iterable[str]] = None,
    exclude_none: bool = False,
    exclude_unset: bool = False,
    exclude_defaults: bool = False,
) -> Dict[str, Any]:
    return self._maat_resolve_pa(type(self)).dump_python(
        self,
        mode=mode,
        by_alias=by_alias,
        include=include,
        exclude=exclude,
        exclude_none=exclude_none,
        exclude_unset=exclude_unset,
        exclude_defaults=exclude_defaults,
    )


def _model_dump_json(
    self: Any,
    *,
    by_alias: bool = False,
    include: Optional[Iterable[str]] = None,
    exclude: Optional[Iterable[str]] = None,
    exclude_none: bool = False,
    exclude_unset: bool = False,
    exclude_defaults: bool = False,
    indent: Optional[int] = None,
) -> str:
    return self._maat_resolve_pa(type(self)).dump_json(
        self,
        by_alias=by_alias,
        include=include,
        exclude=exclude,
        exclude_none=exclude_none,
        exclude_unset=exclude_unset,
        exclude_defaults=exclude_defaults,
        indent=indent,
    ).decode('utf-8')


def _model_copy(self: Any, *, update: Optional[Dict[str, Any]] = None, deep: bool = False) -> Any:
    cls = type(self)
    raw = _instance_to_shallow_dict(self)
    if deep:
        raw = copy.deepcopy(raw)
    fset = set(_get_model_fields_set(self))
    if update:
        raw.update(update)
        fset.update(update.keys())
    copied = _model_construct(cls, _fields_set=fset, **raw)
    extra_live = _lookup_extra_live(self)
    if extra_live:
        _get_or_init_extra_dict(copied, copy.deepcopy(extra_live) if deep else dict(extra_live))
    return copied


def _to_pydantic_core_error(pc_mod: Any, title: str, errors: List[Dict[str, Any]]) -> Exception:
    line_errors = []
    custom_err_cls = getattr(pc_mod, 'PydanticCustomError', None)
    for e in errors:
        item: Dict[str, Any] = {'type': e['type'], 'loc': tuple(e['loc']), 'input': e.get('input')}
        if 'ctx' in e:
            item['ctx'] = dict(e['ctx'])
        line_errors.append(item)
    try:
        return pc_mod.ValidationError.from_exception_data(title, line_errors)
    except Exception:
        fallback = [
            {'type': custom_err_cls(e['type'], e['msg']), 'loc': tuple(e['loc']), 'input': e.get('input')}
            for e in errors
        ]
        return pc_mod.ValidationError.from_exception_data(title, fallback)


def _get_pydantic_core_schema(cls: type, _source_type: Any, _handler: Any) -> Any:
    pc_mod = sys.modules['pydantic_core']
    cs = pc_mod.core_schema
    pa = PydanticAdapter(cls)

    def _validate_for_fastapi(val: Any) -> Any:
        try:
            return pa.validate_python(val)
        except ValidationError as exc:
            raise _to_pydantic_core_error(pc_mod, cls.__name__, exc.errors()) from exc

    return cs.no_info_plain_validator_function(
        _validate_for_fastapi,
        serialization=cs.plain_serializer_function_ser_schema(
            lambda v: pa.dump_python(v, mode='json', by_alias=True),
            return_schema=cs.dict_schema(),
        ),
    )


def _attach_hash_dunder(cls: type) -> None:
    if '__hash__' in cls.__dict__:
        return
    cfg = _read_model_config(cls)
    if cfg['frozen']:
        cls.__hash__ = _frozen_model_hash  # type: ignore[method-assign]
    elif not any('__hash__' in b.__dict__ and b.__dict__['__hash__'] is not None for b in cls.__mro__[1:] if b is not object):
        cls.__hash__ = None  # type: ignore[assignment]


def _attach_dunders(cls: type, resolve_pa: Any) -> None:
    for dname, fn in (
        ('__setattr__', _make_model_setattr(resolve_pa)),
        ('__delattr__', _make_model_delattr(resolve_pa)),
        ('__getattr__', _make_model_getattr(resolve_pa)),
        ('__iter__', _iter_model_items),
        ('__str__', _model_str),
        ('__repr__', _model_repr),
        ('__eq__', _model_eq),
    ):
        if dname not in cls.__dict__:
            setattr(cls, dname, fn)
    _attach_hash_dunder(cls)


def _attach_pydantic_methods(cls: Type[T]) -> Type[T]:
    is_dc = _is_real_dataclass(cls)
    resolve_pa = _make_pa_resolver(cls)

    cls.__init__ = _make_model_init(resolve_pa)  # type: ignore[method-assign]
    if not is_dc:
        _attach_dunders(cls, resolve_pa)

    cls.model_fields = _ModelFieldsDescriptor()  # type: ignore[attr-defined]
    cls.model_validate = classmethod(  # type: ignore[attr-defined]
        lambda c, obj, *, strict=None, from_attributes=None: resolve_pa(c).validate_python(obj, strict=strict, from_attributes=from_attributes)
    )
    cls.model_validate_json = classmethod(lambda c, data, *, strict=None: resolve_pa(c).validate_json(data, strict=strict))  # type: ignore[attr-defined]
    cls.model_validate_strings = classmethod(lambda c, data, *, strict=None: resolve_pa(c).validate_strings(data, strict=strict))  # type: ignore[attr-defined]
    cls.model_json_schema = classmethod(lambda c, by_alias=True: resolve_pa(c).json_schema(by_alias=by_alias))  # type: ignore[attr-defined]
    cls.model_tool_schema = classmethod(lambda c, name=None, description=None: resolve_pa(c).tool_schema(name, description))  # type: ignore[attr-defined]
    cls.model_construct = classmethod(_model_construct)  # type: ignore[attr-defined]

    cls.parse_obj = cls.model_validate  # type: ignore[attr-defined]
    cls.parse_raw = cls.model_validate_json  # type: ignore[attr-defined]
    cls.construct = cls.model_construct  # type: ignore[attr-defined]
    cls.schema = cls.model_json_schema  # type: ignore[attr-defined]
    cls.schema_json = classmethod(lambda c, by_alias=True, indent=None: _compact_or_indented_json(resolve_pa(c).json_schema(by_alias=by_alias), indent))  # type: ignore[attr-defined]

    cls._maat_resolve_pa = staticmethod(resolve_pa)  # type: ignore[attr-defined]
    cls.model_fields_set = property(_get_model_fields_set)  # type: ignore[attr-defined]
    cls.model_extra = property(_get_model_extra)  # type: ignore[attr-defined]
    cls.__pydantic_extra__ = property(_get_model_extra)  # type: ignore[attr-defined]
    cls.model_dump = _model_dump  # type: ignore[attr-defined]
    cls.model_dump_json = _model_dump_json  # type: ignore[attr-defined]
    cls.model_copy = _model_copy  # type: ignore[attr-defined]
    cls.dict = _model_dump  # type: ignore[attr-defined]
    cls.json = _model_dump_json  # type: ignore[attr-defined]
    cls.copy = _model_copy  # type: ignore[attr-defined]

    cls.__get_pydantic_core_schema__ = classmethod(_get_pydantic_core_schema)  # type: ignore[attr-defined]
    cls.__get_pydantic_json_schema__ = classmethod(lambda c, _cs, _h: resolve_pa(c).json_schema(by_alias=True))  # type: ignore[attr-defined]
    if not is_dc and _has_instance_dict(cls) and '__dataclass_fields__' not in cls.__dict__:
        cls.__dataclass_fields__ = {}  # type: ignore[attr-defined]
    return cls


def pydantic_model(cls: Type[T]) -> Type[T]:
    return _attach_pydantic_methods(cls)


class BaseModel:
    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        _attach_pydantic_methods(cls)
