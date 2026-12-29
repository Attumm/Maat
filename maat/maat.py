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
        return input_dict.keys() <= counter_dict.keys()
    except (TypeError, AttributeError):
        return False


def find_missing_keys(input_dict, counter_dict):
    try:
        found_keys = ", ".join(set(input_dict) - set(counter_dict))
        return f"{found_keys} :expected keys: {', '.join(counter_dict.keys())}"
    except (TypeError, AttributeError):
        raise Invalid(f"{input_dict} not a dictionary but is of type {type(input_dict).__name__}")


_MUTABLE_DEFAULT_TYPES = (list, dict, set)


def _clone_default(val):
    if isinstance(val, list):
        return [_clone_default(x) if isinstance(x, _MUTABLE_DEFAULT_TYPES) else x for x in val]
    if isinstance(val, dict):
        return {k: (_clone_default(v) if isinstance(v, _MUTABLE_DEFAULT_TYPES) else v) for k, v in val.items()}
    return {_clone_default(x) if isinstance(x, _MUTABLE_DEFAULT_TYPES) else x for x in val}


def _scale(input_dict, counter_dict):  # noqa:C901

    if not keys_equality(input_dict, counter_dict):
        raise Invalid(f"invalid keys: {find_missing_keys(input_dict, counter_dict)}")

    validated_items = {}
    for key, item in counter_dict.items():
        try:
            val = input_dict[key]
        except KeyError:
            if DEFAULT in item:
                d = item[DEFAULT]
                validated_items[key] = _clone_default(d) if isinstance(d, _MUTABLE_DEFAULT_TYPES) else d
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
            validated_items[key] = post_transformation(validation_func(pre_transformation(val), key, item))
            continue

        type_ = item["type"]
        if type_ == TYPEDICT:
            validation_func(val, key, item)
            validated_items[key] = post_transformation(_scale(pre_transformation(input_dict[key]), counter_dict[key][NESTED]))

        elif type_ == TYPELIST:
            validation_func(val, key, item)
            validated_items[key] = item.get(EMPTYLIST, []) if len(val) == 0 else []

            try:
                validation_func = types[item[NESTED][TYPE]]
            except KeyError:
                raise Invalid(f"{item[NESTED].get(TYPE)} is not registered as type")

            for nested_item in val:
                try:
                    validated_items[key].append(post_transformation(validation_func(pre_transformation(nested_item), key, item[NESTED])))
                except Invalid:
                    if not item.get(SKIPFAILED):
                        raise

        elif type_ == TYPELISTDICTS:
            validation_func(val, key, item)
            validated_items[key] = []
            for nested_item in val:
                try:
                    validated_items[key].append(post_transformation(_scale(pre_transformation(nested_item), counter_dict[key][NESTED])))
                except Invalid:
                    if not item.get(SKIPFAILED):
                        raise

        elif type_ == TYPEASOARR:
            validation_func(val, key, item)

            for nested_key, nested_val in val.items():
                # TODO this could be nicer
                if key not in validated_items:
                    validated_items[key] = {}
                if nested_key not in validated_items[key]:
                    validated_items[key][nested_key] = {}

                validated_items[key][nested_key] = _scale(nested_val, counter_dict[key][NESTED])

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
                d = item[DEFAULT]
                validated_items[key] = _clone_default(d) if isinstance(d, _MUTABLE_DEFAULT_TYPES) else d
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
            validated_items[key] = validation_func(val, key, item)
            continue

        type_ = item["type"]
        if type_ == TYPEDICT:
            validation_func(val, key, item)
            validated_items[key] = _validate(input_dict[key], counter_dict[key][NESTED])

        elif type_ == TYPELIST:
            validation_func(val, key, item)
            validated_items[key] = item.get(EMPTYLIST, []) if len(val) == 0 else []

            try:
                validation_func = types[item[NESTED][TYPE]]
            except KeyError:
                raise Invalid(f"{item[NESTED].get(TYPE)} is not registered as type")

            for nested_item in val:
                try:
                    validated_items[key].append(validation_func(nested_item, key, item[NESTED]))
                except Invalid:
                    if not item.get(SKIPFAILED):
                        raise

        elif type_ == TYPELISTDICTS:
            validation_func(val, key, item)
            validated_items[key] = []
            for nested_item in val:
                try:
                    validated_items[key].append(_validate(nested_item, counter_dict[key][NESTED]))
                except Invalid:
                    if not item.get(SKIPFAILED):
                        raise

        elif type_ == TYPEASOARR:
            validation_func(val, key, item)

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


def _eval_all_list(key, val, item, pre_fn, post_fn, loc, errors):
    try:
        elem_func = types[item[NESTED][TYPE]]
    except KeyError:
        errors.append({"loc": loc, "msg": f"{item[NESTED].get(TYPE)} is not registered as type"})
        return []
    out_list = item.get(EMPTYLIST, []) if len(val) == 0 else []
    skip_failed = bool(item.get(SKIPFAILED))
    for idx, nested_item in enumerate(val):
        try:
            out_list.append(post_fn(elem_func(pre_fn(nested_item), key, item[NESTED])))
        except Invalid as exc:
            if not skip_failed:
                errors.append({"loc": (*loc, idx), "msg": str(exc)})
    return out_list


