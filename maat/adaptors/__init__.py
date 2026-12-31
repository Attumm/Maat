from ..validations import Email as EmailStr, HttpUrl, Url as AnyUrl

_CLASS_EXPORTS = frozenset({
    'ClassAdapter',
    'ClassAdaptor',
    'compile_class',
    'scale_class',
    'to_dict',
    'to_instance',
    'validate_class',
})

_PYDANTIC_EXPORTS = frozenset({
    'BaseModel',
    'ConfigDict',
    'Field',
    'FieldInfo',
    'PydanticAdapter',
    'TypeAdapter',
    'ValidationError',
    'ValidationInfo',
    'field_validator',
    'install_pydantic_bridge',
    'model_validator',
    'pydantic_model',
})


def __getattr__(name):
    if name in _CLASS_EXPORTS:
        from . import classes as _cls_mod
        val = getattr(_cls_mod, name)
        globals()[name] = val
        return val
    if name in _PYDANTIC_EXPORTS:
        from . import pydantic as _pyd_mod
        val = getattr(_pyd_mod, name)
        globals()[name] = val
        return val
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')


def __dir__():
    return sorted(set(globals()) | set(__all__))


__all__ = [
    'AnyUrl',
    'BaseModel',
    'ClassAdapter',
    'ClassAdaptor',
    'ConfigDict',
    'EmailStr',
    'Field',
    'FieldInfo',
    'HttpUrl',
    'PydanticAdapter',
    'TypeAdapter',
    'ValidationError',
    'ValidationInfo',
    'compile_class',
    'field_validator',
    'install_pydantic_bridge',
    'model_validator',
    'pydantic_model',
    'scale_class',
    'to_dict',
    'to_instance',
    'validate_class',
]
