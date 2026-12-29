import copy
import dataclasses
from datetime import date, datetime, time, timedelta
import decimal
import enum
from functools import cached_property
import importlib.abc
import inspect
from ipaddress import IPv4Address, IPv6Address
import json
import math
from pathlib import PurePath
import sys
import threading
from typing import Any, ClassVar, Dict, TypeVar, Union, get_args, get_origin
from uuid import UUID
import weakref

from ..exceptions import Invalid
from ..maat import get_transformation_func
from . import _pydantic_types as _pt
from ._pydantic_types import (
    _PydFieldError, _PydMultiError, _apply_constraint_meta, _attach_sub_fast_eval,
    _compile_pyd_type, _err_to_list, _eval_item_spec, _make_fast_eval,
    _resolve_pyd_ref, _spec_to_json_schema,
)
from .classes import (
    _CONSTRAINTS_CACHE, _IGNORED_CLASS_ATTRS, _TRANSFORM_KEYS, _FactorySentinel,
    _MutableDefaultDescriptor, _bind_instance_data, _commit_base, _copy_tree,
    _has_instance_dict, _instance_to_shallow_dict, _is_ignored_annotation,
    _is_plain_instance, _is_valid_schema_type, _parse_dc_field,
)

_MISSING = object()
_FIELDS_SET: Dict[int, Any] = {}
_SLOTTED_FIELDS_SET: Dict[int, Any] = {}
_EXTRA_DATA: Dict[int, Any] = {}
_SLOTTED_FIN_HOOKED: 'weakref.WeakSet[type]' = weakref.WeakSet()
_PYDANTIC_CACHE: 'weakref.WeakKeyDictionary[type, Any]' = weakref.WeakKeyDictionary()
_PYD_RAW_FIELDS_CACHE: 'weakref.WeakKeyDictionary[type, Any]' = weakref.WeakKeyDictionary()
_COMPILE_LOCK = threading.RLock()
_IN_PROGRESS: Dict[type, Any] = {}
_BRIDGE_STATE = {'installed': False}
_RUNTIME: Dict[str, Any] = {}
_PYD_FIELD_KW = ('ge', 'gt', 'le', 'lt', 'multiple_of', 'min_length', 'max_length', 'pattern', 'strict', 'allow_inf_nan', 'coerce_numbers_to_str')


class FieldInfo:
    def __init__(self, annotation, default=dataclasses.MISSING, default_factory=dataclasses.MISSING, optional=False, alias=None, frozen=False, description=None, title=None, examples=None, constraints=None):
        self.annotation, self._default, self._default_factory, self._optional = annotation, default, default_factory, optional
        self.alias = self.validation_alias = self.serialization_alias = alias
        self.alias_priority = 2 if alias is not None else None
        self.frozen, self.description, self.title, self.examples = frozen, description, title, examples
        self._constraints = dict(constraints) if constraints else {}

    @property
    def default(self):
        return getattr(sys.modules.get('pydantic_core'), 'PydanticUndefined', dataclasses.MISSING) if self._default is dataclasses.MISSING else self._default

    @property
    def default_factory(self):
        return None if self._default_factory is dataclasses.MISSING else self._default_factory

    @property
    def metadata(self):
        if not self._constraints:
            return []
        p_field = getattr(sys.modules.get('pydantic'), 'Field', None)
        pkw = {k: v for k, v in self._constraints.items() if k in _PYD_FIELD_KW}
        return [p_field(**pkw)] if (p_field is not None and pkw) else [dict(self._constraints)]

    def get_default(self, *, call_default_factory=False):
        if self._default is not dataclasses.MISSING:
            return clone_default(self._default, _RUNTIME['bm'])
        return (self._default_factory() if call_default_factory else None) if self._default_factory is not dataclasses.MISSING else self.default

    def is_required(self):
        return not self._optional and self._default is dataclasses.MISSING and self._default_factory is dataclasses.MISSING

    def __repr__(self):
        parts = [f"annotation={self.annotation.__name__ if isinstance(self.annotation, type) else self.annotation}", f'required={self.is_required()}']
        if self._default is not dataclasses.MISSING:
            parts.append(f'default={self._default!r}')
        if self._default_factory is not dataclasses.MISSING:
            parts.append(f"default_factory={getattr(self._default_factory, '__name__', repr(self._default_factory))}")
        if self.alias is not None:
            parts.append(f'alias={self.alias!r}')
        if self.frozen:
            parts.append('frozen=True')
        return f"FieldInfo({', '.join(parts)})"


def _ensure_slotted_finalizer(cls):
    if cls not in _SLOTTED_FIN_HOOKED:
        prev_del = getattr(cls, '__del__', None)

        def _slot_del(self, _prev=prev_del):
            _SLOTTED_FIELDS_SET.pop(id(self), None)
            if _prev is not None:
                _prev(self)

        setattr(cls, '__del__', _slot_del)
        _SLOTTED_FIN_HOOKED.add(cls)


def record_fields_set(inst, keys):
    oid, cls = id(inst), type(inst)
    if cls.__weakrefoffset__:
        _FIELDS_SET[oid] = (weakref.ref(inst, lambda _r, i=oid: _FIELDS_SET.pop(i, None)), keys)
    else:
        _ensure_slotted_finalizer(cls)
        _SLOTTED_FIELDS_SET[oid] = (weakref.ref(cls), keys)


def lookup_fields_set(inst):
    oid, cls = id(inst), type(inst)
    if cls.__weakrefoffset__:
        entry = _FIELDS_SET.get(oid)
        return entry[1] if (entry is not None and entry[0]() is inst) else None
    s_entry = _SLOTTED_FIELDS_SET.get(oid)
    return s_entry[1] if (s_entry is not None and s_entry[0]() is cls) else None


def add_field_to_set(inst, fname):
    cur = lookup_fields_set(inst)
    record_fields_set(inst, frozenset((*(cur if cur is not None else _instance_to_shallow_dict(inst).keys()), fname)))


def get_or_init_extra_dict(inst, initial=None):
    oid = id(inst)
    entry = _EXTRA_DATA.get(oid)
    if entry is not None and entry[0]() is inst:
        entry[1].update(initial or ())
        return entry[1]
    store = dict(initial) if initial else {}
    _EXTRA_DATA[oid] = (weakref.ref(inst, lambda _r, i=oid: _EXTRA_DATA.pop(i, None)), store)
    return store


def lookup_extra_live(inst):
    entry = _EXTRA_DATA.get(id(inst))
    return entry[1] if (entry is not None and entry[0]() is inst) else None


def bind_state(inst, raw_dict, fset, extra):
    object.__setattr__(inst, '__dict__', dict(raw_dict))
    record_fields_set(inst, fset)
    get_or_init_extra_dict(inst, extra) if extra is not None else None


def clone_default(val, bm_cls, materialize=False):
    if isinstance(val, _FactorySentinel):
        return val.factory() if materialize else val
    if isinstance(val, bm_cls):
        return val.model_copy(deep=True)
    if isinstance(val, dict):
        return {k: clone_default(v, bm_cls, materialize) for k, v in val.items()}
    if isinstance(val, list):
        return [clone_default(x, bm_cls, materialize) for x in val]
    if isinstance(val, set):
        return {clone_default(x, bm_cls, materialize) for x in val}
    return copy.deepcopy(val) if _is_plain_instance(val) else val


