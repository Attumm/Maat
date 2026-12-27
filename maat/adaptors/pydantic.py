import copy
import dataclasses
import enum
from functools import cached_property
import inspect
import json
import sys
import threading
from typing import Any, Callable, ClassVar, Dict, Generic, Iterator, List, Optional, Set, Tuple, Type, TypeVar, Union, get_origin
import weakref

from ..exceptions import Invalid
from ..maat import scale as _scale, validate as _validate
from . import _pydantic_types as _pt
from ._pydantic_bridge import (
    _PydanticImportHook,
    add_field_to_set,
    bind_state,
    clone_default,
    compact_or_indented_json,
    dump_any_value,
    get_or_init_extra_dict,
    install_pydantic_bridge,
    is_mutable_default,
    json_safe_err_val,
    lookup_extra_live,
    lookup_fields_set,
    parameterize_generic_model,
    record_fields_set,
    should_skip_by_inc_exc,
)
from ._pydantic_types import (
    _PydFieldError,
    _PydMultiError,
    _apply_constraint_meta,
    _compile_pyd_type,
    _err_to_list,
    _eval_item_spec,
    _resolve_pyd_ref,
    _spec_to_json_schema,
)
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
)

T = TypeVar('T')

_PYDANTIC_CACHE: 'weakref.WeakKeyDictionary[type, PydanticAdapter[Any]]' = weakref.WeakKeyDictionary()
_COMPILE_LOCK = threading.RLock()
_IN_PROGRESS: 'Dict[type, PydanticAdapter[Any]]' = {}
_PYD_FIELD_KW = (
    'ge', 'gt', 'le', 'lt', 'multiple_of', 'min_length', 'max_length',
    'pattern', 'strict', 'allow_inf_nan', 'coerce_numbers_to_str',
)


class ValidationInfo:
    __slots__ = ('context', 'data', 'field_name')

    def __init__(
        self,
        field_name: Optional[str] = None,
        context: Any = None,
        data: Optional[Dict[str, Any]] = None,
    ):
        self.field_name = field_name
        self.context = context
        self.data: Dict[str, Any] = data if data is not None else {}


def ConfigDict(**kwargs: Any) -> Dict[str, Any]:  # noqa: N802
    return dict(kwargs)


