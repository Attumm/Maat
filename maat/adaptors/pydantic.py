import dataclasses
import inspect
import json
from typing import Any, ClassVar, Dict, Generic, TypeVar

from ..exceptions import Invalid
from ..validations import Email as EmailStr, HttpUrl, Url as AnyUrl
from ._pydantic_bridge import (
    FieldInfo, _instance_to_shallow_dict, _to_pydantic_core_error, accepts_info_arg,
    attach_hash, attach_model_dunders, build_core_schema, build_obj_schema_pa, can_fast_dict,
    compact_or_indented_json, dump_any_value, dump_model_pa, fast_validate_dict, format_validation_message,
    get_or_init_extra_dict, install_pydantic_bridge as _install_bridge_impl, json_norm, json_safe_err_val,
    lookup_fields_set, new_pa_instance, parameterize_generic_model, run_into_pa,
)
from ._pydantic_types import _PydFieldError, _PydMultiError, _err_to_list, _eval_item_spec, _spec_to_json_schema

T = TypeVar('T')


class ValidationInfo:
    __slots__ = ('context', 'data', 'field_name')

    def __init__(self, field_name=None, context=None, data=None):
        self.field_name, self.context, self.data = field_name, context, (data if data is not None else {})


def ConfigDict(**kwargs):  # noqa: N802
    return dict(kwargs)


class ValidationError(Invalid, ValueError):
    def __init__(self, message, errors, title='ValidationError'):
        super().__init__(message or '')
        self.title, self._errors, self._msg = title, errors, message

    def __str__(self):
        if self._msg is None:
            self._msg = format_validation_message(self.title, self._errors)
        return self._msg

    def errors(self, *, include_url=False, include_context=True, include_input=True):
        if include_context and include_input:
            return [dict(e, ctx=dict(e['ctx'])) if 'ctx' in e else dict(e) for e in self._errors]
        return [{k: (dict(v) if k == 'ctx' else v) for k, v in err.items() if (include_context or k != 'ctx') and (include_input or k != 'input')} for err in self._errors]

    def error_count(self):
        return len(self._errors)

    def json(self, *, indent=None, **kw):
        return compact_or_indented_json([{k: (list(v) if k == 'loc' else json_safe_err_val(v)) for k, v in e.items()} for e in self.errors(**kw)], indent)


def Field(default=dataclasses.MISSING, *, default_factory=dataclasses.MISSING, **kw):  # noqa: N802
    default = dataclasses.MISSING if default is Ellipsis else default
    pat, ch = (kw.get('pattern') if kw.get('pattern') is not None else kw.get('regex')), kw.get('choices')
    maat_c = {k: v for k, v in (('min_length', kw.get('min_length')), ('max_length', kw.get('max_length')), ('regex', pat), ('min_amount', kw.get('ge')), ('max_amount', kw.get('le')), ('gt', kw.get('gt')), ('lt', kw.get('lt')), ('max_digits', kw.get('max_digits')), ('decimal_places', kw.get('decimal_places')), ('choices', ch), ('cast', kw.get('cast')), ('optional', kw.get('optional'))) if v is not None}
    pyd_c = {k: v for k, v in (('strict', kw.get('strict')), ('coerce_numbers_to_str', kw.get('coerce_numbers_to_str')), ('min_length', kw.get('min_length')), ('max_length', kw.get('max_length')), ('pattern', pat), ('ge', kw.get('ge')), ('gt', kw.get('gt')), ('le', kw.get('le')), ('lt', kw.get('lt')), ('multiple_of', kw.get('multiple_of')), ('max_digits', kw.get('max_digits')), ('decimal_places', kw.get('decimal_places')), ('allow_inf_nan', kw.get('allow_inf_nan')), ('choices', tuple(ch) if ch is not None else None), ('optional', kw.get('optional'))) if v is not None}
    meta = {'maat': maat_c, 'pyd_constraints': pyd_c, 'pydantic': {k: kw[k] for k in ('alias', 'frozen', 'description', 'title', 'examples') if kw.get(k) is not None}}
    return dataclasses.field(default_factory=default_factory, metadata=meta) if default_factory is not dataclasses.MISSING else (dataclasses.field(default=default, metadata=meta) if default is not dataclasses.MISSING else dataclasses.field(metadata=meta))


def field_validator(*fields, mode='after'):
    def decorator(fn):
        raw = fn.__func__ if isinstance(fn, (classmethod, staticmethod)) else fn
        setattr(raw, '__maat_field_validator__', (tuple(fields), mode, accepts_info_arg(raw, 4 if mode == 'wrap' else 3)))
        return classmethod(raw)
    return decorator