def _format_iso_timedelta(td):
    total_us = (td.days * 86400 + td.seconds) * 1_000_000 + td.microseconds
    if total_us == 0:
        return 'PT0S'
    total_days, rem = divmod(abs(total_us), 86_400_000_000)
    years, days = divmod(total_days, 365)
    hours, rem = divmod(rem, 3_600_000_000)
    mins, secs_us = divmod(rem, 60_000_000)
    secs, us = divmod(secs_us, 1_000_000)
    d_str = ''.join(f'{v}{u}' for u, v in (('Y', years), ('D', days)) if v)
    s_part = ((f'{secs}.{us:06d}'.rstrip('0') if us else str(secs)) + 'S') if (secs or us) else ''
    t_body = ''.join(f'{v}{u}' for u, v in (('H', hours), ('M', mins)) if v) + s_part
    return ('-P' if total_us < 0 else 'P') + d_str + (f'T{t_body}' if t_body else '')


def normalize_json_scalar(val):
    if isinstance(val, decimal.Decimal):
        return None if (val.is_nan() or val.is_infinite()) else str(val)
    if isinstance(val, enum.Enum):
        return normalize_json_scalar(val.value)
    if isinstance(val, (bytes, bytearray)):
        return bytes(val).decode('utf-8')
    if isinstance(val, (UUID, PurePath, IPv4Address, IPv6Address)):
        return str(val)
    if isinstance(val, (datetime, date, time)):
        iso = val.isoformat()
        return (iso[:-6] + 'Z') if iso.endswith('+00:00') else iso
    return _format_iso_timedelta(val) if isinstance(val, timedelta) else val


def _sanitize_nonfinite(obj):
    if isinstance(obj, float):
        return None if (math.isnan(obj) or math.isinf(obj)) else obj
    if isinstance(obj, dict):
        return {k: _sanitize_nonfinite(v) for k, v in obj.items()}
    return [_sanitize_nonfinite(x) for x in obj] if isinstance(obj, list) else obj


def compact_or_indented_json(obj, indent):
    return json.dumps(_sanitize_nonfinite(obj), indent=indent, separators=(',', ':') if indent is None else None, ensure_ascii=False, allow_nan=False)


def json_safe_err_val(val):
    if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
        return str(val)
    if isinstance(val, (str, int, float, bool)) or val is None:
        return val
    if isinstance(val, (list, tuple)):
        return [json_safe_err_val(x) for x in val]
    return {str(k): json_safe_err_val(v) for k, v in val.items()} if isinstance(val, dict) else str(val)


def _split_inc_exc(rule, key):
    if isinstance(rule, dict):
        return (True, (True if (sub := (rule[key] if key in rule else rule['__all__'])) is True else sub)) if (key in rule or '__all__' in rule) else (False, None)
    return (key in rule or '__all__' in rule), True


def should_skip_by_inc_exc(fname, include, exclude):
    sub_inc = sub_exc = None
    if include is not None:
        in_inc, raw_si = _split_inc_exc(include, fname)
        if not in_inc:
            return True, None, None
        sub_inc = None if raw_si is True else raw_si
    if exclude is not None:
        in_exc, raw_se = _split_inc_exc(exclude, fname)
        if in_exc:
            if raw_se is True:
                return True, None, None
            sub_exc = raw_se
    return False, sub_inc, sub_exc


def lookup_pa(val):
    return _RUNTIME['pa'](type(val)) if isinstance(val, _RUNTIME['bm']) else (_PYDANTIC_CACHE.get(type(val)) if _is_plain_instance(val) else None)


def json_norm(val):
    return dump_any_value(val, mode='json', by_alias=True, include=None, exclude=None, exclude_none=False, exclude_unset=False, exclude_defaults=False)


def dump_any_value(val, *, mode, by_alias, include, exclude, exclude_none, exclude_unset, exclude_defaults):
    pa = lookup_pa(val)
    kw = {'mode': mode, 'by_alias': by_alias, 'exclude_none': exclude_none, 'exclude_unset': exclude_unset, 'exclude_defaults': exclude_defaults}
    if pa is not None:
        return dump_model_pa(pa, val, include=include, exclude=exclude, **kw)
    if isinstance(val, dict):
        out_d = {}
        for k, v in val.items():
            skip_k, sub_i, sub_x = should_skip_by_inc_exc(k, include, exclude)
            if not skip_k:
                out_d[str(k) if mode == 'json' else k] = dump_any_value(v, include=sub_i, exclude=sub_x, **kw)
        return out_d
    if isinstance(val, (list, tuple, set, frozenset)):
        items = [dump_any_value(x, include=si, exclude=sx, **kw) for idx, x in enumerate(val) for sk, si, sx in (should_skip_by_inc_exc(idx, include, exclude),) if not sk]
        return items if (mode == 'json' or isinstance(val, list)) else (tuple(items) if isinstance(val, tuple) else (frozenset(items) if isinstance(val, frozenset) else set(items)))
    return normalize_json_scalar(val) if mode == 'json' else val


def _should_skip_field(fn, spec, val, fset, exclude_none, exclude_unset, exclude_defaults):
    if (exclude_none and val is None) or (exclude_unset and fset is not None and fn not in fset):
        return True
    return bool(val == (spec['default'].factory() if isinstance(spec['default'], _FactorySentinel) else spec['default'])) if (exclude_defaults and 'default' in spec) else False


def dump_model_pa(pa, inst, *, mode, by_alias, include, exclude, exclude_none, exclude_unset, exclude_defaults):
    is_plain = _is_plain_instance(inst)
    raw = ({fn: v for fn in pa._counter_dict if (v := getattr(inst, fn, _MISSING)) is not _MISSING} if pa._is_slotted else inst.__dict__) if is_plain else dict(inst)
    fset, out = (lookup_fields_set(inst) if exclude_unset else None), {}
    kw = {'mode': mode, 'by_alias': by_alias, 'exclude_none': exclude_none, 'exclude_unset': exclude_unset, 'exclude_defaults': exclude_defaults}
    for fn, spec in pa._counter_dict.items():
        if fn not in raw:
            continue
        val, (skip_ie, sub_i, sub_x) = raw[fn], should_skip_by_inc_exc(fn, include, exclude)
        if skip_ie or _should_skip_field(fn, spec, val, fset, exclude_none, exclude_unset, exclude_defaults):
            continue
        out_k, sub_pa = (pa._field_to_alias.get(fn, fn) if by_alias else fn), pa._sub_models.get(fn)
        is_poly = sub_pa is not None and val is not None and type(val) is not sub_pa.cls and isinstance(val, sub_pa.cls)
        out[out_k] = dump_model_pa(sub_pa, val, include=sub_i, exclude=sub_x, **kw) if is_poly else dump_any_value(val, include=sub_i, exclude=sub_x, **kw)
    if pa._extra_mode == 'allow':
        ex_src = lookup_extra_live(inst) if is_plain else None
        for ek, ev in (ex_src if ex_src is not None else {k: v for k, v in raw.items() if k not in pa._counter_dict}).items():
            skip_e, sub_i, sub_x = should_skip_by_inc_exc(ek, include, exclude)
            if not skip_e and not (exclude_none and ev is None) and not (exclude_unset and fset is not None and ek not in fset):
                out[ek] = dump_any_value(ev, include=sub_i, exclude=sub_x, **kw)
    return out