def _is_real_dataclass(cls: type) -> bool:
    return any('__dataclass_params__' in b.__dict__ for b in cls.__mro__)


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
        serializable = [{k: (list(v) if k == 'loc' else json_safe_err_val(v)) for k, v in e.items()} for e in raw_list]
        return compact_or_indented_json(serializable, indent)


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
        constraints: Optional[Dict[str, Any]] = None,
    ):
        self.annotation = annotation
        self._default = default
        self._default_factory = default_factory
        self._optional = optional
        self.alias = alias
        self.validation_alias = alias
        self.serialization_alias = alias
        self.alias_priority = 2 if alias is not None else None
        self.frozen = frozen
        self.description = description
        self.title = title
        self.examples = examples
        self._constraints = dict(constraints) if constraints else {}

    @property
    def default(self) -> Any:
        if self._default is dataclasses.MISSING:
            pc = sys.modules.get('pydantic_core')
            return getattr(pc, 'PydanticUndefined', dataclasses.MISSING)
        return self._default

    @property
    def default_factory(self) -> Any:
        return None if self._default_factory is dataclasses.MISSING else self._default_factory

    @property
    def metadata(self) -> List[Any]:
        if not self._constraints:
            return []
        pyd = sys.modules.get('pydantic')
        p_field = getattr(pyd, 'Field', None)
        pkw = {k: v for k, v in self._constraints.items() if k in _PYD_FIELD_KW}
        return [p_field(**pkw)] if (p_field is not None and pkw) else [dict(self._constraints)]

    def get_default(self, *, call_default_factory: bool = False) -> Any:
        if self._default is not dataclasses.MISSING:
            return clone_default(self._default, BaseModel)
        if self._default_factory is not dataclasses.MISSING:
            return self._default_factory() if call_default_factory else None
        return self.default

    def is_required(self) -> bool:
        return not self._optional and self._default is dataclasses.MISSING and self._default_factory is dataclasses.MISSING

    def __repr__(self) -> str:
        ann_name = self.annotation.__name__ if isinstance(self.annotation, type) else str(self.annotation)
        parts = [f'annotation={ann_name}', f'required={self.is_required()}']
        if self._default is not dataclasses.MISSING:
            parts.append(f'default={self._default!r}')
        if self._default_factory is not dataclasses.MISSING:
            fac_name = getattr(self._default_factory, '__name__', repr(self._default_factory))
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
    pat = pattern if pattern is not None else regex
    maat_compat = {
        k: v for k, v in (
            ('min_length', min_length), ('max_length', max_length), ('regex', pat),
            ('min_amount', ge), ('max_amount', le), ('gt', gt), ('lt', lt),
            ('choices', choices), ('cast', cast), ('optional', optional),
        ) if v is not None
    }
    pyd_constraints = {
        k: v for k, v in (
            ('strict', strict), ('coerce_numbers_to_str', coerce_numbers_to_str),
            ('min_length', min_length), ('max_length', max_length), ('pattern', pat),
            ('ge', ge), ('gt', gt), ('le', le), ('lt', lt), ('multiple_of', multiple_of),
            ('allow_inf_nan', allow_inf_nan), ('choices', tuple(choices) if choices is not None else None),
            ('optional', optional),
        ) if v is not None
    }
    pyd_meta = {
        k: v for k, v in (
            ('alias', alias), ('frozen', frozen), ('description', description),
            ('title', title), ('examples', examples),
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
    min_pos = 4 if mode == 'wrap' else 3

    def decorator(fn: Any) -> Any:
        raw_fn = fn.__func__ if isinstance(fn, (classmethod, staticmethod)) else fn
        setattr(raw_fn, '__maat_field_validator__', (tuple(fields), mode, _accepts_info_arg(raw_fn, min_pos)))
        return classmethod(raw_fn)

    return decorator


def model_validator(*, mode: str = 'after') -> Callable[[Any], Any]:
    def decorator(fn: Any) -> Any:
        is_cm = isinstance(fn, classmethod) or mode in ('before', 'wrap')
        raw_fn = fn.__func__ if isinstance(fn, (classmethod, staticmethod)) else fn
        min_pos = 4 if mode == 'wrap' else (3 if mode == 'before' else 2)
        setattr(raw_fn, '__maat_model_validator__', (mode, _accepts_info_arg(raw_fn, min_pos)))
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
        'validate_assignment': False,
    }
    for base in reversed(cls.__mro__):
        if base in (object, BaseModel):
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


def _gather_mro_validator_fns(cls: type) -> List[Any]:
    by_attr: Dict[str, Any] = {}
    for base in reversed(cls.__mro__):
        if base in (object, BaseModel):
            continue
        for aname, attr_val in base.__dict__.items():
            if aname.startswith('__'):
                continue
            raw_fn = attr_val.__func__ if isinstance(attr_val, (classmethod, staticmethod)) else attr_val
            if callable(raw_fn) and (hasattr(raw_fn, '__maat_field_validator__') or hasattr(raw_fn, '__maat_model_validator__')):
                by_attr[aname] = raw_fn
    return list(by_attr.values())


def _collect_validators(cls: type, all_fields: Tuple[str, ...]):
    model_before: List[Tuple[Any, bool]] = []
    model_wrap: List[Tuple[Any, bool]] = []
    model_after: List[Tuple[Any, bool]] = []
    field_vals: Dict[str, List[Tuple[str, Any, bool]]] = {}
    for raw_fn in _gather_mro_validator_fns(cls):
        fv = getattr(raw_fn, '__maat_field_validator__', None)
        if fv is not None:
            fnames, fmode, finfo = fv
            for fn_name in (all_fields if '*' in fnames else fnames):
                field_vals.setdefault(fn_name, []).append((fmode, raw_fn, finfo))
        mv = getattr(raw_fn, '__maat_model_validator__', None)
        if mv is not None:
            mmode, minfo = mv
            target_list = model_wrap if mmode == 'wrap' else (model_before if mmode == 'before' else model_after)
            target_list.append((raw_fn, minfo))
    return model_before, model_wrap, field_vals, model_after


def _extract_dc_or_field_obj(dcf: dataclasses.Field, strip: bool):
    meta = dcf.metadata or {}
    raw_c = meta['pyd_constraints'] if 'pyd_constraints' in meta else (meta['maat'] if 'maat' in meta else meta)
    cdict = dict(raw_c)
    pyd_meta = dict(meta.get('pydantic') or {})
    _, has_def, def_val = _parse_dc_field(dcf)
    if has_def and dcf.default is not dataclasses.MISSING:
        def_val = clone_default(dcf.default, BaseModel)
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
            cp = clone_default(val._val, BaseModel)
            return {}, {}, True, cp, cp, dataclasses.MISSING, False
        if isinstance(val, dict) and not is_bm:
            has_d = 'default' in val
            dv = clone_default(val['default'], BaseModel) if has_d else None
            cdict = {k: v for k, v in val.items() if k != 'default'}
            return cdict, {}, has_d, dv, (dv if has_d else dataclasses.MISSING), dataclasses.MISSING, True
        if not isinstance(val, _IGNORED_CLASS_ATTRS):
            cp = clone_default(val, BaseModel)
            return {}, {}, True, cp, cp, dataclasses.MISSING, is_bm
    if cached and name in cached:
        raw_c, has_def, def_val = cached[name]
        cdict = dict(raw_c) if isinstance(raw_c, dict) else {}
        if not has_def and 'default' in cdict:
            has_def, def_val = True, clone_default(cdict.pop('default'), BaseModel)
        raw_def = def_val if has_def else dataclasses.MISSING
        return cdict, {}, has_def, def_val, raw_def, dataclasses.MISSING, False
    return {}, {}, False, None, dataclasses.MISSING, dataclasses.MISSING, False


def _gather_mro_pyd_fields(cls: type, frames_box: List[Any]):
    fields: Dict[str, Any] = {}
    commit_plan = []
    is_bm = issubclass(cls, BaseModel)
    extra_ns = {b.__name__: b for b in cls.__mro__ if b not in (object, BaseModel)}
    for base in reversed(cls.__mro__):
        if base in (object, BaseModel):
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
            if name in ('model_config', 'model_computed_fields') or name.startswith('__') or (is_bm and name.startswith('_')):
                continue
            resolved = _resolve_pyd_ref(ann, base.__module__, frames_box, extra_ns)
            if _is_ignored_annotation(resolved) or resolved is ClassVar or get_origin(resolved) is ClassVar:
                continue
            extracted = _extract_pyd_field_attr(own, cached, dc_fields, name, is_bm)
            cdict, pyd_meta, has_def, def_val, raw_def, raw_fac, strip = extracted
            if strip:
                to_strip[name] = (dict(cdict) or None, has_def, _copy_tree(def_val) if has_def else None)
            fields[name] = (ann, resolved, base.__module__, cdict, pyd_meta, has_def, def_val, raw_def, raw_fac)
            declared.append(name)
        commit_plan.append((base, to_strip, declared))
    return fields, commit_plan, extra_ns


def _format_validation_message(title: str, errors: List[Dict[str, Any]]) -> str:
    lines = [f'{len(errors)} validation error{"s" if len(errors) != 1 else ""} for {title}']
    for e in errors:
        loc_str = '.'.join(str(x) for x in e['loc']) or '__root__'
        in_v = e.get('input')
        detail = f"type={e['type']}, input_value={in_v!r}, input_type={type(in_v).__name__}"
        lines.append(f"{loc_str}\n  {e['msg']} [{detail}]")
    return '\n'.join(lines)


def _exc_to_field_err(exc: Exception, val: Any) -> Union[_PydFieldError, _PydMultiError]:
    if isinstance(exc, ValidationError):
        return _PydMultiError(exc.errors())
    msg = f'Value error, {exc}' if isinstance(exc, ValueError) else f'Assertion failed, {exc}'
    err_tp = 'value_error' if isinstance(exc, ValueError) else 'assertion_error'
    return _PydFieldError(err_tp, msg, val, {'error': exc})


def _format_hook_exc_errors(
    exc: Exception,
    prefix: Tuple[Union[str, int], ...],
    raw_data: Any,
) -> List[Dict[str, Any]]:
    msg = f'Value error, {exc}' if isinstance(exc, ValueError) else f'Assertion failed, {exc}'
    tp = 'value_error' if isinstance(exc, ValueError) else 'assertion_error'
    return [{'type': tp, 'loc': prefix, 'msg': msg, 'input': raw_data, 'ctx': {'error': exc}}]


def _call_field_validator(fn: Any, needs_info: bool, cls: type, val: Any, info: ValidationInfo) -> Any:
    try:
        return fn(cls, val, info) if needs_info else fn(cls, val)
    except (ValueError, AssertionError) as exc:
        raise _exc_to_field_err(exc, val) from exc


def _run_core_field_step(
    cls: type,
    spec: Dict[str, Any],
    v: Any,
    info: ValidationInfo,
    strict_override: Optional[bool],
    from_json: bool,
    before_h: List[Tuple[Any, bool]],
    plain_h: List[Tuple[Any, bool]],
    after_h: List[Tuple[Any, bool]],
) -> Any:
    cur_v = v
    for b_fn, b_info in before_h:
        cur_v = _call_field_validator(b_fn, b_info, cls, cur_v, info)
    if plain_h:
        for p_fn, p_info in plain_h:
            cur_v = _call_field_validator(p_fn, p_info, cls, cur_v, info)
    elif cur_v is None and spec.get('nullable'):
        cur_v = None
    else:
        try:
            cur_v = _eval_item_spec(cur_v, spec, strict_override=strict_override, from_json=from_json, context=info.context)
        except Invalid as exc:
            if isinstance(exc, (_PydFieldError, _PydMultiError)):
                raise
            raise _PydFieldError('value_error', str(exc), cur_v) from exc
    for a_fn, a_info in after_h:
        cur_v = _call_field_validator(a_fn, a_info, cls, cur_v, info)
    return cur_v


def _wrap_field_step(
    cls: type,
    fname: str,
    info: ValidationInfo,
    wf: Any,
    wi: bool,
    inner: Callable[[Any], Any],
) -> Callable[[Any], Any]:
    def _handler(hv: Any) -> Any:
        try:
            return inner(hv)
        except (_PydFieldError, _PydMultiError) as exc:
            errs = _err_to_list(exc, (fname,))
            raise ValidationError(_format_validation_message(cls.__name__, errs), errors=errs, title=cls.__name__) from exc

    def _run_wrap(wv: Any) -> Any:
        try:
            return wf(cls, wv, _handler, info) if wi else wf(cls, wv, _handler)
        except (ValueError, AssertionError) as exc:
            raise _exc_to_field_err(exc, wv) from exc

    return _run_wrap


def _resolve_field_alias(fname: str, pyd_meta: Dict[str, Any], alias_gen: Any) -> Optional[str]:
    if 'alias' in pyd_meta:
        return pyd_meta['alias']
    if alias_gen is not None:
        generated = alias_gen(fname)
        if not isinstance(generated, str):
            raise TypeError(f'alias_generator {alias_gen!r} must return str, not {type(generated)}')
        return generated
    return None


def _clone_cdict_variant(
    cdict: Dict[str, Dict[str, Any]],
    strict_val: Optional[bool],
    from_json: bool,
) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for k, spec in cdict.items():
        ns = dict(spec)
        if strict_val is not None:
            ns['strict'] = strict_val
            ns['strict_override'] = strict_val
        if from_json:
            ns['from_json'] = True
        out[k] = ns
    return out


def _lookup_model_adapter(val: Any) -> Optional['PydanticAdapter[Any]']:
    if isinstance(val, BaseModel):
        return PydanticAdapter(type(val))
    if _is_plain_instance(val):
        return _PYDANTIC_CACHE.get(type(val))
    return None


def _json_default_norm(val: Any) -> Any:
    return dump_any_value(
        val, mode='json', by_alias=True, include=None, exclude=None,
        exclude_none=False, exclude_unset=False, exclude_defaults=False,
        adapter_lookup=_lookup_model_adapter,
    )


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

    def validate_python(
        self,
        data: Any,
        *,
        strict: Optional[bool] = None,
        from_json: bool = False,
        context: Any = None,
    ) -> Any:
        try:
            return _eval_item_spec(data, self._spec, strict_override=strict, from_json=from_json, context=context)
        except (_PydFieldError, _PydMultiError) as exc:
            errs = _err_to_list(exc, ())
            raise ValidationError(_format_validation_message(self._title, errs), errors=errs, title=self._title) from exc

    def dump_python(self, val: Any, *, mode: str = 'python', **kw: Any) -> Any:
        return dump_any_value(
            val,
            mode=mode,
            by_alias=kw.get('by_alias', False),
            include=kw.get('include'),
            exclude=kw.get('exclude'),
            exclude_none=kw.get('exclude_none', False),
            exclude_unset=kw.get('exclude_unset', False),
            exclude_defaults=kw.get('exclude_defaults', False),
            adapter_lookup=_lookup_model_adapter,
        )

    def json_schema(self, by_alias: bool = True, _strict_tool: bool = False) -> Dict[str, Any]:
        return _spec_to_json_schema(
            self._spec, self._sub_pa, None, by_alias, _strict_tool,
            defs=None, visiting=None, norm_def=_json_default_norm,
        )


def _is_model_target_cls(tp: Any) -> bool:
    return (
        isinstance(tp, type)
        and _is_valid_schema_type(tp)
        and tp not in _pt._DIRECT_TYPE_MAP
        and not issubclass(tp, enum.Enum)
    )


class PydanticAdapter(Generic[T]):
    def __new__(adapter_cls, tp: Any) -> 'PydanticAdapter[T]':
        is_cls = _is_model_target_cls(tp)
        if adapter_cls is PydanticAdapter and is_cls:
            cached = _PYDANTIC_CACHE.get(tp)
            if cached is not None:
                return cached
        if not is_cls:
            inst = object.__new__(adapter_cls)
            inst._standalone = _StandaloneTypeEngine(tp)
            return inst
        with _COMPILE_LOCK:
            if adapter_cls is PydanticAdapter:
                cached = _PYDANTIC_CACHE.get(tp)
                if cached is not None:
                    return cached
                in_prog = _IN_PROGRESS.get(tp)
                if in_prog is not None:
                    return in_prog
            inst = object.__new__(adapter_cls)
            inst._standalone = None
            if adapter_cls is PydanticAdapter:
                _IN_PROGRESS[tp] = inst
            try:
                inst._init_for_class(tp)
            finally:
                if adapter_cls is PydanticAdapter:
                    _IN_PROGRESS.pop(tp, None)
            if adapter_cls is PydanticAdapter:
                _PYDANTIC_CACHE[tp] = inst
            return inst

    def _prime_stub_attrs(self, cls: Type[T], has_d: bool, cfg: Dict[str, Any]) -> None:
        self._cls_ref = weakref.ref(cls)
        self._is_slotted = not has_d
        self._config = cfg
        self._extra_mode = cfg['extra']
        self._frozen = bool(cfg['frozen'])
        self._populate_by_name = bool(cfg['populate_by_name'])
        self._from_attributes = bool(cfg['from_attributes'])
        self._loc_by_alias = bool(cfg['loc_by_alias'])
        self._validate_assignment = bool(cfg['validate_assignment'])
        self._counter_dict: Dict[str, Dict[str, Any]] = {}
        self._sub_models: Dict[str, PydanticAdapter[Any]] = {}
        self._has_transforms = False
        self._has_mutable_defaults = False
        self._has_hooks = False

    def _init_for_class(self, cls: Type[T]) -> None:
        has_d = _has_instance_dict(cls)
        if not has_d and not _is_real_dataclass(cls):
            raise TypeError(f'{cls.__name__} defines __slots__ without __dict__')
        cfg = _read_model_config(cls)
        self._prime_stub_attrs(cls, has_d, cfg)
        frames_box: List[Any] = []
        raw_fields, commit_plan, extra_ns = _gather_mro_pyd_fields(cls, frames_box)
        self._compile_class_fields(cls, raw_fields, cfg, frames_box, extra_ns)
        if '__maat_pyd_fields__' not in cls.__dict__:
            setattr(cls, '__maat_pyd_fields__', dict(raw_fields))
        for base, to_strip, declared in commit_plan:
            _commit_base(base, to_strip, declared)

    def _compile_class_fields(
        self,
        cls: type,
        raw_fields: Dict[str, Any],
        cfg: Dict[str, Any],
        frames_box: List[Any],
        extra_ns: Dict[str, Any],
    ) -> None:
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
            spec, sub_pa, ann_pmeta = _compile_pyd_type(resolved, mod_name, frames_box, cfg, PydanticAdapter, extra_ns)
            pyd_meta = {**ann_pmeta, **raw_pmeta}
            if c_over:
                _apply_constraint_meta(spec, c_over)
            if has_def:
                spec['default'] = def_val
                if is_mutable_default(def_val, BaseModel):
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
                title=pyd_meta.get('title'), examples=pyd_meta.get('examples'), constraints=c_over,
            )

        self._counter_dict = cdict
        self._variant_cdicts: Dict[Tuple[Optional[bool], bool], Dict[str, Dict[str, Any]]] = {}
        self._allowed_keys = frozenset(cdict.keys())
        self._frozen_fields = frozenset(frozen_fields)
        self._sub_models = sub_models
        self._mutable_defaults = tuple(mut_defaults)
        self._has_mutable_defaults = bool(mut_defaults)
        self._has_transforms = has_transforms
        self._runner = _scale if has_transforms else _validate
        self._model_fields = field_infos
        self._field_metas = field_metas
        self._alias_to_field = alias_to_field
        self._field_to_alias = field_to_alias
        self._has_aliases = bool(alias_to_field)

        mb, mw, fv, ma = _collect_validators(cls, tuple(cdict.keys()))
        self._model_before = tuple(mb)
        self._model_wrap = tuple(mw)
        self._field_validators = fv
        self._model_after = tuple(ma)
        self._has_hooks = bool(mb or mw or fv or ma)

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
                validated[fname] = clone_default(val, BaseModel, materialize=True)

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
        target: Any = None,
        context: Any = None,
    ) -> T:
        inst = self._assign_target_data(validated, target)
        if self._extra_mode == 'allow' and not self._is_slotted:
            get_or_init_extra_dict(inst, extras)
        record_fields_set(inst, raw_keys)
        if self._model_after:
            info = ValidationInfo(context=context)
            for ma_fn, needs_info in self._model_after:
                res = ma_fn(inst, info) if needs_info else ma_fn(inst)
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

    def _eval_single_field_pipeline(
        self,
        fname: str,
        spec: Dict[str, Any],
        raw_val: Any,
        info: ValidationInfo,
        strict_override: Optional[bool],
        from_json: bool,
    ) -> Any:
        cls = self.cls
        hooks = self._field_validators.get(fname, ())
        before_h = [(fn, fi) for m, fn, fi in hooks if m == 'before']
        plain_h = [(fn, fi) for m, fn, fi in hooks if m == 'plain']
        after_h = [(fn, fi) for m, fn, fi in hooks if m == 'after']
        wrap_h = [(fn, fi) for m, fn, fi in hooks if m == 'wrap']
        runner: Callable[[Any], Any] = lambda v: _run_core_field_step(
            cls, spec, v, info, strict_override, from_json, before_h, plain_h, after_h,
        )
        for w_fn, w_info in reversed(wrap_h):
            runner = _wrap_field_step(cls, fname, info, w_fn, w_info, runner)
        return runner(raw_val)

    def _validate_fields_with_hooks(
        self,
        raw_cur: Dict[str, Any],
        mapped: Dict[str, Any],
        prefix: Tuple[Union[str, int], ...],
        strict_override: Optional[bool],
        from_json: bool,
        context: Any,
    ) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
        validated: Dict[str, Any] = {}
        errors: List[Dict[str, Any]] = []
        for fname, spec in self._counter_dict.items():
            loc = (*prefix, self._loc_key(fname, raw_cur))
            if fname not in mapped:
                if 'default' in spec:
                    validated[fname] = clone_default(spec['default'], BaseModel, materialize=True)
                elif not spec.get('optional'):
                    errors.append({'type': 'missing', 'loc': loc, 'msg': 'Field required', 'input': raw_cur})
                continue
            info = ValidationInfo(field_name=fname, context=context, data=dict(validated))
            try:
                validated[fname] = self._eval_single_field_pipeline(fname, spec, mapped[fname], info, strict_override, from_json)
            except (_PydFieldError, _PydMultiError) as exc:
                errors.extend(_err_to_list(exc, loc))
        if self._extra_mode == 'forbid':
            for k in self._find_forbidden_extra_keys(raw_cur):
                errors.append({'type': 'extra_forbidden', 'loc': (*prefix, k), 'msg': 'Extra inputs are not permitted', 'input': raw_cur[k]})
        return validated, errors

    def _not_a_model_dict_error(
        self,
        cur: Any,
        prefix: Tuple[Union[str, int], ...],
        from_attributes: Optional[bool],
    ) -> List[Dict[str, Any]]:
        use_attrs = self._from_attributes if from_attributes is None else bool(from_attributes)
        if use_attrs:
            return [{'type': 'model_attributes_type', 'loc': prefix, 'msg': 'Input should be a valid dictionary or object to extract fields from', 'input': cur}]
        return [{'type': 'model_type', 'loc': prefix, 'msg': f'Input should be a valid dictionary or instance of {self.cls.__name__}', 'input': cur}]

    def _collect_errors(
        self,
        cur: Dict[str, Any],
        prefix: Tuple[Union[str, int], ...],
        strict_override: Optional[bool] = None,
        from_json: bool = False,
        context: Any = None,
    ) -> List[Dict[str, Any]]:
        mapped, _, _ = self._remap_input_dict(cur)
        _, errors = self._validate_fields_with_hooks(cur, mapped, prefix, strict_override, from_json, context)
        return errors

    def _unwrap_instance(self, obj: Any) -> Dict[str, Any]:
        d = _instance_to_shallow_dict(obj)
        extra_live = lookup_extra_live(obj)
        if extra_live:
            d.update(extra_live)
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

    def _validate_raw_for_container(
        self,
        data: Any,
        strict: Optional[bool] = None,
        from_json: bool = False,
        from_attributes: Optional[bool] = None,
        context: Any = None,
    ) -> T:
        try:
            return self._run_validation_into(
                data, target=None, strict=strict, from_attributes=from_attributes,
                from_json=from_json, context=context,
            )
        except ValidationError as exc:
            raise _PydMultiError(exc.errors()) from exc

    def _apply_model_before_only(self, data: Any, cls_name: str, context: Any) -> Any:
        cls = self.cls
        cur = data
        info = ValidationInfo(context=context)
        for mv_fn, needs_info in self._model_before:
            try:
                cur = mv_fn(cls, cur, info) if needs_info else mv_fn(cls, cur)
            except ValidationError:
                raise
            except (ValueError, AssertionError) as exc:
                errs = _format_hook_exc_errors(exc, (), data)
                raise ValidationError(_format_validation_message(cls_name, errs), errors=errs, title=cls_name) from exc
        return cur

    def _prepare_input_dict(
        self,
        data: Any,
        cls_name: str,
        from_attributes: Optional[bool],
        context: Any,
    ) -> Tuple[Dict[str, Any], Optional[frozenset]]:
        pre_data = self._apply_model_before_only(data, cls_name, context) if self._model_before else data
        if type(pre_data) is dict:
            return pre_data, None
        if isinstance(pre_data, dict):
            return dict(pre_data), None
        extracted = self._try_extract_object_dict(pre_data, from_attributes)
        if extracted is not None:
            preset = lookup_fields_set(pre_data) if isinstance(pre_data, self.cls) else None
            return extracted, preset
        errs = self._not_a_model_dict_error(pre_data, (), from_attributes)
        raise ValidationError(_format_validation_message(cls_name, errs), errors=errs, title=cls_name)

    def _get_active_cdict(self, strict: Optional[bool], from_json: bool) -> Dict[str, Dict[str, Any]]:
        if strict is None and not from_json:
            return self._counter_dict
        key = (strict, from_json)
        cached = self._variant_cdicts.get(key)
        if cached is None:
            cached = _clone_cdict_variant(self._counter_dict, strict, from_json)
            self._variant_cdicts[key] = cached
        return cached

    def _preserve_subclass_instances(self, mapped: Dict[str, Any]) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
        preserved: Optional[Dict[str, Any]] = None
        for fname, sub_pa in self._sub_models.items():
            sv = mapped.get(fname)
            if sv is not None and isinstance(sv, sub_pa.cls) and type(sv) is not sub_pa.cls:
                if preserved is None:
                    preserved = {}
                preserved[fname] = sv
        return mapped, preserved

    def _run_validation_core(
        self,
        data: Any,
        target: Any,
        strict: Optional[bool],
        from_attributes: Optional[bool],
        from_json: bool,
        context: Any,
    ) -> T:
        cls_name = self.cls.__name__
        raw_dict: Dict[str, Any] = {}
        try:
            raw_dict, preset_keys = self._prepare_input_dict(data, cls_name, from_attributes, context)
            mapped, extras, set_names = self._remap_input_dict(raw_dict)
            preserved: Optional[Dict[str, Any]] = None
            if self._sub_models:
                mapped, preserved = self._preserve_subclass_instances(mapped)
            if self._field_validators or context is not None:
                validated, errs = self._validate_fields_with_hooks(raw_dict, mapped, (), strict, from_json, context)
                if errs:
                    raise ValidationError(_format_validation_message(cls_name, errs), errors=errs, title=cls_name)
            else:
                validated = self._runner(mapped, self._get_active_cdict(strict, from_json))
                if self._has_mutable_defaults:
                    self._detach_defaults(validated)
            if preserved:
                validated.update(preserved)
            extra_keys = () if self._is_slotted else tuple(extras.keys())
            fset = preset_keys if preset_keys is not None else frozenset((*set_names, *extra_keys))
            return self._hydrate_dict(validated, fset, extras, target=target, context=context)
        except ValidationError:
            raise
        except Invalid:
            errs = self._collect_errors(raw_dict, (), strict_override=strict, from_json=from_json, context=context)
            raise ValidationError(_format_validation_message(cls_name, errs), errors=errs, title=cls_name) from None
        except (ValueError, AssertionError) as exc:
            errs = _format_hook_exc_errors(exc, (), data)
            raise ValidationError(_format_validation_message(cls_name, errs), errors=errs, title=cls_name) from exc

    def _run_validation_into(
        self,
        data: Any,
        target: Any = None,
        strict: Optional[bool] = None,
        from_attributes: Optional[bool] = None,
        from_json: bool = False,
        context: Any = None,
    ) -> T:
        if not self._model_wrap:
            return self._run_validation_core(data, target, strict, from_attributes, from_json, context)
        cls = self.cls
        info = ValidationInfo(context=context)
        runner: Callable[[Any], T] = lambda d: self._run_validation_core(d, target, strict, from_attributes, from_json, context)
        for mw_fn, needs_info in reversed(self._model_wrap):
            prev = runner

            def _make_mw(wf: Any, wi: bool, inner: Callable[[Any], T]) -> Callable[[Any], T]:
                def _run(d: Any) -> T:
                    try:
                        return wf(cls, d, inner, info) if wi else wf(cls, d, inner)
                    except ValidationError:
                        raise
                    except (ValueError, AssertionError) as exc:
                        errs = _format_hook_exc_errors(exc, (), d)
                        raise ValidationError(_format_validation_message(cls.__name__, errs), errors=errs, title=cls.__name__) from exc

                return _run

            runner = _make_mw(mw_fn, needs_info, prev)
        return runner(data)

    def _apply_field_assignment(self, inst: Any, fname: str, value: Any) -> None:
        cls_name = self.cls.__name__
        cur_data = dict(_instance_to_shallow_dict(inst))
        info = ValidationInfo(field_name=fname, data=cur_data)
        try:
            coerced = self._eval_single_field_pipeline(fname, self._counter_dict[fname], value, info, None, False)
        except (_PydFieldError, _PydMultiError) as exc:
            errs = _err_to_list(exc, (fname,))
            raise ValidationError(_format_validation_message(cls_name, errs), errors=errs, title=cls_name) from exc
        had_prev = hasattr(inst, fname)
        prev_val = getattr(inst, fname, None)
        object.__setattr__(inst, fname, coerced)
        if self._model_after:
            ma_info = ValidationInfo()
            try:
                for ma_fn, needs_info in self._model_after:
                    ma_fn(inst, ma_info) if needs_info else ma_fn(inst)
            except (ValueError, AssertionError) as exc:
                if had_prev:
                    object.__setattr__(inst, fname, prev_val)
                errs = _format_hook_exc_errors(exc, (), inst)
                raise ValidationError(_format_validation_message(cls_name, errs), errors=errs, title=cls_name) from exc

    def validate_python(
        self,
        data: Any,
        *,
        strict: Optional[bool] = None,
        from_attributes: Optional[bool] = None,
        context: Any = None,
        _from_json: bool = False,
    ) -> T:
        if self._standalone is not None:
            return self._standalone.validate_python(data, strict=strict, from_json=_from_json, context=context)
        return self._run_validation_into(
            data, target=None, strict=strict, from_attributes=from_attributes,
            from_json=_from_json, context=context,
        )

    def validate_json(
        self,
        data: Union[str, bytes, bytearray],
        *,
        strict: Optional[bool] = None,
        context: Any = None,
    ) -> T:
        title = self._standalone._title if self._standalone is not None else self.cls.__name__
        if not isinstance(data, (str, bytes, bytearray)):
            errs = [{'type': 'json_type', 'loc': (), 'msg': 'JSON input should be str, bytes or bytearray', 'input': data}]
            raise ValidationError(_format_validation_message(title, errs), errors=errs, title=title)
        try:
            parsed = json.loads(data)
        except (ValueError, RecursionError) as exc:
            errs = [{'type': 'json_invalid', 'loc': (), 'msg': f'Invalid JSON: {exc}', 'input': data, 'ctx': {'error': str(exc)}}]
            raise ValidationError(_format_validation_message(title, errs), errors=errs, title=title) from exc
        return self.validate_python(parsed, strict=strict, context=context, _from_json=True)

    def validate_strings(
        self,
        data: Any,
        *,
        strict: Optional[bool] = None,
        context: Any = None,
    ) -> T:
        if self._standalone is not None:
            return self._standalone.validate_python(data, strict=strict, context=context)
        cls_name = self.cls.__name__
        if not isinstance(data, dict):
            errs = [{'type': 'model_type', 'loc': (), 'msg': 'Input should be a valid dictionary', 'input': data}]
            raise ValidationError(_format_validation_message(cls_name, errs), errors=errs, title=cls_name)
        return self.validate_python(data, strict=strict, context=context)

    def _should_skip_dump_field(
        self,
        fname: str,
        spec: Dict[str, Any],
        val: Any,
        fset: Optional[frozenset],
        exclude_none: bool,
        exclude_unset: bool,
        exclude_defaults: bool,
    ) -> bool:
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
        include: Any,
        exclude: Any,
        exclude_none: bool,
        exclude_unset: bool,
        exclude_defaults: bool,
    ) -> Dict[str, Any]:
        raw = _instance_to_shallow_dict(instance) if _is_plain_instance(instance) else dict(instance)
        fset = lookup_fields_set(instance) if exclude_unset else None
        out: Dict[str, Any] = {}
        for fname, spec in self._counter_dict.items():
            if fname not in raw:
                continue
            val = raw[fname]
            skip_ie, sub_inc, sub_exc = should_skip_by_inc_exc(fname, include, exclude)
            if skip_ie or self._should_skip_dump_field(fname, spec, val, fset, exclude_none, exclude_unset, exclude_defaults):
                continue
            out_key = self._field_to_alias.get(fname, fname) if by_alias else fname
            if fname in self._sub_models and val is not None and type(val) is not self._sub_models[fname].cls and isinstance(val, self._sub_models[fname].cls):
                out[out_key] = self._sub_models[fname]._dump_model_dict(
                    val, mode=mode, by_alias=by_alias, include=sub_inc, exclude=sub_exc,
                    exclude_none=exclude_none, exclude_unset=exclude_unset, exclude_defaults=exclude_defaults,
                )
            else:
                out[out_key] = dump_any_value(
                    val, mode=mode, by_alias=by_alias, include=sub_inc, exclude=sub_exc,
                    exclude_none=exclude_none, exclude_unset=exclude_unset, exclude_defaults=exclude_defaults,
                    adapter_lookup=_lookup_model_adapter,
                )
        if self._extra_mode == 'allow':
            extra_live = lookup_extra_live(instance) if _is_plain_instance(instance) else None
            extra_src = extra_live if extra_live is not None else {k: v for k, v in raw.items() if k not in self._counter_dict}
            for ek, ev in extra_src.items():
                skip_e, sub_i, sub_x = should_skip_by_inc_exc(ek, include, exclude)
                if not skip_e and not (exclude_none and ev is None) and not (exclude_unset and fset is not None and ek not in fset):
                    out[ek] = dump_any_value(
                        ev, mode=mode, by_alias=by_alias, include=sub_i, exclude=sub_x,
                        exclude_none=exclude_none, exclude_unset=exclude_unset, exclude_defaults=exclude_defaults,
                        adapter_lookup=_lookup_model_adapter,
                    )
        return out

    def dump_python(
        self,
        instance: Any,
        *,
        mode: str = 'python',
        by_alias: bool = False,
        include: Optional[Any] = None,
        exclude: Optional[Any] = None,
        exclude_none: bool = False,
        exclude_unset: bool = False,
        exclude_defaults: bool = False,
    ) -> Any:
        if self._standalone is not None:
            return self._standalone.dump_python(
                instance, mode=mode, by_alias=by_alias, include=include, exclude=exclude,
                exclude_none=exclude_none, exclude_unset=exclude_unset, exclude_defaults=exclude_defaults,
            )
        return self._dump_model_dict(
            instance, mode=mode, by_alias=by_alias, include=include, exclude=exclude,
            exclude_none=exclude_none, exclude_unset=exclude_unset, exclude_defaults=exclude_defaults,
        )

    def dump_json(
        self,
        instance: Any,
        *,
        by_alias: bool = False,
        include: Optional[Any] = None,
        exclude: Optional[Any] = None,
        exclude_none: bool = False,
        exclude_unset: bool = False,
        exclude_defaults: bool = False,
        indent: Optional[int] = None,
    ) -> bytes:
        dumped = self.dump_python(
            instance, mode='json', by_alias=by_alias, include=include, exclude=exclude,
            exclude_none=exclude_none, exclude_unset=exclude_unset, exclude_defaults=exclude_defaults,
        )
        return compact_or_indented_json(dumped, indent).encode('utf-8')

    def _build_object_json_schema(
        self,
        by_alias: bool,
        strict_tool: bool,
        defs: Dict[str, Dict[str, Any]],
        visiting: Set[str],
        norm_def: Callable[[Any], Any],
    ) -> Dict[str, Any]:
        cls = self.cls
        properties: Dict[str, Any] = {}
        required: List[str] = []
        for fname, spec in self._counter_dict.items():
            out_key = self._field_to_alias.get(fname, fname) if by_alias else fname
            properties[out_key] = _spec_to_json_schema(
                spec, self._sub_models.get(fname), self._field_metas.get(fname),
                by_alias, strict_tool, defs, visiting, norm_def, prop_name=out_key,
            )
            if not spec.get('optional') and 'default' not in spec:
                required.append(out_key)
        schema: Dict[str, Any] = {'title': cls.__name__, 'type': 'object', 'properties': properties}
        if strict_tool or self._extra_mode == 'forbid':
            schema['additionalProperties'] = False
        elif self._extra_mode == 'allow':
            schema['additionalProperties'] = True
        doc = inspect.getdoc(cls)
        if doc and cls.__doc__:
            schema['description'] = doc
        if required:
            schema['required'] = required
        return schema

    def json_schema(self, by_alias: bool = True, _strict_tool: bool = False) -> Dict[str, Any]:
        if self._standalone is not None:
            return self._standalone.json_schema(by_alias=by_alias, _strict_tool=_strict_tool)
        defs: Dict[str, Dict[str, Any]] = {}
        visiting: Set[str] = set()
        schema = self._build_object_json_schema(by_alias, _strict_tool, defs, visiting, _json_default_norm)
        if defs:
            schema['$defs'] = defs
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


