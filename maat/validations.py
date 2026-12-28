import re
import math

from uuid import UUID

from .exceptions import Invalid


def str_item_validation(val, key, item):
    if type(val) is str and len(item) == 1:
        return val
    if item.get('cast'):
        try:
            val = str(val)
        except (ValueError, TypeError):
            raise Invalid(f'key: "{key}" contains invalid item "{type(val).__name__}": unable to convert from type  to str')
    if not isinstance(val, str):
        raise Invalid(f'key: "{key}" contains invalid item "{val}" with type "{type(val).__name__}": not of type string')
    min_length = item.get('min_length')
    if min_length is not None and len(val) < min_length:
        raise Invalid(f'key: "{key}" contains invalid item "{val}": less then minimal length of {min_length}')
    max_length = item.get('max_length')
    if max_length is not None and len(val) > max_length:
        raise Invalid(f'key: "{key}" contains invalid item "{val}": more then maximal length of {max_length}')
    regex = item.get('regex')
    if regex is not None and not bool(re.match(regex, val)):
        raise Invalid(f'key: "{key}" contains invalid item "{val}": does not adhere to regex rules {regex}')
    choices = item.get('choices')
    if choices is not None and val not in choices:
        raise Invalid(f'key: "{key}" contains invalid item "{val}": not in valid choices {choices}')
    return val


def str_validation(val, key=None, min_length=None, max_length=None, regex=None, choices=None, cast=None, *args, **kwargs):
    return str_item_validation(val, key, {'min_length': min_length, 'max_length': max_length, 'regex': regex, 'choices': choices, 'cast': cast})


def _check_exclusive_bounds(val, key, gt, lt):
    if gt is not None and val <= gt:
        raise Invalid(f'key: "{key}" contains invalid item "{val}": not greater than {gt}')
    if lt is not None and val >= lt:
        raise Invalid(f'key: "{key}" contains invalid item "{val}": not less than {lt}')


def int_item_validation(val, key, item):
    if type(val) is int and len(item) == 1:
        return val
    if item.get('cast'):
        try:
            val = int(val)
        except (ValueError, TypeError, OverflowError):
            raise Invalid(f'key: "{key}" contains invalid item "{type(val).__name__}": unable to convert from type "{val}" to integer')
    if not isinstance(val, int):
        raise Invalid(f'key: "{key}" contains invalid item "{val}" with type "{type(val).__name__}": not of type int')
    min_amount = item.get('min_amount')
    if min_amount is not None and val < min_amount:
        raise Invalid(f'key: "{key}" contains invalid item "{val}": integer is less then {min_amount}')
    max_amount = item.get('max_amount')
    if max_amount is not None and val > max_amount:
        raise Invalid(f'key: "{key}" contains invalid item "{val}": integer is less then {max_amount}')
    gt, lt = item.get('gt'), item.get('lt')
    if gt is not None or lt is not None:
        _check_exclusive_bounds(val, key, gt, lt)
    return val


def int_validation(val, key=None, min_amount=None, max_amount=None, cast=None, gt=None, lt=None, *args, **kwargs):
    return int_item_validation(val, key, {'min_amount': min_amount, 'max_amount': max_amount, 'cast': cast, 'gt': gt, 'lt': lt})


def float_item_validation(val, key, item):
    if type(val) is float and not math.isnan(val) and len(item) == 1:
        return val
    if item.get('cast'):
        try:
            val = float(val)
        except (ValueError, TypeError):
            raise Invalid(f'key: "{key}" contains invalid item "{type(val).__name__}": unable to convert from type "{val}" to float')
    if not isinstance(val, float) or math.isnan(val):
        raise Invalid(f'key: "{key}" contains invalid item "{val}" with type "{type(val).__name__}": not of type float')
    min_amount = item.get('min_amount')
    if min_amount is not None and val < min_amount:
        raise Invalid(f'key: "{key}" contains invalid item "{val}": float is less then {min_amount}')
    max_amount = item.get('max_amount')
    if max_amount is not None and val > max_amount:
        raise Invalid(f'key: "{key}" contains invalid item "{val}": float is less then {max_amount}')
    gt, lt = item.get('gt'), item.get('lt')
    if gt is not None or lt is not None:
        _check_exclusive_bounds(val, key, gt, lt)
    return val