def build_obj_schema_pa(pa, by_alias, strict_tool, defs, visiting, norm_def):
    props, req = {}, []
    for fn, spec in pa._counter_dict.items():
        ok = pa._field_to_alias.get(fn, fn) if by_alias else fn
        props[ok] = _spec_to_json_schema(spec, pa._sub_models.get(fn), pa._field_metas.get(fn), by_alias, strict_tool, defs, visiting, norm_def, prop_name=ok)
        if not spec.get('optional') and 'default' not in spec:
            req.append(ok)
    sch = {'title': pa.cls.__name__, 'type': 'object', 'properties': props}
    if strict_tool or pa._extra_mode in ('forbid', 'allow'):
        sch['additionalProperties'] = not (strict_tool or pa._extra_mode == 'forbid')
    if pa.cls.__doc__ and inspect.getdoc(pa.cls):
        sch['description'] = inspect.getdoc(pa.cls)
    if req:
        sch['required'] = req
    return sch


def _substitute_typevars(ann, tmap):
    if ann in tmap:
        return tmap[ann]
    origin = get_origin(ann)
    args = get_args(ann) if origin is not None else ()
    if not args or (new_args := tuple(_substitute_typevars(a, tmap) for a in args)) == args:
        return ann
    copy_with = getattr(ann, 'copy_with', None)
    return copy_with(new_args) if callable(copy_with) else (Union[new_args] if (origin is Union or type(ann).__name__ == 'UnionType') else origin[new_args])


def parameterize_generic_model(cls, params):
    args = params if isinstance(params, tuple) else (params,)
    cache = cls.__dict__.get('__maat_generic_cache__')
    if cache is None:
        cache = {}
        setattr(cls, '__maat_generic_cache__', cache)
    if args in cache:
        return cache[args]
    tmap, new_anns, ns = dict(zip(getattr(cls, '__parameters__', ()), args)), {}, {'__module__': cls.__module__}
    for base in reversed(cls.__mro__):
        if base is not object:
            for k, ann in base.__dict__.get('__annotations__', {}).items():
                new_anns[k] = _substitute_typevars(ann, tmap)
                if k in base.__dict__ and not isinstance(base.__dict__[k], TypeVar):
                    ns[k] = clone_default(base.__dict__[k], cls)
    ns['__annotations__'] = new_anns
    cache[args] = sub_cls = type(f"{cls.__name__}[{','.join(getattr(a, '__name__', str(a)) for a in args)}]", (cls,), ns)
    return sub_cls


def format_validation_message(title, errors):
    lines = [f'{len(errors)} validation error{"s" if len(errors) != 1 else ""} for {title}']
    for e in errors:
        in_v = e.get('input')
        lines.append(f"{'.'.join(str(x) for x in e['loc']) or '__root__'}\n  {e['msg']} [type={e['type']}, input_value={in_v!r}, input_type={type(in_v).__name__}]")
    return '\n'.join(lines)


def format_hook_exc(exc, prefix, raw_data):
    is_ve = isinstance(exc, ValueError)
    return [{'type': 'value_error' if is_ve else 'assertion_error', 'loc': prefix, 'msg': f"{'Value error' if is_ve else 'Assertion failed'}, {exc}", 'input': raw_data, 'ctx': {'error': exc}}]


def accepts_info_arg(fn, min_pos):
    params = inspect.signature(fn).parameters.values()
    return any(p.kind == p.VAR_POSITIONAL for p in params) or sum(p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD) for p in params) >= min_pos


def read_model_config(cls, bm_cls):
    cfg = {'extra': 'ignore', 'strict': False, 'str_strip_whitespace': False, 'coerce_numbers_to_str': False, 'frozen': False, 'populate_by_name': False, 'from_attributes': False, 'loc_by_alias': True, 'alias_generator': None, 'validate_assignment': False}
    for base in reversed(cls.__mro__):
        if base in (object, bm_cls):
            continue
        v1 = base.__dict__.get('Config')
        if isinstance(v1, type):
            cfg.update({k: getattr(v1, k) for k in tuple(cfg) if hasattr(v1, k)})
            for v1k, v2k in (('allow_population_by_field_name', 'populate_by_name'), ('anystr_strip_whitespace', 'str_strip_whitespace'), ('orm_mode', 'from_attributes')):
                if getattr(v1, v1k, False):
                    cfg[v2k] = True
        mc = base.__dict__.get('model_config')
        if isinstance(mc, dict):
            cfg.update(mc)
            if mc.get('validate_by_name'):
                cfg['populate_by_name'] = True
    return cfg


def collect_validators(cls, bm_cls, all_fields):
    by_attr = {}
    for base in reversed(cls.__mro__):
        if base not in (object, bm_cls):
            for aname, aval in base.__dict__.items():
                raw = aval.__func__ if isinstance(aval, (classmethod, staticmethod)) else aval
                if not aname.startswith('__') and callable(raw) and (hasattr(raw, '__maat_field_validator__') or hasattr(raw, '__maat_model_validator__')):
                    by_attr[aname] = raw
    mb, mw, ma, fv = [], [], [], {}
    for raw_fn in by_attr.values():
        f_meta = getattr(raw_fn, '__maat_field_validator__', None)
        if f_meta is not None:
            for fn_name in (all_fields if '*' in f_meta[0] else f_meta[0]):
                fv.setdefault(fn_name, []).append((f_meta[1], raw_fn, f_meta[2]))
        m_meta = getattr(raw_fn, '__maat_model_validator__', None)
        if m_meta is not None:
            (mw if m_meta[0] == 'wrap' else (mb if m_meta[0] == 'before' else ma)).append((raw_fn, m_meta[1]))
    return tuple(mb), tuple(mw), fv, tuple(ma)


def _extract_dc_field(dcf, bm_cls, strip):
    meta = dcf.metadata or {}
    raw_c = meta['pyd_constraints'] if 'pyd_constraints' in meta else (meta['maat'] if 'maat' in meta else meta)
    _, has_def, def_val = _parse_dc_field(dcf)
    def_val = clone_default(dcf.default, bm_cls) if (has_def and dcf.default is not dataclasses.MISSING) else def_val
    return dict(raw_c), dict(meta.get('pydantic') or {}), has_def, def_val, dcf.default, dcf.default_factory, strip