TypeAdapter = PydanticAdapter


class _ModelFieldsDescriptor:
    def __get__(self, obj: Any, owner: Optional[type] = None) -> Dict[str, FieldInfo]:
        target_cls = owner if owner is not None else type(obj)
        return PydanticAdapter(target_cls).model_fields


def _raise_frozen_err(cls_name: str, err_tp: str, msg: str, name: str, val: Any) -> None:
    errs = [{'type': err_tp, 'loc': (name,), 'msg': msg, 'input': val}]
    raise ValidationError(_format_validation_message(cls_name, errs), errors=errs, title=cls_name)


def _is_cached_prop_on_cls(cls: type, name: str) -> bool:
    return any(isinstance(b.__dict__.get(name), cached_property) for b in cls.__mro__)


def _has_cls_attr(cls: type, name: str) -> bool:
    return any(name in b.__dict__ for b in cls.__mro__ if b not in (object, BaseModel))


def _base_setattr(self: Any, name: str, value: Any) -> None:
    cls = type(self)
    if _is_cached_prop_on_cls(cls, name):
        object.__setattr__(self, name, value)
        return
    pa = PydanticAdapter(cls)
    if pa._frozen:
        _raise_frozen_err(cls.__name__, 'frozen_instance', 'Instance is frozen', name, value)
    if name in pa._frozen_fields:
        _raise_frozen_err(cls.__name__, 'frozen_field', 'Field is frozen', name, value)
    if name in pa._allowed_keys:
        if pa._validate_assignment:
            pa._apply_field_assignment(self, name, value)
        else:
            object.__setattr__(self, name, value)
        add_field_to_set(self, name)
        return
    if name.startswith('_') or _has_cls_attr(cls, name):
        object.__setattr__(self, name, value)
        return
    if pa._extra_mode == 'allow':
        get_or_init_extra_dict(self)[name] = value
        add_field_to_set(self, name)
        return
    raise ValueError(f'"{cls.__name__}" object has no field "{name}"')