def model_validator(*, mode='after'):
    def decorator(fn):
        is_cm = isinstance(fn, classmethod) or mode in ('before', 'wrap')
        raw = fn.__func__ if isinstance(fn, (classmethod, staticmethod)) else fn
        setattr(raw, '__maat_model_validator__', (mode, accepts_info_arg(raw, 4 if mode == 'wrap' else (3 if mode == 'before' else 2))))
        return classmethod(raw) if is_cm else raw
    return decorator


class PydanticAdapter(Generic[T]):
    _cls_ref: Any
    _cls_name: str
    _extra_mode: str
    _model_fields: Dict[str, Any]
    _standalone: Any

    def __new__(adapter_cls, tp):
        return new_pa_instance(adapter_cls, tp)

    @property
    def cls(self):
        return self._cls_ref()

    @property
    def model_fields(self):
        return dict(self._model_fields)

    def _validate_raw_for_container(self, data, strict=None, from_json=False, from_attributes=None, context=None):
        if strict is None and not from_json and context is None and can_fast_dict(self, data):
            return fast_validate_dict(self, data)
        try:
            return run_into_pa(self, data, strict=strict, from_attributes=from_attributes, from_json=from_json, context=context)
        except ValidationError as exc:
            raise _PydMultiError(exc.errors()) from exc

    def _build_object_json_schema(self, by_alias, strict_tool, defs, visiting, norm_def):
        return build_obj_schema_pa(self, by_alias, strict_tool, defs, visiting, norm_def)

    def validate_python(self, data, *, strict=None, from_attributes=None, context=None, _from_json=False):
        if self._standalone is not None:
            try:
                return _eval_item_spec(data, self._standalone[0], strict_override=strict, from_json=_from_json, context=context)
            except (_PydFieldError, _PydMultiError) as exc:
                errs = _err_to_list(exc, ())
                raise ValidationError(format_validation_message(self._title, errs), errors=errs, title=self._title) from exc
        return run_into_pa(self, data, strict=strict, from_attributes=from_attributes, from_json=_from_json, context=context)

    def validate_json(self, data, *, strict=None, context=None):
        title = self._title if self._standalone is not None else self.cls.__name__
        if not isinstance(data, (str, bytes, bytearray)):
            errs = [{'type': 'json_type', 'loc': (), 'msg': 'JSON input should be str, bytes or bytearray', 'input': data}]
            raise ValidationError(format_validation_message(title, errs), errors=errs, title=title)
        try:
            parsed = json.loads(data)
        except (ValueError, RecursionError) as exc:
            errs = [{'type': 'json_invalid', 'loc': (), 'msg': f'Invalid JSON: {exc}', 'input': data, 'ctx': {'error': str(exc)}}]
            raise ValidationError(format_validation_message(title, errs), errors=errs, title=title) from exc
        return self.validate_python(parsed, strict=strict, context=context, _from_json=True)

    def validate_strings(self, data, *, strict=None, context=None):
        if self._standalone is None and not isinstance(data, dict):
            errs = [{'type': 'model_type', 'loc': (), 'msg': 'Input should be a valid dictionary', 'input': data}]
            raise ValidationError(format_validation_message(self.cls.__name__, errs), errors=errs, title=self.cls.__name__)
        return self.validate_python(data, strict=strict, context=context)

    def dump_python(self, instance, *, mode='python', by_alias=False, include=None, exclude=None, exclude_none=False, exclude_unset=False, exclude_defaults=False):
        fn = dump_any_value if self._standalone is not None else lambda v, **k: dump_model_pa(self, v, **k)
        return fn(instance, mode=mode, by_alias=by_alias, include=include, exclude=exclude, exclude_none=exclude_none, exclude_unset=exclude_unset, exclude_defaults=exclude_defaults)

    def dump_json(self, instance, *, indent=None, **kw):
        return compact_or_indented_json(self.dump_python(instance, mode='json', **kw), indent).encode('utf-8')

    def json_schema(self, by_alias=True, _strict_tool=False):
        if self._standalone is not None:
            return _spec_to_json_schema(self._standalone[0], self._standalone[1], None, by_alias, _strict_tool, norm_def=json_norm)
        defs: Dict[str, Any] = {}
        sch = build_obj_schema_pa(self, by_alias, _strict_tool, defs, set(), json_norm)
        if defs:
            sch['$defs'] = defs
        return sch

    def tool_schema(self, name=None, description=None):
        desc = description if description is not None else ((inspect.getdoc(self.cls) if self.cls.__doc__ else '') or '')
        return {'type': 'function', 'function': {'name': name or self.cls.__name__, 'description': desc, 'parameters': self.json_schema(by_alias=True, _strict_tool=True), 'strict': True}}


TypeAdapter = PydanticAdapter


class _ModelFieldsDesc:
    def __get__(self, obj, owner=None):
        return PydanticAdapter(owner if owner is not None else type(obj)).model_fields