def _extract_field_attr(own, cached, dc_fields, name, is_bm, bm_cls):
    if dc_fields and name in dc_fields:
        return _extract_dc_field(dc_fields[name], bm_cls, False)
    if name in own:
        val = own[name]
        if val is Ellipsis:
            return {}, {}, False, None, dataclasses.MISSING, dataclasses.MISSING, True
        if isinstance(val, dataclasses.Field):
            return _extract_dc_field(val, bm_cls, True)
        if isinstance(val, _MutableDefaultDescriptor):
            cp = clone_default(val._val, bm_cls)
            return {}, {}, True, cp, cp, dataclasses.MISSING, False
        if isinstance(val, dict) and not is_bm:
            has_d, dv = ('default' in val), (clone_default(val['default'], bm_cls) if 'default' in val else None)
            return {k: v for k, v in val.items() if k != 'default'}, {}, has_d, dv, (dv if has_d else dataclasses.MISSING), dataclasses.MISSING, True
        if not isinstance(val, _IGNORED_CLASS_ATTRS):
            cp = clone_default(val, bm_cls)
            return {}, {}, True, cp, cp, dataclasses.MISSING, is_bm
    if cached and name in cached:
        raw_c, has_def, def_val = cached[name]
        cdict = dict(raw_c) if isinstance(raw_c, dict) else {}
        if not has_def and 'default' in cdict:
            has_def, def_val = True, clone_default(cdict.pop('default'), bm_cls)
        return cdict, {}, has_def, def_val, (def_val if has_def else dataclasses.MISSING), dataclasses.MISSING, False
    return {}, {}, False, None, dataclasses.MISSING, dataclasses.MISSING, False


def gather_mro_fields(cls, bm_cls, frames_box):
    fields, plan, is_bm = {}, [], issubclass(cls, bm_cls)
    extra_ns = {b.__name__: b for b in cls.__mro__ if b not in (object, bm_cls)}
    for base in reversed(cls.__mro__):
        if base in (object, bm_cls):
            continue
        own = base.__dict__
        if base in _PYD_RAW_FIELDS_CACHE and base is not cls:
            fields.update(_PYD_RAW_FIELDS_CACHE[base])
            continue
        cached, dc_fields, to_strip, declared = own.get(_CONSTRAINTS_CACHE), own.get('__dataclass_fields__') or None, {}, []
        for name, ann in own.get('__annotations__', {}).items():
            if name in ('model_config', 'model_computed_fields') or name.startswith('__') or (is_bm and name.startswith('_')):
                continue
            resolved = _resolve_pyd_ref(ann, base.__module__, frames_box, extra_ns)
            if _is_ignored_annotation(resolved) or resolved is ClassVar or get_origin(resolved) is ClassVar:
                continue
            cdict, pmeta, has_def, def_val, raw_def, raw_fac, strip = _extract_field_attr(own, cached, dc_fields, name, is_bm, bm_cls)
            if strip:
                to_strip[name] = (dict(cdict) or None, has_def, _copy_tree(def_val) if has_def else None)
            fields[name] = (ann, resolved, base.__module__, cdict, pmeta, has_def, def_val, raw_def, raw_fac)
            declared.append(name)
        plan.append((base, to_strip, declared))
    return fields, plan, extra_ns


def compile_class_into_pa(pa, cls, raw_fields, cfg, frames_box, extra_ns, adapter_cls, bm_cls):
    cdict, sub_models, mut_defaults, finfos, fmetas, a2f, f2a, frozen_f = {}, {}, [], {}, {}, {}, {}, set()
    has_tr, alias_gen = False, cfg.get('alias_generator')
    for fname, (ann, resolved, mod_name, c_over, raw_pm, has_def, def_val, raw_def, raw_fac) in raw_fields.items():
        spec, sub_pa, ann_pm = _compile_pyd_type(resolved, mod_name, frames_box, cfg, adapter_cls, extra_ns)
        pmeta = {**ann_pm, **raw_pm}
        _apply_constraint_meta(spec, c_over) if c_over else None
        if has_def:
            spec['default'] = def_val
            if isinstance(def_val, (dict, list, set, _FactorySentinel, bm_cls)) or _is_plain_instance(def_val):
                mut_defaults.append((fname, def_val))
        if sub_pa is not None:
            sub_models[fname] = sub_pa
            has_tr = has_tr or sub_pa._has_transforms
        has_tr = has_tr or bool(_TRANSFORM_KEYS & spec.keys())
        cdict[fname], fmetas[fname] = spec, pmeta
        frozen_f.add(fname) if pmeta.get('frozen') else None
        alias = pmeta['alias'] if 'alias' in pmeta else (alias_gen(fname) if alias_gen is not None else None)
        if alias is not None and not isinstance(alias, str):
            raise TypeError(f'alias_generator {alias_gen!r} must return str, not {type(alias)}')
        if alias:
            a2f[alias], f2a[fname] = fname, alias
        finfos[fname] = FieldInfo(annotation=ann, default=raw_def, default_factory=raw_fac, optional=bool(spec.get('optional')), alias=alias, frozen=bool(pmeta.get('frozen')), description=pmeta.get('description'), title=pmeta.get('title'), examples=pmeta.get('examples'), constraints=c_over)
    pa._counter_dict, pa._allowed_keys, pa._frozen_fields, pa._sub_models = cdict, frozenset(cdict), frozenset(frozen_f), sub_models
    pa._fast_fields = tuple((fn, sp, _make_fast_eval(sp), ('default' in sp or bool(sp.get('optional')))) for fn, sp in cdict.items())
    pa._exec_fields = tuple(
        (fn, _build_pa_field_eval(fn, sp, fe), ('default' in sp), sp.get('default'), bool(sp.get('optional')))
        for fn, sp, fe, _ in pa._fast_fields
    )
    pa._mutable_defaults, pa._has_mutable_defaults, pa._has_transforms = tuple(mut_defaults), bool(mut_defaults), has_tr
    pa._model_fields, pa._field_metas, pa._alias_to_field, pa._field_to_alias, pa._has_aliases = finfos, fmetas, a2f, f2a, bool(a2f)
    pa._model_before, pa._model_wrap, pa._field_validators, pa._model_after = collect_validators(cls, bm_cls, tuple(cdict))


def _build_pa_field_eval(fn, sp, fe):
    vfn = _pt._PYD_VALIDATORS.get(sp['type']) or _pt._maat_types[sp['type']]
    if 'pre_transform' in sp or 'transform' in sp:
        base = lambda v, _fn=fn, _sp=sp, _vf=vfn: get_transformation_func(_sp, 'transform')(_vf(get_transformation_func(_sp, 'pre_transform')(v), _fn, _sp))  # noqa: E731
        return (lambda v, _b=base: None if v is None else _b(v)) if sp.get('nullable') else base
    if fe is not None:
        return fe
    base = lambda v, _fn=fn, _sp=sp, _vf=vfn: _vf(v, _fn, _sp)  # noqa: E731
    return (lambda v, _b=base: None if v is None else _b(v)) if sp.get('nullable') else base


def _run_pa_dict(pa, input_dict):
    if not (type(input_dict) is dict and input_dict.keys() <= pa._allowed_keys):
        if not isinstance(input_dict, dict) or not (input_dict.keys() <= pa._allowed_keys):
            raise Invalid('invalid keys')
    out = {}
    for fn, eval_fn, has_def, def_val, is_opt in pa._exec_fields:
        if fn in input_dict:
            out[fn] = eval_fn(input_dict[fn])
        elif has_def:
            out[fn] = def_val
        elif not is_opt:
            raise Invalid(f'key:"{fn}" is not set')
    return out