def _base_delattr(self: Any, name: str) -> None:
    cls = type(self)
    if _is_cached_prop_on_cls(cls, name):
        object.__delattr__(self, name)
        return
    pa = PydanticAdapter(cls)
    if pa._frozen:
        _raise_frozen_err(cls.__name__, 'frozen_instance', 'Instance is frozen', name, None)
    if name in pa._frozen_fields:
        _raise_frozen_err(cls.__name__, 'frozen_field', 'Field is frozen', name, None)
    object.__delattr__(self, name)


def _base_getattr(self: Any, name: str) -> Any:
    if not (name.startswith('__') and name.endswith('__')):
        pa = PydanticAdapter(type(self))
        if pa._extra_mode == 'allow':
            extra_live = lookup_extra_live(self)
            if extra_live is not None and name in extra_live:
                return extra_live[name]
    raise AttributeError(f'{type(self).__name__!r} object has no attribute {name!r}')


def _iter_model_items(self: Any) -> Iterator[Tuple[str, Any]]:
    pa = PydanticAdapter(type(self))
    raw = self.__dict__ if not pa._is_slotted else _instance_to_shallow_dict(self)
    for fname in pa._counter_dict:
        if fname in raw:
            yield fname, raw[fname]
    if pa._extra_mode == 'allow':
        extra_live = lookup_extra_live(self)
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
    d1 = self.__dict__ if _has_instance_dict(type(self)) else _instance_to_shallow_dict(self)
    d2 = other.__dict__ if _has_instance_dict(type(other)) else _instance_to_shallow_dict(other)
    return bool(d1 == d2 and (lookup_extra_live(self) or None) == (lookup_extra_live(other) or None))


