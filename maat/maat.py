from .validations import types
from .transformations import registered_transformation
from .exceptions import Invalid

NESTED = "nested"
OPTIONAL = "optional"
NULLABLE = "nullable"
DEFAULT = "default"
EMPTYLIST = "empty_list"
TRANSFORM = "transform"
PRETRANSFORM = "pre_transform"
SKIPFAILED = "skip_failed"

TYPE = "type"
TYPELIST = "list"
TYPEDICT = "dict"
TYPEASOARR = "aso_array"
TYPELISTDICTS = "list_dicts"

special_arguments = {NESTED, TYPELIST, TYPEASOARR, SKIPFAILED, NULLABLE, OPTIONAL, DEFAULT, PRETRANSFORM,
                     TRANSFORM, TYPELISTDICTS, EMPTYLIST, TYPEDICT, TYPE}


def get_transformation_func(item, type_transformation):
    """Check if transformation is set. If set try to find it in registerd transformation.
    If transformation is misspelled or sit or throw an exception"""
    transformation = item.get(type_transformation)
    if transformation is None:
        return lambda x: x
    try:
        return registered_transformation[transformation]
    except KeyError:
        raise Invalid(f"{transformation} is not registered as transformation")


def keys_equality(input_dict, counter_dict):
    try:
        return set(input_dict) <= set(counter_dict)
    except (TypeError, AttributeError):
        return False


def find_missing_keys(input_dict, counter_dict):
    try:
        found_keys = ", ".join(set(input_dict) - set(counter_dict))
        return f"{found_keys} :expected keys: {', '.join(counter_dict.keys())}"
    except (TypeError, AttributeError):
        raise Invalid(f"{input_dict} not a dictionary but is of type {type(input_dict).__name__}")


def _scale(input_dict, counter_dict):  # noqa:C901

    if not keys_equality(input_dict, counter_dict):
        raise Invalid(f"invalid keys: {find_missing_keys(input_dict, counter_dict)}")

    validated_items = {}
    for key, item in counter_dict.items():
        try:
            val = input_dict[key]
        except KeyError:
            if DEFAULT in item:
                validated_items[key] = item[DEFAULT]
                continue
            elif item.get(OPTIONAL):
                continue
            else:
                raise Invalid(f'key:"{key}" is not set')

        # if the value is None check if value is allowed to be None
        if val is None and item.get(NULLABLE):
            validated_items[key] = None
            continue

        try:
            validation_func = types[item[TYPE]]
        except KeyError:
            raise Invalid(f"{item.get(TYPE)} is not registered as type")

        pre_transformation = get_transformation_func(item, PRETRANSFORM)
        post_transformation = get_transformation_func(item, TRANSFORM)

        # the validation can be done on top level, life is good
        if NESTED not in item:
            validated_items[key] = post_transformation(validation_func(key=key, val=pre_transformation(val), **item))
            continue

        type_ = item["type"]
        if type_ == TYPEDICT:
            validation_func(key=key, val=val, **item)
            validated_items[key] = post_transformation(_scale(pre_transformation(input_dict[key]), counter_dict[key][NESTED]))

        elif type_ == TYPELIST:
            validation_func(key=key, val=val, **item)
            validated_items[key] = item.get(EMPTYLIST, []) if len(val) == 0 else []

            try:
                validation_func = types[item[NESTED][TYPE]]
            except KeyError:
                raise Invalid(f"{item[NESTED].get(TYPE)} is not registered as type")

            for nested_item in val:
                try:
                    validated_items[key].append(post_transformation(validation_func(key=key, val=pre_transformation(nested_item), **item[NESTED])))
                except Invalid:
                    if not item.get(SKIPFAILED):
                        raise

        elif type_ == TYPELISTDICTS:
            validation_func(key=key, val=val, **item)
            validated_items[key] = []
            for nested_item in val:
                try:
                    validated_items[key].append(post_transformation(_scale(pre_transformation(nested_item), counter_dict[key][NESTED])))
                except Invalid:
                    if not item.get(SKIPFAILED):
                        raise

        elif type_ == TYPEASOARR:
            validation_func(key=key, val=val, **item)

            for nested_key, nested_val in val.items():
                # TODO this could be nicer
                if key not in validated_items:
                    validated_items[key] = {}
                if nested_key not in validated_items[key]:
                    validated_items[key][nested_key] = {}

                validated_items[key][nested_key] = _validate(nested_val, counter_dict[key][NESTED])

        else:
            raise Invalid(f"type {type_} can't handle nested structures, use {TYPEASOARR}, {TYPELISTDICTS}, {TYPEDICT} instead")

    return validated_items