def new_pa_instance(adapter_cls, tp):
    pa_base, bm_cls = _RUNTIME['pa'], _RUNTIME['bm']
    if adapter_cls is pa_base and isinstance(tp, type):
        cached_pa = tp.__dict__.get('__maat_pa__') or _PYDANTIC_CACHE.get(tp)
        if cached_pa is not None:
            return cached_pa
    is_cls = isinstance(tp, type) and _is_valid_schema_type(tp) and tp not in _pt._DIRECT_TYPE_MAP and not issubclass(tp, enum.Enum)
    if not is_cls:
        inst = object.__new__(adapter_cls)
        inst._title = getattr(tp, '__name__', str(tp))
        spec, sub_pa, _ = _compile_pyd_type(tp, getattr(tp, '__module__', '__main__'), [], {'strict': False, 'str_strip_whitespace': False, 'coerce_numbers_to_str': False}, pa_base)
        if sub_pa is not None:
            spec['sub_pa'] = sub_pa
        inst._standalone = (_attach_sub_fast_eval(spec), sub_pa)
        return inst
    with _COMPILE_LOCK:
        if adapter_cls is pa_base and (tp in _PYDANTIC_CACHE or tp in _IN_PROGRESS):
            return _PYDANTIC_CACHE.get(tp) or _IN_PROGRESS[tp]
        inst = object.__new__(adapter_cls)
        inst._standalone = None
        if adapter_cls is pa_base:
            _IN_PROGRESS[tp] = inst
        try:
            init_pa_cls(inst, tp, pa_base, bm_cls)
        finally:
            _IN_PROGRESS.pop(tp, None) if adapter_cls is pa_base else None
        if adapter_cls is pa_base:
            _PYDANTIC_CACHE[tp] = inst
            if issubclass(tp, bm_cls):
                setattr(tp, '__maat_pa__', inst)
        return inst


def init_pa_cls(pa, cls, pa_base, bm_cls):
    has_d = _has_instance_dict(cls)
    if not has_d and not any('__dataclass_params__' in b.__dict__ for b in cls.__mro__):
        raise TypeError(f'{cls.__name__} defines __slots__ without __dict__')
    cfg, frames = read_model_config(cls, bm_cls), []
    pa._cls_ref, pa._cls_name, pa._is_slotted, pa._config = weakref.ref(cls), cls.__name__, not has_d, cfg
    pa._extra_mode, pa._frozen, pa._populate_by_name = cfg['extra'], bool(cfg['frozen']), bool(cfg['populate_by_name'])
    pa._from_attributes, pa._loc_by_alias, pa._validate_assignment = bool(cfg['from_attributes']), bool(cfg['loc_by_alias']), bool(cfg['validate_assignment'])
    pa._counter_dict, pa._sub_models, pa._has_transforms, pa._fast_dict_ok = {}, {}, False, False
    raw_fields, plan, extra_ns = gather_mro_fields(cls, bm_cls, frames)
    compile_class_into_pa(pa, cls, raw_fields, cfg, frames, extra_ns, pa_base, bm_cls)
    pa._runner = lambda d, _pa=pa: _run_pa_dict(_pa, d)
    pa._fast_dict_ok = not (pa._is_slotted or pa._has_aliases or pa._model_before or pa._model_wrap or pa._field_validators or pa._model_after)
    pa._fast_no_allow = pa._fast_dict_ok and pa._extra_mode != 'allow'
    pa._fast_fn = fast_validate_dict
    if cls not in _PYD_RAW_FIELDS_CACHE:
        _PYD_RAW_FIELDS_CACHE[cls] = dict(raw_fields)
    for base, to_strip, declared in plan:
        _commit_base(base, to_strip, declared)


def _call_fval(fn, needs_info, cls, val, info, ve_cls):
    try:
        return fn(cls, val, info) if needs_info else fn(cls, val)
    except ve_cls as exc:
        raise _PydMultiError(exc.errors()) from exc
    except (ValueError, AssertionError) as exc:
        is_ve = isinstance(exc, ValueError)
        raise _PydFieldError('value_error' if is_ve else 'assertion_error', f"{'Value error' if is_ve else 'Assertion failed'}, {exc}", val, {'error': exc}) from exc


def _eval_plain_field(spec, v, strict_ov, from_json, context):
    if v is None and spec.get('nullable'):
        return None
    try:
        return _eval_item_spec(v, spec, strict_override=strict_ov, from_json=from_json, context=context)
    except Invalid as exc:
        if isinstance(exc, (_PydFieldError, _PydMultiError)):
            raise
        raise _PydFieldError('value_error', str(exc), v) from exc


def _run_core_step(cls, spec, v, info, strict_ov, from_json, before_h, plain_h, after_h, ve_cls):
    for fn, ni in before_h:
        v = _call_fval(fn, ni, cls, v, info, ve_cls)
    if plain_h:
        for fn, ni in plain_h:
            v = _call_fval(fn, ni, cls, v, info, ve_cls)
    else:
        v = _eval_plain_field(spec, v, strict_ov, from_json, info.context)
    for fn, ni in after_h:
        v = _call_fval(fn, ni, cls, v, info, ve_cls)
    return v


def eval_field_pipeline(pa, fname, spec, raw_val, info, strict_ov, from_json, ve_cls):
    cls, hooks = pa.cls, pa._field_validators.get(fname, ())
    if not hooks:
        return _eval_plain_field(spec, raw_val, strict_ov, from_json, info.context)
    bh, ph, ah = [(f, i) for m, f, i in hooks if m == 'before'], [(f, i) for m, f, i in hooks if m == 'plain'], [(f, i) for m, f, i in hooks if m == 'after']
    runner = lambda v: _run_core_step(cls, spec, v, info, strict_ov, from_json, bh, ph, ah, ve_cls)  # noqa: E731
    for wf, wi in reversed([(f, i) for m, f, i in hooks if m == 'wrap']):
        prev = runner

        def _make_wrap(w_fn, w_i, inner):
            def _handler(hv):
                try:
                    return inner(hv)
                except (_PydFieldError, _PydMultiError) as exc:
                    errs = _err_to_list(exc, (fname,))
                    raise ve_cls(None, errors=errs, title=cls.__name__) from exc
            return lambda wv: _call_fval(lambda c, x, i=None: (w_fn(c, x, _handler, info) if w_i else w_fn(c, x, _handler)), False, cls, wv, info, ve_cls)

        runner = _make_wrap(wf, wi, prev)
    return runner(raw_val)


def _collect_forbid_extras(pa, raw_cur, errors):
    for k in raw_cur:
        if k not in pa._alias_to_field and not (k in pa._allowed_keys and (pa._field_to_alias.get(k) is None or (pa._populate_by_name and pa._field_to_alias[k] not in raw_cur))):
            errors.append({'type': 'extra_forbidden', 'loc': (k,), 'msg': 'Extra inputs are not permitted', 'input': raw_cur[k]})