def _frozen_model_hash(self: Any) -> int:
    pa = PydanticAdapter(type(self))
    raw = self.__dict__ if not pa._is_slotted else _instance_to_shallow_dict(self)
    return hash((type(self), *(raw.get(k) for k in pa._counter_dict)))


def _model_construct(cls: Type[T], _fields_set: Optional[Set[str]] = None, **values: Any) -> T:
    pa = PydanticAdapter(cls)
    field_data: Dict[str, Any] = {}
    extras: Dict[str, Any] = {}
    for fname, spec in pa._counter_dict.items():
        if fname in values:
            field_data[fname] = values[fname]
        elif 'default' in spec:
            field_data[fname] = clone_default(spec['default'], BaseModel, materialize=True)
    for k, v in values.items():
        if k not in pa._counter_dict:
            if pa._extra_mode == 'allow' and not pa._is_slotted:
                extras[k] = v
            else:
                field_data[k] = v
    inst = _bind_instance_data(cls, pa._is_slotted, field_data)
    if pa._extra_mode == 'allow' and not pa._is_slotted:
        get_or_init_extra_dict(inst, extras)
    record_fields_set(inst, frozenset(_fields_set if _fields_set is not None else values.keys()))
    return inst


def _get_model_fields_set(self: Any) -> Set[str]:
    fset = lookup_fields_set(self)
    if fset is not None:
        return set(fset)
    return set(PydanticAdapter(type(self)).dump_python(self).keys())