def _validate(input_dict, counter_dict):  # noqa:C901

    if not keys_equality(input_dict, counter_dict):
        raise Invalid(f"invalid keys: {find_missing_keys(input_dict, counter_dict)}")

    validated_items = {}
    for key, item in counter_dict.items():
        try:
            val = input_dict[key]
        except KeyError:
            if DEFAULT in item:
                validated_items[key] = item[DEFAULT]
                continue
            elif item.get(OPTIONAL):
                continue
            else:
                raise Invalid(f'key:"{key}" is not set')

        # if the value is None check if value is allowed to be None
        if val is None and item.get(NULLABLE):
            validated_items[key] = None
            continue

        try:
            validation_func = types[item[TYPE]]
        except KeyError:
            raise Invalid(f"{item.get(TYPE)} is not registered as type")

        # the validation can be done on top level, life is good
        if NESTED not in item:
            validated_items[key] = validation_func(key=key, val=val, **item)
            continue

        type_ = item["type"]
        if type_ == TYPEDICT:
            validation_func(key=key, val=val, **item)
            validated_items[key] = _validate(input_dict[key], counter_dict[key][NESTED])

        elif type_ == TYPELIST:
            validation_func(key=key, val=val, **item)
            validated_items[key] = item.get(EMPTYLIST, []) if len(val) == 0 else []

            try:
                validation_func = types[item[NESTED][TYPE]]
            except KeyError:
                raise Invalid(f"{item[NESTED].get(TYPE)} is not registered as type")

            for nested_item in val:
                try:
                    validated_items[key].append(validation_func(key=key, val=nested_item, **item[NESTED]))  # ADD test item nested
                except Invalid:
                    if not item.get(SKIPFAILED):
                        raise

        elif type_ == TYPELISTDICTS:
            validation_func(key=key, val=val, **item)
            validated_items[key] = []
            for nested_item in val:
                try:
                    validated_items[key].append(_validate(nested_item, counter_dict[key][NESTED]))
                except Invalid:
                    if not item.get(SKIPFAILED):
                        raise

        elif type_ == TYPEASOARR:
            validation_func(key=key, val=val, **item)

            for nested_key, nested_val in val.items():
                # TODO this could be nicer
                if key not in validated_items:
                    validated_items[key] = {}
                if nested_key not in validated_items[key]:
                    validated_items[key][nested_key] = {}

                validated_items[key][nested_key] = _validate(nested_val, counter_dict[key][NESTED])

        else:
            raise Invalid(f"type {type_} can't handle nested structures, use {TYPEASOARR}, {TYPELISTDICTS}, {TYPEDICT} instead")

    return validated_items


def _run_scalar_check(validation_func, key, val, item, pre_fn, post_fn, loc, errors):
    try:
        res = validation_func(key=key, val=pre_fn(val), **item)
        post_fn(res)
    except Invalid as exc:
        errors.append({"loc": loc, "msg": str(exc)})


def _collect_list_errors(key, val, item, pre_fn, post_fn, loc, errors):
    try:
        elem_func = types[item[NESTED][TYPE]]
    except KeyError:
        errors.append({"loc": loc, "msg": f"{item[NESTED].get(TYPE)} is not registered as type"})
        return
    if item.get(SKIPFAILED):
        return
    for idx, nested_item in enumerate(val):
        _run_scalar_check(elem_func, key, nested_item, item[NESTED], pre_fn, post_fn, (*loc, idx), errors)