def validate_fields_slow(pa, raw_cur, mapped, strict_ov, from_json, context, vinfo_cls, ve_cls, bm_cls, collect_only=False):
    validated, errors, fvals = {}, [], pa._field_validators
    for fname, spec in pa._counter_dict.items():
        alias = pa._field_to_alias.get(fname)
        loc_k = alias if (pa._loc_by_alias and alias and (alias in raw_cur or fname not in raw_cur or not pa._populate_by_name)) else fname
        if fname not in mapped:
            if 'default' in spec:
                if not collect_only or fvals:
                    validated[fname] = clone_default(spec['default'], bm_cls, materialize=True)
            elif not spec.get('optional'):
                errors.append({'type': 'missing', 'loc': (loc_k,), 'msg': 'Field required', 'input': raw_cur})
            continue
        try:
            validated[fname] = eval_field_pipeline(pa, fname, spec, mapped[fname], vinfo_cls(field_name=fname, context=context, data=dict(validated)), strict_ov, from_json, ve_cls) if fname in fvals else _eval_plain_field(spec, mapped[fname], strict_ov, from_json, context)
        except (_PydFieldError, _PydMultiError) as exc:
            errors.extend(_err_to_list(exc, (loc_k,)))
    if pa._extra_mode == 'forbid':
        _collect_forbid_extras(pa, raw_cur, errors)
    return validated, errors


def _remap_pa_input(pa, raw):
    if not pa._has_aliases and (pa._extra_mode == 'forbid' or (pa._extra_mode == 'ignore' and raw.keys() <= pa._allowed_keys)):
        return raw, {}, set(raw.keys())
    mapped, extras, sset = {}, {}, set()
    for k, v in raw.items():
        if k in pa._alias_to_field:
            fn = pa._alias_to_field[k]
            if fn in mapped and pa._extra_mode == 'forbid':
                mapped[k] = v
            else:
                mapped[fn] = v
                sset.add(fn)
        elif k in pa._allowed_keys and (not pa._has_aliases or k not in pa._field_to_alias or pa._populate_by_name):
            if k not in mapped:
                mapped[k] = v
                sset.add(k)
            elif pa._extra_mode == 'forbid':
                mapped[f'__dup__{k}'] = v
        elif pa._extra_mode == 'forbid':
            mapped[k] = v
        elif pa._extra_mode == 'allow':
            extras[k] = v
    return mapped, extras, sset


def _extract_obj_dict(pa, cur, use_attrs, bm_cls):
    if isinstance(cur, pa.cls) or (not issubclass(pa.cls, bm_cls) and _is_plain_instance(cur)):
        return {**_instance_to_shallow_dict(cur), **(lookup_extra_live(cur) or {})}, (lookup_fields_set(cur) if isinstance(cur, pa.cls) else None)
    if use_attrs and not isinstance(cur, (int, float, str, bytes, bytearray, list, tuple, set, frozenset)):
        out = {}
        for fn in pa._counter_dict:
            al = pa._field_to_alias.get(fn)
            if al and hasattr(cur, al):
                out[al] = getattr(cur, al)
            elif hasattr(cur, fn):
                out[fn] = getattr(cur, fn)
        return out, None
    return None, None


def _prepare_pa_dict(pa, data, from_attrs, context):
    vinfo_cls, ve_cls, bm_cls = _RUNTIME['vinfo'], _RUNTIME['ve'], _RUNTIME['bm']
    cur, cname = data, pa.cls.__name__
    for fn, ni in pa._model_before:
        try:
            cur = fn(pa.cls, cur, vinfo_cls(context=context)) if ni else fn(pa.cls, cur)
        except ve_cls:
            raise
        except (ValueError, AssertionError) as exc:
            errs = format_hook_exc(exc, (), data)
            raise ve_cls(format_validation_message(cname, errs), errors=errs, title=cname) from exc
    if isinstance(cur, dict):
        return (cur if type(cur) is dict else dict(cur)), None
    use_attrs = pa._from_attributes if from_attrs is None else bool(from_attrs)
    ext, preset = _extract_obj_dict(pa, cur, use_attrs, bm_cls)
    if ext is not None:
        return ext, preset
    tp, msg = ('model_attributes_type', 'Input should be a valid dictionary or object to extract fields from') if use_attrs else ('model_type', f'Input should be a valid dictionary or instance of {cname}')
    errs = [{'type': tp, 'loc': (), 'msg': msg, 'input': cur}]
    raise ve_cls(format_validation_message(cname, errs), errors=errs, title=cname)


def _hydrate_pa_instance(pa, validated, target, extras, preset, sset, context):
    vinfo_cls = _RUNTIME['vinfo']
    inst = _bind_instance_data(pa._cls_ref(), pa._is_slotted, validated) if target is None else target
    if target is not None:
        if not pa._is_slotted:
            object.__setattr__(inst, '__dict__', validated)
        else:
            for k, v in validated.items():
                object.__setattr__(inst, k, v)
    if pa._extra_mode == 'allow' and not pa._is_slotted:
        get_or_init_extra_dict(inst, extras)
    if preset is not None or extras or len(sset) != len(validated):
        record_fields_set(inst, preset if preset is not None else frozenset((*sset, *(() if pa._is_slotted else extras))))
    for ma_fn, ni in pa._model_after:
        res = ma_fn(inst, vinfo_cls(context=context)) if ni else ma_fn(inst)
        inst = res if res is not None else inst
    return inst


def _materialize_mut_defaults(pa, validated, bm_cls):
    for fn, _ in pa._mutable_defaults:
        v = validated.get(fn)
        if isinstance(v, _FactorySentinel) or v is pa._counter_dict[fn].get('default'):
            validated[fn] = clone_default(v, bm_cls, materialize=True)


def _collect_fast_dict_errors(pa, data, mapped):
    errors = []
    for fname, spec, fe, is_opt in pa._fast_fields:
        if fname not in mapped:
            if not is_opt:
                errors.append({'type': 'missing', 'loc': (fname,), 'msg': 'Field required', 'input': data})
            continue
        v = mapped[fname]
        try:
            fe(v) if fe is not None else _eval_plain_field(spec, v, None, False, None)
        except (_PydFieldError, _PydMultiError) as exc:
            errors.extend(_err_to_list(exc, (fname,)))
    if pa._extra_mode == 'forbid':
        _collect_forbid_extras(pa, data, errors)
    return errors


def fast_validate_dict(pa, data):
    mapped, retried = data, False
    while True:
        try:
            validated = pa._runner(mapped)
            break
        except Invalid as exc:
            if not retried and not isinstance(exc, (_PydFieldError, _PydMultiError)) and pa._extra_mode == 'ignore' and not pa._allowed_keys.issuperset(data):
                mapped, retried = {k: v for k, v in data.items() if k in pa._allowed_keys}, True
                continue
            raise _PydMultiError(_collect_fast_dict_errors(pa, data, mapped)) from None
    if pa._has_mutable_defaults:
        _materialize_mut_defaults(pa, validated, _RUNTIME['bm'])
    inst = object.__new__(pa._cls_ref())
    object.__setattr__(inst, '__dict__', validated)
    if len(mapped) != len(validated):
        record_fields_set(inst, frozenset(mapped))
    return inst


