from .maat import scale, validate  # noqa
from .exceptions import Invalid

from .validations import (
    Email,
    HttpUrl,
    Url,
    bool_validation,
    bytes_validation,
    date_validation,
    datetime_validation,
    decimal_validation,
    dict_validation,
    email_validation,
    enum_validation,
    float_validation,
    frozenset_validation,
    int_validation,
    ip_validation,
    ipv4_validation,
    ipv6_validation,
    list_validation,
    path_validation,
    set_validation,
    str_validation,
    time_validation,
    timedelta_validation,
    tuple_validation,
    types,
    union_validation,
    url_validation,
    uuid_validation,
)

from .transformations import registered_transformation
from .version import VERSION as version

EmailStr = Email
AnyUrl = Url

_ERROR_COLLECTION_EXPORTS = frozenset({'collect_all_errors'})

_EXTRA_EXPORTS = frozenset({'protected'})

_CLASS_ADAPTOR_EXPORTS = frozenset({
    'ClassAdapter',
    'ClassAdaptor',
    'compile_class',
    'scale_class',
    'to_dict',
    'to_instance',
    'validate_class',
})

_PYDANTIC_ADAPTOR_EXPORTS = frozenset({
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
    if name in _ERROR_COLLECTION_EXPORTS:
        from . import error_collection as _ec_mod
        val = getattr(_ec_mod, name)
        globals()[name] = val
        return val
    if name in _EXTRA_EXPORTS:
        from . import extras as _ext_mod
        val = getattr(_ext_mod, name)
        globals()[name] = val
        return val
    if name in _CLASS_ADAPTOR_EXPORTS:
        from .adaptors import classes as _cls_mod
        val = getattr(_cls_mod, name)
        globals()[name] = val
        return val
    if name in _PYDANTIC_ADAPTOR_EXPORTS:
        from .adaptors import pydantic as _pyd_mod
        val = getattr(_pyd_mod, name)
        globals()[name] = val
        return val
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')


def __dir__():
    return sorted(set(globals()) | set(__all__))


__all__ = [
    'scale', 'protected', 'Invalid', 'types', 'registered_transformation',
    'int_validation', 'str_validation', 'float_validation', 'list_validation', 'dict_validation', 'uuid_validation',
    'bool_validation', 'bytes_validation', 'decimal_validation', 'datetime_validation', 'date_validation',
    'time_validation', 'timedelta_validation', 'enum_validation', 'set_validation', 'frozenset_validation',
    'tuple_validation', 'union_validation', 'email_validation', 'url_validation', 'ip_validation', 'ipv4_validation', 'ipv6_validation',
    'path_validation', 'Email', 'EmailStr', 'Url', 'AnyUrl', 'HttpUrl',
    'validate', 'collect_all_errors', 'ClassAdapter', 'ClassAdaptor', 'compile_class',
    'validate_class', 'scale_class', 'to_instance', 'to_dict',
    'BaseModel', 'ConfigDict', 'Field', 'FieldInfo', 'PydanticAdapter', 'TypeAdapter',
    'ValidationError', 'ValidationInfo', 'field_validator', 'install_pydantic_bridge',
    'model_validator', 'pydantic_model',
    'version',
]