class BaseModel:
    model_config: ClassVar[Dict[str, Any]] = {}
    model_computed_fields: ClassVar[Dict[str, Any]] = {}
    model_fields: ClassVar[Any] = _ModelFieldsDesc()
    __hash__ = None  # type: ignore[assignment]

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        attach_hash(cls, BaseModel, PydanticAdapter)
        install_pydantic_bridge()

    __class_getitem__ = classmethod(parameterize_generic_model)

    def __init__(self, **kwargs):
        run_into_pa(type(self).__dict__.get('__maat_pa__') or PydanticAdapter(type(self)), kwargs, target=self)

    @classmethod
    def model_validate(cls, obj, *, strict=None, from_attributes=None, context=None):
        pa = cls.__dict__.get('__maat_pa__') or PydanticAdapter(cls)
        if strict is None and from_attributes is None and context is None and can_fast_dict(pa, obj):
            try:
                return fast_validate_dict(pa, obj)
            except _PydMultiError as exc:
                raise ValidationError(None, errors=exc.errors, title=pa._cls_name) from None
        return pa.validate_python(obj, strict=strict, from_attributes=from_attributes, context=context)

    parse_obj = model_validate
    model_validate_json = parse_raw = classmethod(lambda cls, data, **kw: (cls.__dict__.get('__maat_pa__') or PydanticAdapter(cls)).validate_json(data, **kw))
    model_validate_strings = classmethod(lambda cls, obj, **kw: (cls.__dict__.get('__maat_pa__') or PydanticAdapter(cls)).validate_strings(obj, **kw))
    model_json_schema = schema = classmethod(lambda cls, by_alias=True: (cls.__dict__.get('__maat_pa__') or PydanticAdapter(cls)).json_schema(by_alias=by_alias))
    model_tool_schema = classmethod(lambda cls, name=None, description=None: (cls.__dict__.get('__maat_pa__') or PydanticAdapter(cls)).tool_schema(name, description))
    schema_json = classmethod(lambda cls, by_alias=True, indent=None: compact_or_indented_json((cls.__dict__.get('__maat_pa__') or PydanticAdapter(cls)).json_schema(by_alias=by_alias), indent))
    model_fields_set = property(lambda s: set(fs) if (fs := lookup_fields_set(s)) is not None else set(_instance_to_shallow_dict(s).keys()))
    model_extra = __pydantic_extra__ = property(lambda s: get_or_init_extra_dict(s) if PydanticAdapter(type(s))._extra_mode == 'allow' else None)
    model_dump = dict = lambda s, **kw: PydanticAdapter(type(s)).dump_python(s, **kw)
    model_dump_json = json = lambda s, **kw: PydanticAdapter(type(s)).dump_json(s, **kw).decode('utf-8')
    __get_pydantic_core_schema__ = classmethod(lambda cls, _st, _h=None: build_core_schema(cls, PydanticAdapter(cls), ValidationError))
    __get_pydantic_json_schema__ = classmethod(lambda cls, _cs, _h=None: PydanticAdapter(cls).json_schema(by_alias=True))


attach_model_dunders(BaseModel, PydanticAdapter, ValidationError, ValidationInfo)


def pydantic_model(cls):
    cls.__init__ = BaseModel.__init__
    if not any('__dataclass_params__' in b.__dict__ for b in cls.__mro__):
        for dn in ('__setattr__', '__delattr__', '__getattr__', '__iter__', '__str__', '__repr__', '__eq__', '__getstate__', '__setstate__', '__copy__', '__deepcopy__'):
            setattr(cls, dn, BaseModel.__dict__[dn]) if dn not in cls.__dict__ else None
        attach_hash(cls, BaseModel, PydanticAdapter)
    for mn in ('model_config', 'model_computed_fields', 'model_fields', 'model_validate', 'model_validate_json', 'model_validate_strings', 'model_json_schema', 'model_tool_schema', 'model_construct', 'parse_obj', 'parse_raw', 'construct', 'schema', 'schema_json', 'model_fields_set', 'model_extra', '__pydantic_extra__', 'model_dump', 'model_dump_json', 'model_copy', 'dict', 'json', 'copy', '__get_pydantic_core_schema__', '__get_pydantic_json_schema__'):
        setattr(cls, mn, BaseModel.__dict__[mn]) if mn not in cls.__dict__ else None
    return cls


def install_pydantic_bridge(pyd_mod=None):
    _install_bridge_impl(BaseModel, pyd_mod)


install_pydantic_bridge()

__all__ = ['AnyUrl', 'BaseModel', 'ConfigDict', 'EmailStr', 'Field', 'FieldInfo', 'HttpUrl', 'PydanticAdapter', 'TypeAdapter', 'ValidationError', 'ValidationInfo', '_to_pydantic_core_error', 'field_validator', 'install_pydantic_bridge', 'model_validator', 'pydantic_model']