def _run_pa_core(pa, data, target, strict, from_attrs, from_json, context):
    vinfo_cls, ve_cls, bm_cls = _RUNTIME['vinfo'], _RUNTIME['ve'], _RUNTIME['bm']
    cname, raw_dict, mapped = pa._cls_name, {}, None
    try:
        raw_dict, preset = _prepare_pa_dict(pa, data, from_attrs, context)
        mapped, extras, sset = _remap_pa_input(pa, raw_dict)
        if pa._field_validators or context is not None or strict is not None or from_json:
            validated, errs = validate_fields_slow(pa, raw_dict, mapped, strict, from_json, context, vinfo_cls, ve_cls, bm_cls)
            if errs:
                raise ve_cls(None, errors=errs, title=cname)
        else:
            validated = pa._runner(mapped)
            if pa._has_mutable_defaults:
                _materialize_mut_defaults(pa, validated, bm_cls)
        return _hydrate_pa_instance(pa, validated, target, extras, preset, sset, context)
    except ve_cls:
        raise
    except Invalid:
        eff_map = mapped if mapped is not None else _remap_pa_input(pa, raw_dict)[0]
        _, errs = validate_fields_slow(pa, raw_dict, eff_map, strict, from_json, context, vinfo_cls, ve_cls, bm_cls, collect_only=True)
        raise ve_cls(None, errors=errs, title=cname) from None
    except (ValueError, AssertionError) as exc:
        errs = format_hook_exc(exc, (), data)
        raise ve_cls(None, errors=errs, title=cname) from exc


def _run_model_wraps(pa, data, runner, context):
    vinfo_cls, ve_cls = _RUNTIME['vinfo'], _RUNTIME['ve']
    for mw_fn, ni in reversed(pa._model_wrap):
        prev, info, cls = runner, vinfo_cls(context=context), pa.cls

        def _wrap(wf, wi, inner):
            def _call(d):
                try:
                    return wf(cls, d, inner, info) if wi else wf(cls, d, inner)
                except ve_cls:
                    raise
                except (ValueError, AssertionError) as exc:
                    errs = format_hook_exc(exc, (), d)
                    raise ve_cls(None, errors=errs, title=cls.__name__) from exc
            return _call

        runner = _wrap(mw_fn, ni, prev)
    return runner(data)


def can_fast_dict(pa, obj):
    return pa._fast_dict_ok and type(obj) is dict and (pa._extra_mode != 'allow' or obj.keys() <= pa._allowed_keys)


def run_into_pa(pa, data, target=None, strict=None, from_attributes=None, from_json=False, context=None):
    if target is None and strict is None and not from_json and context is None and can_fast_dict(pa, data):
        try:
            return fast_validate_dict(pa, data)
        except _PydMultiError as exc:
            raise _RUNTIME['ve'](None, errors=exc.errors, title=pa._cls_name) from None
    if not pa._model_wrap:
        return _run_pa_core(pa, data, target, strict, from_attributes, from_json, context)
    return _run_model_wraps(pa, data, lambda d: _run_pa_core(pa, d, target, strict, from_attributes, from_json, context), context)


def apply_assignment_pa(pa, inst, fname, value):
    vinfo_cls, ve_cls = _RUNTIME['vinfo'], _RUNTIME['ve']
    cname = pa.cls.__name__
    try:
        coerced = eval_field_pipeline(pa, fname, pa._counter_dict[fname], value, vinfo_cls(field_name=fname, data=dict(_instance_to_shallow_dict(inst))), None, False, ve_cls)
    except (_PydFieldError, _PydMultiError) as exc:
        errs = _err_to_list(exc, (fname,))
        raise ve_cls(format_validation_message(cname, errs), errors=errs, title=cname) from exc
    had_prev, prev = hasattr(inst, fname), getattr(inst, fname, None)
    object.__setattr__(inst, fname, coerced)
    try:
        for ma_fn, ni in pa._model_after:
            ma_fn(inst, vinfo_cls()) if ni else ma_fn(inst)
    except (ValueError, AssertionError) as exc:
        if had_prev:
            object.__setattr__(inst, fname, prev)
        errs = format_hook_exc(exc, (), inst)
        raise ve_cls(format_validation_message(cname, errs), errors=errs, title=cname) from exc


def _to_pydantic_core_error(pc_mod, title, errors):
    custom_cls = getattr(pc_mod, 'PydanticCustomError', None)
    lines = [{'type': e['type'], 'loc': tuple(e['loc']), 'input': e.get('input'), **({'ctx': dict(e['ctx'])} if 'ctx' in e else {})} for e in errors]
    try:
        return pc_mod.ValidationError.from_exception_data(title, lines)
    except Exception:
        return pc_mod.ValidationError.from_exception_data(title, [{'type': custom_cls(e['type'], e['msg']), 'loc': tuple(e['loc']), 'input': e.get('input')} for e in errors])


def build_core_schema(cls, pa, ve_cls):
    pc_mod = sys.modules['pydantic_core']
    cs = pc_mod.core_schema
    has_wrap = hasattr(cs, 'with_info_wrap_validator_function')

    def _val_fn(val, h_or_i=None, info=None):
        eff_i, from_attrs = (info if has_wrap else h_or_i), None
        if has_wrap and not isinstance(val, (dict, cls)) and not pa._model_before and not pa._model_wrap:
            h_or_i(val)
            from_attrs = True
        try:
            return pa.validate_python(val, from_attributes=from_attrs, context=getattr(eff_i, 'context', None), _from_json=(getattr(eff_i, 'mode', 'python') == 'json'))
        except ve_cls as exc:
            raise _to_pydantic_core_error(pc_mod, cls.__name__, exc.errors()) from exc

    def _ser_fn(val, info=None):
        return pa.dump_python(val, mode=getattr(info, 'mode', 'json'), by_alias=getattr(info, 'by_alias', True), include=getattr(info, 'include', None), exclude=getattr(info, 'exclude', None), exclude_unset=getattr(info, 'exclude_unset', False), exclude_defaults=getattr(info, 'exclude_defaults', False), exclude_none=getattr(info, 'exclude_none', False))

    ser = cs.plain_serializer_function_ser_schema(_ser_fn, return_schema=cs.dict_schema(), **({'info_arg': True} if has_wrap else {}))
    if has_wrap:
        return cs.with_info_wrap_validator_function(_val_fn, cs.model_fields_schema({}, model_name=cls.__name__, from_attributes=pa._from_attributes), ref=f'{cls.__module__}.{cls.__qualname__}:{id(cls)}', serialization=ser)
    return cs.no_info_plain_validator_function(_val_fn, serialization=ser)


def install_pydantic_bridge(bm_cls, pyd_mod=None):
    eff_mod = pyd_mod if pyd_mod is not None else sys.modules.get('pydantic')
    pyd_bm = getattr(eff_mod, 'BaseModel', None)
    if pyd_bm is None:
        if pyd_mod is None and not any(isinstance(f, _PydanticImportHook) for f in sys.meta_path):
            sys.meta_path.insert(0, _PydanticImportHook(bm_cls))
        return
    if _BRIDGE_STATE['installed']:
        return
    mc = type(pyd_bm)
    orig_sub, orig_inst = mc.__dict__.get('__subclasscheck__', type.__subclasscheck__), mc.__dict__.get('__instancecheck__', type.__instancecheck__)
    mc.__subclasscheck__ = lambda c, sub: bool(orig_sub(c, sub) or (c is pyd_bm and isinstance(sub, type) and issubclass(sub, bm_cls)))
    mc.__instancecheck__ = lambda c, inst: bool(orig_inst(c, inst) or (c is pyd_bm and isinstance(inst, bm_cls)))
    _BRIDGE_STATE['installed'] = True