def float_validation(val, key=None, min_amount=None, max_amount=None, cast=None, gt=None, lt=None, *args, **kwargs):
    return float_item_validation(val, key, {'min_amount': min_amount, 'max_amount': max_amount, 'cast': cast, 'gt': gt, 'lt': lt})


def list_item_validation(val, key, item):
    if not isinstance(val, list):
        raise Invalid(f'key: "{key}" contains invalid item "{val}" with type "{type(val).__name__}": not of type list')
    if len(item) > 1:
        min_amount = item.get('min_amount')
        if min_amount is not None and len(val) < min_amount:
            raise Invalid(f'key: "{key}" contains invalid item "{val}": contains less then minimal amount of {min_amount}')
        max_amount = item.get('max_amount')
        if max_amount is not None and len(val) > max_amount:
            raise Invalid(f'{key} contains invalid item {val}: contains more then maximum amount of {max_amount}')
    return val


def list_validation(val, key=None, min_amount=None, max_amount=None, *args, **kwargs):
    return list_item_validation(val, key, {'min_amount': min_amount, 'max_amount': max_amount})


def dict_item_validation(val, key, item):
    if not isinstance(val, dict):
        raise Invalid(f'"{key}": is not a dictionary')
    if len(item) > 1:
        min_amount = item.get('min_amount')
        if min_amount is not None and len(val) < min_amount:
            raise Invalid(f'key: "{key}" contains invalid item "{val}": {len(val)} contains less then minimal amount of {min_amount}')
        max_amount = item.get('max_amount')
        if max_amount is not None and len(val) > max_amount:
            raise Invalid(f'key: "{key}" contains invalid item "{val}": {len(val)} contains more then maximum amount of {max_amount}')
        key_regex = item.get('key_regex')
        if key_regex is not None and not all(bool(re.match(key_regex, str(i))) for i in val.keys()):
            failed = next(str(i) for i in val.keys() if not re.match(key_regex, str(i)))
            raise Invalid(f'{key}: has dictionary key "{failed}" that does not adhere to regex {key_regex}')
    return val


def dict_validation(val, key=None, min_amount=None, max_amount=None, key_regex=None, *args, **kwargs):
    return dict_item_validation(val, key, {'min_amount': min_amount, 'max_amount': max_amount, 'key_regex': key_regex})


def uuid_item_validation(val, key, item):
    try:
        _ = UUID(val, version=4)
    except (ValueError, AttributeError, TypeError):
        raise Invalid(f'key: "{key}" contains invalid item "{val}": invalid UUID4')
    return val


def uuid_validation(val, key=None, *args, **kwargs):
    return uuid_item_validation(val, key, None)


item_validations = {
    int_validation: int_item_validation,
    str_validation: str_item_validation,
    float_validation: float_item_validation,
    uuid_validation: uuid_item_validation,
    list_validation: list_item_validation,
    dict_validation: dict_item_validation,
}
for _orig, _fn in item_validations.items():
    _fn.takes_item = True
    _fn.__wrapped__ = _orig


class ValidatorDict(dict):
    def __setitem__(self, key, validation_func):
        if validation_func in item_validations:
            fn = item_validations[validation_func]
        elif getattr(validation_func, 'takes_item', False):
            fn = validation_func
        else:
            fn = lambda val, k, item, f=validation_func: f(key=k, val=val, **item)  # noqa: E731
            fn.takes_item = True
            fn.__wrapped__ = validation_func
        super().__setitem__(key, fn)

    def update(self, *args, **kwargs):
        for key, validation_func in dict(*args, **kwargs).items():
            self[key] = validation_func


types = ValidatorDict()
types.update({
    'int': int_validation,
    'str': str_validation,
    'float': float_validation,
    'uuid': uuid_validation,
    'list': list_validation,
    'list_dicts': list_validation,
    'dict': dict_validation,
    'aso_array': dict_validation,
})