def _eval_all_list_dicts(val, item, pre_fn, post_fn, use_transforms, loc, errors):
    out_list = []
    skip_failed = bool(item.get(SKIPFAILED))
    for idx, nested_item in enumerate(val):
        item_loc = (*loc, idx)
        item_errs = []
        try:
            sub_out = _run_all_dict(pre_fn(nested_item), item[NESTED], use_transforms, item_loc, item_errs)
            if not item_errs:
                out_list.append(post_fn(sub_out))
        except Invalid as exc:
            item_errs.append({"loc": item_loc, "msg": str(exc)})
        if item_errs and not skip_failed:
            errors.extend(item_errs)
    return out_list


def _eval_all_dict_field(val, item, pre_fn, post_fn, use_transforms, loc, validated_items, key, errors):
    sub_errs = []
    try:
        sub_out = _run_all_dict(pre_fn(val), item[NESTED], use_transforms, loc, sub_errs)
        if not sub_errs:
            validated_items[key] = post_fn(sub_out)
    except Invalid as exc:
        sub_errs.append({"loc": loc, "msg": str(exc)})
    errors.extend(sub_errs)


def _eval_all_nested(key, val, item, validation_func, pre_fn, post_fn, use_transforms, loc, validated_items, errors):
    type_ = item[TYPE]
    if type_ not in (TYPEDICT, TYPELIST, TYPELISTDICTS, TYPEASOARR):
        errors.append({"loc": loc, "msg": f"type {type_} can't handle nested structures, use {TYPEASOARR}, {TYPELISTDICTS}, {TYPEDICT} instead"})
        return
    try:
        validation_func(val, key, item)
    except Invalid as exc:
        errors.append({"loc": loc, "msg": str(exc)})
        return
    if type_ == TYPEDICT:
        _eval_all_dict_field(val, item, pre_fn, post_fn, use_transforms, loc, validated_items, key, errors)
    elif type_ == TYPELIST:
        validated_items[key] = _eval_all_list(key, val, item, pre_fn, post_fn, loc, errors)
    elif type_ == TYPELISTDICTS:
        validated_items[key] = _eval_all_list_dicts(val, item, pre_fn, post_fn, use_transforms, loc, errors)
    else:
        validated_items[key] = {
            nk: _run_all_dict(nv, item[NESTED], use_transforms, (*loc, nk), errors)
            for nk, nv in val.items()
        }


def _resolve_field_transforms(item, use_transforms):
    if not use_transforms:
        identity = lambda x: x  # noqa:E731
        return identity, identity
    return get_transformation_func(item, PRETRANSFORM), get_transformation_func(item, TRANSFORM)


def _lookup_validator_and_transforms(item, use_transforms, loc, errors):
    try:
        return types[item[TYPE]], *_resolve_field_transforms(item, use_transforms)
    except KeyError:
        errors.append({"loc": loc, "msg": f"{item.get(TYPE)} is not registered as type"})
    except Invalid as exc:
        errors.append({"loc": loc, "msg": str(exc)})
    return None, None, None


def _eval_all_single_key(key, item, input_dict, use_transforms, prefix, validated_items, errors):
    loc = (*prefix, key)
    if key not in input_dict:
        if DEFAULT in item:
            d = item[DEFAULT]
            validated_items[key] = _clone_default(d) if isinstance(d, _MUTABLE_DEFAULT_TYPES) else d
        elif not item.get(OPTIONAL):
            errors.append({"loc": loc, "msg": f'key:"{key}" is not set'})
        return
    val = input_dict[key]
    if val is None and item.get(NULLABLE):
        validated_items[key] = None
        return
    validation_func, pre_fn, post_fn = _lookup_validator_and_transforms(item, use_transforms, loc, errors)
    if validation_func is None:
        return
    if NESTED not in item:
        try:
            validated_items[key] = post_fn(validation_func(pre_fn(val), key, item))
        except Invalid as exc:
            errors.append({"loc": loc, "msg": str(exc)})
    else:
        _eval_all_nested(key, val, item, validation_func, pre_fn, post_fn, use_transforms, loc, validated_items, errors)


def _run_all_dict(input_dict, counter_dict, use_transforms, prefix, errors):
    if not isinstance(input_dict, dict):
        errors.append({"loc": prefix, "msg": f"{input_dict} not a dictionary but is of type {type(input_dict).__name__}"})
        return {}
    validated_items = {}
    for key, item in counter_dict.items():
        _eval_all_single_key(key, item, input_dict, use_transforms, prefix, validated_items, errors)
    for extra_key in input_dict:
        if extra_key not in counter_dict:
            errors.append({"loc": (*prefix, extra_key), "msg": f'invalid key: "{extra_key}"'})
    return validated_items


def collect_all_errors(input_dict, counter_dict, use_transforms=False):
    errors = []
    _run_all_dict(input_dict, counter_dict, use_transforms, (), errors)
    return errors


def _format_collected_errors(errors):
    return "; ".join(f"{'.'.join(str(p) for p in e['loc']) or '__root__'}: {e['msg']}" for e in errors)


def scale(input_dict, counter_dict, handle_all_errors=False):
    if not handle_all_errors:
        return _scale(input_dict, counter_dict)
    errors = []
    out = _run_all_dict(input_dict, counter_dict, True, (), errors)
    if errors:
        raise Invalid(_format_collected_errors(errors), errors=errors)
    return out


def validate(input_dict, counter_dict, handle_all_errors=False):
    if not handle_all_errors:
        return _validate(input_dict, counter_dict)
    errors = []
    out = _run_all_dict(input_dict, counter_dict, False, (), errors)
    if errors:
        raise Invalid(_format_collected_errors(errors), errors=errors)
    return out