class _PydanticImportHook(importlib.abc.MetaPathFinder):
    def __init__(self, bm_cls):
        self._bm, self._busy = bm_cls, False

    def find_spec(self, fullname, path, target=None):
        if fullname != 'pydantic' or self._busy or _BRIDGE_STATE['installed']:
            return None
        self._busy = True
        try:
            for finder in sys.meta_path:
                if finder is not self and hasattr(finder, 'find_spec'):
                    spec = finder.find_spec(fullname, path, target)
                    if spec is not None and spec.loader is not None:
                        orig_exec = spec.loader.exec_module

                        def _wrapped(module, _orig=orig_exec, _bm=self._bm):
                            _orig(module)
                            install_pydantic_bridge(_bm, module)

                        spec.loader.exec_module = _wrapped
                        return spec
            return None
        finally:
            self._busy = False


def _is_cprop(cls, name):
    return any(isinstance(b.__dict__.get(name), cached_property) for b in cls.__mro__)


def _raise_frz(cname, tp, msg, name, val):
    errs = [{'type': tp, 'loc': (name,), 'msg': msg, 'input': val}]
    raise _RUNTIME['ve'](format_validation_message(cname, errs), errors=errs, title=cname)


def _model_setattr(self, name, value):
    cls, bm_cls, pa = type(self), _RUNTIME['bm'], _RUNTIME['pa'](type(self))
    if _is_cprop(cls, name):
        return object.__setattr__(self, name, value)
    if pa._frozen or name in pa._frozen_fields:
        _raise_frz(cls.__name__, 'frozen_instance' if pa._frozen else 'frozen_field', 'Instance is frozen' if pa._frozen else 'Field is frozen', name, value)
    if name in pa._allowed_keys:
        apply_assignment_pa(pa, self, name, value) if pa._validate_assignment else object.__setattr__(self, name, value)
        return add_field_to_set(self, name)
    if name.startswith('_') or any(name in b.__dict__ for b in cls.__mro__ if b not in (object, bm_cls)):
        return object.__setattr__(self, name, value)
    if pa._extra_mode == 'allow':
        get_or_init_extra_dict(self)[name] = value
        return add_field_to_set(self, name)
    raise ValueError(f'"{cls.__name__}" object has no field "{name}"')


def _model_delattr(self, name):
    cls = type(self)
    if not _is_cprop(cls, name):
        pa = _RUNTIME['pa'](cls)
        if pa._frozen or name in pa._frozen_fields:
            _raise_frz(cls.__name__, 'frozen_instance' if pa._frozen else 'frozen_field', 'Instance is frozen' if pa._frozen else 'Field is frozen', name, None)
    object.__delattr__(self, name)


def _model_getattr(self, name):
    if not (name.startswith('__') and name.endswith('__')) and _RUNTIME['pa'](type(self))._extra_mode == 'allow':
        ex = lookup_extra_live(self)
        if ex is not None and name in ex:
            return ex[name]
    raise AttributeError(f'{type(self).__name__!r} object has no attribute {name!r}')


def _model_iter(self):
    pa = _RUNTIME['pa'](type(self))
    raw = self.__dict__ if not pa._is_slotted else _instance_to_shallow_dict(self)
    for fname in pa._counter_dict:
        if fname in raw:
            yield fname, raw[fname]
    if pa._extra_mode == 'allow':
        yield from (lookup_extra_live(self) or {}).items()


def _model_eq(self, other):
    if type(self) is not type(other):
        return NotImplemented
    d1 = self.__dict__ if _has_instance_dict(type(self)) else _instance_to_shallow_dict(self)
    d2 = other.__dict__ if _has_instance_dict(type(other)) else _instance_to_shallow_dict(other)
    return bool(d1 == d2 and (lookup_extra_live(self) or None) == (lookup_extra_live(other) or None))


def _model_construct(cls, _fields_set=None, **values):
    pa, bm_cls = _RUNTIME['pa'](cls), _RUNTIME['bm']
    fdata = {fn: (values[fn] if fn in values else clone_default(sp['default'], bm_cls, materialize=True)) for fn, sp in pa._counter_dict.items() if fn in values or 'default' in sp}
    extras = {}
    for k, v in values.items():
        if k not in pa._counter_dict:
            (extras if (pa._extra_mode == 'allow' and not pa._is_slotted) else fdata)[k] = v
    inst = _bind_instance_data(cls, pa._is_slotted, fdata)
    if pa._extra_mode == 'allow' and not pa._is_slotted:
        get_or_init_extra_dict(inst, extras)
    record_fields_set(inst, frozenset(_fields_set if _fields_set is not None else values.keys()))
    return inst


def _model_copy(self, *, update=None, deep=False):
    raw = copy.deepcopy(_instance_to_shallow_dict(self)) if deep else _instance_to_shallow_dict(self)
    fset, ex = set(self.model_fields_set), lookup_extra_live(self)
    if ex:
        raw.update(copy.deepcopy(ex) if deep else dict(ex))
    if update:
        raw.update(update)
        fset.update(update.keys())
    return _model_construct(type(self), _fields_set=fset, **raw)


def _model_deepcopy(self, memo):
    inst = object.__new__(type(self))
    memo[id(self)] = inst
    ex = lookup_extra_live(self)
    bind_state(inst, copy.deepcopy(_instance_to_shallow_dict(self), memo), frozenset(self.model_fields_set), copy.deepcopy(ex, memo) if ex is not None else None)
    return inst


def attach_hash(cls, bm_cls, pa_cls):
    if '__hash__' not in cls.__dict__:
        if read_model_config(cls, bm_cls)['frozen']:
            cls.__hash__ = lambda s: hash((type(s), *((s.__dict__ if not pa_cls(type(s))._is_slotted else _instance_to_shallow_dict(s)).get(k) for k in pa_cls(type(s))._counter_dict)))
        elif not any('__hash__' in b.__dict__ and b.__dict__['__hash__'] is not None for b in cls.__mro__[1:] if b not in (object, bm_cls)):
            cls.__hash__ = None


def attach_model_dunders(bm_cls, adapter_cls, ve_cls, vinfo_cls):
    _RUNTIME.update({'bm': bm_cls, 'pa': adapter_cls, 've': ve_cls, 'vinfo': vinfo_cls})
    bm_cls.__setattr__, bm_cls.__delattr__, bm_cls.__getattr__ = _model_setattr, _model_delattr, _model_getattr
    bm_cls.__iter__, bm_cls.__eq__ = _model_iter, _model_eq
    bm_cls.__str__ = lambda s: ' '.join(f'{k}={v!r}' for k, v in _model_iter(s))
    bm_cls.__repr__ = lambda s: f"{type(s).__name__}({', '.join(f'{k}={v!r}' for k, v in _model_iter(s))})"
    bm_cls.__getstate__ = lambda s: {'__dict__': _instance_to_shallow_dict(s), '_fields_set': s.model_fields_set, '_extra': dict(ex) if (ex := lookup_extra_live(s)) is not None else None}
    bm_cls.__setstate__ = lambda s, st: bind_state(s, st['__dict__'], frozenset(st['_fields_set']), st['_extra'])
    bm_cls.__copy__ = lambda s: _model_copy(s, deep=False)
    bm_cls.__deepcopy__ = _model_deepcopy
    bm_cls.model_construct = bm_cls.construct = classmethod(_model_construct)
    bm_cls.model_copy = bm_cls.copy = _model_copy