def _get_model_extra(self: Any) -> Optional[Dict[str, Any]]:
    pa = PydanticAdapter(type(self))
    return get_or_init_extra_dict(self) if pa._extra_mode == 'allow' else None


def _model_dump(
    self: Any,
    *,
    mode: str = 'python',
    by_alias: bool = False,
    include: Optional[Any] = None,
    exclude: Optional[Any] = None,
    exclude_none: bool = False,
    exclude_unset: bool = False,
    exclude_defaults: bool = False,
) -> Dict[str, Any]:
    return PydanticAdapter(type(self)).dump_python(
        self, mode=mode, by_alias=by_alias, include=include, exclude=exclude,
        exclude_none=exclude_none, exclude_unset=exclude_unset, exclude_defaults=exclude_defaults,
    )


def _model_dump_json(
    self: Any,
    *,
    by_alias: bool = False,
    include: Optional[Any] = None,
    exclude: Optional[Any] = None,
    exclude_none: bool = False,
    exclude_unset: bool = False,
    exclude_defaults: bool = False,
    indent: Optional[int] = None,
) -> str:
    return PydanticAdapter(type(self)).dump_json(
        self, by_alias=by_alias, include=include, exclude=exclude,
        exclude_none=exclude_none, exclude_unset=exclude_unset, exclude_defaults=exclude_defaults, indent=indent,
    ).decode('utf-8')


