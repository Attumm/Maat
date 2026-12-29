import functools

from .maat import Invalid, scale


def _compile_function_schema(func):
    import inspect
    from .adaptors.classes import compile_class

    sig = inspect.signature(func)
    annotations, attrs = {}, {}
    for name, param in sig.parameters.items():
        if param.kind in (param.VAR_POSITIONAL, param.VAR_KEYWORD):
            raise TypeError(f'@protected does not support *{name} or **{name} without an explicit schema')
        if param.annotation is param.empty:
            raise TypeError(f'Parameter {name!r} on {func.__name__}() must have a type annotation for @protected')
        annotations[name] = param.annotation
        if param.default is not param.empty:
            attrs[name] = param.default
    ns = {'__annotations__': annotations, '__module__': func.__module__}
    ns.update(attrs)
    return compile_class(type(f'_Protected_{func.__name__}', (), ns))


def _resolve_schema(validation_dic, func):
    if validation_dic is None:
        return _compile_function_schema(func)
    if not isinstance(validation_dic, dict):
        from .adaptors.classes import ClassAdaptor, compile_class
        if isinstance(validation_dic, type):
            return compile_class(validation_dic)
        if isinstance(validation_dic, ClassAdaptor):
            return validation_dic.counter_dict
    return validation_dic


def protected(validation_dic=None, fail_is_none=False, custom_exception=None):
    bare_func = None
    if validation_dic is not None and not isinstance(validation_dic, (dict, type)) and callable(validation_dic):
        from .adaptors.classes import ClassAdaptor
        if not isinstance(validation_dic, ClassAdaptor):
            bare_func = validation_dic
            validation_dic = None

    def decorator(func):
        schema = _resolve_schema(validation_dic, func)

        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            if len(args) > 0:
                kwargs.update(zip(func.__code__.co_varnames, args))
            try:
                cleaned_kwargs = scale(kwargs, schema)
            except Invalid:
                if fail_is_none:
                    return None
                elif custom_exception is not None:
                    raise custom_exception
                else:
                    raise
            return func(**cleaned_kwargs)

        return wrapper

    return decorator(bare_func) if bare_func is not None else decorator