def _collect_nested_errors(key, val, item, validation_func, pre_fn, post_fn, use_transforms, loc, errors):
    type_ = item[TYPE]
    if type_ not in (TYPEDICT, TYPELIST, TYPELISTDICTS, TYPEASOARR):
        errors.append({"loc": loc, "msg": f"type {type_} can't handle nested structures, use {TYPEASOARR}, {TYPELISTDICTS}, {TYPEDICT} instead"})
        return
    try:
        validation_func(key=key, val=val, **item)
    except Invalid as exc:
        errors.append({"loc": loc, "msg": str(exc)})
        return
    if type_ == TYPEDICT:
        _collect_dict_tree(pre_fn(val), item[NESTED], use_transforms, loc, errors)
    elif type_ == TYPELIST:
        _collect_list_errors(key, val, item, pre_fn, post_fn, loc, errors)
    elif type_ == TYPELISTDICTS and not item.get(SKIPFAILED):
        for idx, nested_item in enumerate(val):
            _collect_dict_tree(pre_fn(nested_item), item[NESTED], use_transforms, (*loc, idx), errors)
    elif type_ == TYPEASOARR:
        for nested_key, nested_val in val.items():
            _collect_dict_tree(nested_val, item[NESTED], False, (*loc, nested_key), errors)


def _resolve_field_transforms(item, use_transforms):
    if not use_transforms:
        identity = lambda x: x  # noqa:E731
        return identity, identity
    return get_transformation_func(item, PRETRANSFORM), get_transformation_func(item, TRANSFORM)


def _collect_single_key(key, item, input_dict, use_transforms, prefix, errors):
    loc = (*prefix, key)
    if key not in input_dict:
        if DEFAULT not in item and not item.get(OPTIONAL):
            errors.append({"loc": loc, "msg": f'key:"{key}" is not set'})
        return
    val = input_dict[key]
    if val is None and item.get(NULLABLE):
        return
    try:
        validation_func = types[item[TYPE]]
        pre_fn, post_fn = _resolve_field_transforms(item, use_transforms)
    except KeyError:
        errors.append({"loc": loc, "msg": f"{item.get(TYPE)} is not registered as type"})
        return
    except Invalid as exc:
        errors.append({"loc": loc, "msg": str(exc)})
        return
    if NESTED not in item:
        _run_scalar_check(validation_func, key, val, item, pre_fn, post_fn, loc, errors)
    else:
        _collect_nested_errors(key, val, item, validation_func, pre_fn, post_fn, use_transforms, loc, errors)


def _collect_dict_tree(input_dict, counter_dict, use_transforms, prefix, errors):
    if not isinstance(input_dict, dict):
        errors.append({"loc": prefix, "msg": f"{input_dict} not a dictionary but is of type {type(input_dict).__name__}"})
        return
    for key, item in counter_dict.items():
        _collect_single_key(key, item, input_dict, use_transforms, prefix, errors)
    for extra_key in input_dict:
        if extra_key not in counter_dict:
            errors.append({"loc": (*prefix, extra_key), "msg": f'invalid key: "{extra_key}"'})


def collect_all_errors(input_dict, counter_dict, use_transforms=False):
    errors = []
    _collect_dict_tree(input_dict, counter_dict, use_transforms, (), errors)
    return errors


def _format_collected_errors(errors):
    return "; ".join(f"{'.'.join(str(p) for p in e['loc']) or '__root__'}: {e['msg']}" for e in errors)


def scale(input_dict, counter_dict, handle_all_errors=False):
    try:
        return _scale(input_dict, counter_dict)
    except Invalid as exc:
        if handle_all_errors:
            errors = collect_all_errors(input_dict, counter_dict, use_transforms=True) or [{"loc": (), "msg": str(exc)}]
            raise Invalid(_format_collected_errors(errors), errors=errors) from None
        raise


def validate(input_dict, counter_dict, handle_all_errors=False):
    try:
        return _validate(input_dict, counter_dict)
    except Invalid as exc:
        if handle_all_errors:
            errors = collect_all_errors(input_dict, counter_dict, use_transforms=False) or [{"loc": (), "msg": str(exc)}]
            raise Invalid(_format_collected_errors(errors), errors=errors) from None
        raise