def _model_copy(self: Any, *, update: Optional[Dict[str, Any]] = None, deep: bool = False) -> Any:
    cls = type(self)
    raw = _instance_to_shallow_dict(self)
    if deep:
        raw = copy.deepcopy(raw)
    fset = set(_get_model_fields_set(self))
    extra_live = lookup_extra_live(self)
    merged_extra = (copy.deepcopy(extra_live) if deep else dict(extra_live)) if extra_live else {}
    if merged_extra:
        raw.update(merged_extra)
    if update:
        raw.update(update)
        fset.update(update.keys())
    return _model_construct(cls, _fields_set=fset, **raw)


def _model_getstate(self: Any) -> Dict[str, Any]:
    extra_live = lookup_extra_live(self)
    return {
        '__dict__': _instance_to_shallow_dict(self),
        '_fields_set': _get_model_fields_set(self),
        '_extra': dict(extra_live) if extra_live is not None else None,
    }


def _model_setstate(self: Any, state: Dict[str, Any]) -> None:
    bind_state(self, state['__dict__'], frozenset(state['_fields_set']), state['_extra'])


def _model_deepcopy(self: Any, memo: Dict[int, Any]) -> Any:
    cls = type(self)
    inst = object.__new__(cls)
    memo[id(self)] = inst
    raw_cp = copy.deepcopy(_instance_to_shallow_dict(self), memo)
    extra_live = lookup_extra_live(self)
    extra_cp = copy.deepcopy(extra_live, memo) if extra_live is not None else None
    bind_state(inst, raw_cp, frozenset(_get_model_fields_set(self)), extra_cp)
    return inst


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


def _get_pydantic_core_schema(cls: type, _source_type: Any, _handler: Any = None) -> Any:
    pc_mod = sys.modules['pydantic_core']
    cs = pc_mod.core_schema
    pa = PydanticAdapter(cls)
    has_wrap = hasattr(cs, 'with_info_wrap_validator_function')

    def _validate_for_fastapi(val: Any, handler_or_info: Any = None, info: Any = None) -> Any:
        from_attrs: Optional[bool] = None
        eff_info = info if has_wrap else handler_or_info
        if has_wrap and not isinstance(val, (dict, cls)) and not pa._model_before and not pa._model_wrap:
            handler_or_info(val)
            from_attrs = True
        try:
            return pa.validate_python(
                val,
                from_attributes=from_attrs,
                context=getattr(eff_info, 'context', None),
                _from_json=(getattr(eff_info, 'mode', 'python') == 'json'),
            )
        except ValidationError as exc:
            raise _to_pydantic_core_error(pc_mod, cls.__name__, exc.errors()) from exc

    def _serialize_for_fastapi(val: Any, info: Any = None) -> Any:
        return pa.dump_python(
            val,
            mode=getattr(info, 'mode', 'json'),
            by_alias=getattr(info, 'by_alias', True),
            include=getattr(info, 'include', None),
            exclude=getattr(info, 'exclude', None),
            exclude_unset=getattr(info, 'exclude_unset', False),
            exclude_defaults=getattr(info, 'exclude_defaults', False),
            exclude_none=getattr(info, 'exclude_none', False),
        )

    ser = cs.plain_serializer_function_ser_schema(
        _serialize_for_fastapi,
        return_schema=cs.dict_schema(),
        **({'info_arg': True} if has_wrap else {}),
    )
    if has_wrap:
        inner = cs.model_fields_schema({}, model_name=cls.__name__, from_attributes=pa._from_attributes)
        return cs.with_info_wrap_validator_function(
            _validate_for_fastapi,
            inner,
            ref=f'{cls.__module__}.{cls.__qualname__}:{id(cls)}',
            serialization=ser,
        )
    return cs.no_info_plain_validator_function(_validate_for_fastapi, serialization=ser)


def _attach_hash_dunder(cls: type) -> None:
    if '__hash__' in cls.__dict__:
        return
    cfg = _read_model_config(cls)
    if cfg['frozen']:
        cls.__hash__ = _frozen_model_hash  # type: ignore[method-assign]
    elif not any('__hash__' in b.__dict__ and b.__dict__['__hash__'] is not None for b in cls.__mro__[1:] if b not in (object, BaseModel)):
        cls.__hash__ = None  # type: ignore[assignment]


class BaseModel:
    model_config: ClassVar[Dict[str, Any]] = {}
    model_computed_fields: ClassVar[Dict[str, Any]] = {}
    model_fields: ClassVar[Any] = _ModelFieldsDescriptor()

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        _attach_hash_dunder(cls)
        install_pydantic_bridge(BaseModel)

    @classmethod
    def __class_getitem__(cls, params: Any) -> Any:
        return parameterize_generic_model(cls, params)

    def __init__(self, **kwargs: Any) -> None:
        PydanticAdapter(type(self))._run_validation_into(kwargs, target=self)

    __setattr__ = _base_setattr
    __delattr__ = _base_delattr
    __getattr__ = _base_getattr
    __iter__ = _iter_model_items  # type: ignore[assignment]
    __str__ = _model_str
    __repr__ = _model_repr
    __eq__ = _model_eq  # type: ignore[assignment]
    __hash__ = None  # type: ignore[assignment]
    __getstate__ = _model_getstate
    __setstate__ = _model_setstate
    __copy__ = lambda self: _model_copy(self, deep=False)  # noqa: E731
    __deepcopy__ = _model_deepcopy

    @classmethod
    def model_validate(
        cls: Type[T],
        obj: Any,
        *,
        strict: Optional[bool] = None,
        from_attributes: Optional[bool] = None,
        context: Any = None,
    ) -> T:
        return PydanticAdapter(cls).validate_python(obj, strict=strict, from_attributes=from_attributes, context=context)

    @classmethod
    def model_validate_json(
        cls: Type[T],
        json_data: Union[str, bytes, bytearray],
        *,
        strict: Optional[bool] = None,
        context: Any = None,
    ) -> T:
        return PydanticAdapter(cls).validate_json(json_data, strict=strict, context=context)

    @classmethod
    def model_validate_strings(
        cls: Type[T],
        obj: Any,
        *,
        strict: Optional[bool] = None,
        context: Any = None,
    ) -> T:
        return PydanticAdapter(cls).validate_strings(obj, strict=strict, context=context)

    @classmethod
    def model_json_schema(cls, by_alias: bool = True) -> Dict[str, Any]:
        return PydanticAdapter(cls).json_schema(by_alias=by_alias)

    @classmethod
    def model_tool_schema(cls, name: Optional[str] = None, description: Optional[str] = None) -> Dict[str, Any]:
        return PydanticAdapter(cls).tool_schema(name, description)

    model_construct = classmethod(_model_construct)  # type: ignore[assignment]
    parse_obj = model_validate
    parse_raw = model_validate_json
    construct = model_construct
    schema = model_json_schema

    @classmethod
    def schema_json(cls, by_alias: bool = True, indent: Optional[int] = None) -> str:
        return compact_or_indented_json(PydanticAdapter(cls).json_schema(by_alias=by_alias), indent)

    model_fields_set = property(_get_model_fields_set)
    model_extra = property(_get_model_extra)
    __pydantic_extra__ = property(_get_model_extra)

    model_dump = _model_dump
    model_dump_json = _model_dump_json
    model_copy = _model_copy
    dict = _model_dump
    json = _model_dump_json
    copy = _model_copy

    __get_pydantic_core_schema__ = classmethod(_get_pydantic_core_schema)
    __get_pydantic_json_schema__ = classmethod(lambda c, _cs, _h=None: PydanticAdapter(c).json_schema(by_alias=True))


def _set_if_absent(cls: type, name: str, val: Any) -> None:
    if name not in cls.__dict__:
        setattr(cls, name, val)


def _attach_pydantic_methods(cls: Type[T]) -> Type[T]:
    is_dc = _is_real_dataclass(cls)
    cls.__init__ = BaseModel.__init__  # type: ignore[method-assign]
    if not is_dc:
        for dname in ('__setattr__', '__delattr__', '__getattr__', '__iter__', '__str__', '__repr__', '__eq__', '__getstate__', '__setstate__', '__copy__', '__deepcopy__'):
            _set_if_absent(cls, dname, BaseModel.__dict__[dname])
        _attach_hash_dunder(cls)

    for mname in (
        'model_config', 'model_computed_fields', 'model_fields',
        'model_validate', 'model_validate_json', 'model_validate_strings',
        'model_json_schema', 'model_tool_schema', 'model_construct',
        'parse_obj', 'parse_raw', 'construct', 'schema', 'schema_json',
        'model_fields_set', 'model_extra', '__pydantic_extra__',
        'model_dump', 'model_dump_json', 'model_copy', 'dict', 'json', 'copy',
        '__get_pydantic_core_schema__', '__get_pydantic_json_schema__',
    ):
        _set_if_absent(cls, mname, BaseModel.__dict__[mname])
    return cls


def pydantic_model(cls: Type[T]) -> Type[T]:
    return _attach_pydantic_methods(cls)


install_pydantic_bridge(BaseModel)
if not any(isinstance(f, _PydanticImportHook) for f in sys.meta_path):
    sys.meta_path.insert(0, _PydanticImportHook(BaseModel))
