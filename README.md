# Maat
[![PyPI](https://img.shields.io/pypi/v/Maat.svg)](https://pypi.org/project/Maat/)
[![CI](https://github.com/Attumm/Maat/actions/workflows/ci.yml/badge.svg)](https://github.com/Attumm/Maat/actions/workflows/ci.yml)
[![Downloads](https://static.pepy.tech/badge/maat/month)](https://pepy.tech/project/maat)
[![codecov](https://codecov.io/gh/Attumm/Maat/graph/badge.svg?token=CORUIP41EU)](https://codecov.io/gh/Attumm/Maat)

Maat is an extensible validation and transformation library for Python, built around simplicity, readability, and zero runtime dependencies. It handles nested dictionaries, plain Python classes, dataclasses, Pydantic-style models, and encrypted payloads in pure Python. The project is named after the ancient Egyptian goddess [Maat](https://en.wikipedia.org/wiki/Maat), who weighed the heart on a feather scale in the *Book of the Dead*.

Like Maat's scale, the library weighs an input dictionary against a counter-dictionary validation schema (`counter_dict`) to produce a new validated and optionally transformed dictionary, or hydrates Python classes and models directly using only the Python standard library.

**Quick Links:** [Option 1: Dictionary Schemas](#option-1-dictionary-schemas) · [Option 2: Plain Classes and Dataclasses](#option-2-plain-classes-and-dataclasses) · [Option 3: Pydantic-Compatible `BaseModel`](#option-3-pydantic-compatible-basemodel) · [Built-in Types](#2-built-in-types-and-constraints-reference) · [Field Control](#3-field-control-default-optional-nullable-skip_failed-empty_list) · [Nesting](#4-nesting-and-collection-shapes) · [Transformations (`scale`)](#5-transformations-and-serialization-scale) · [`@protected`](#6-function-argument-protection-protected) · [Custom Types](#8-extending-maat-with-custom-validation-types-maattypes) · [Encrypted Data](#9-secure-validation-on-encrypted-data) · [Benchmarks](#benchmark)

## Key Features

* **Three Ways to Define Schemas:** Validate with plain Python dictionary schemas, zero-inheritance Python classes and `@dataclass` types, or a drop-in Pydantic-compatible `BaseModel` adapter.
* **Simplicity and Readability:** Validation schemas mirror the exact shape of the data they validate, making rules straightforward to write, review, and maintain.
* **Zero-Inheritance Classes and Dataclasses:** Define schemas with plain Python classes or any `@dataclass` (`validate_class`, `to_instance`, `to_dict`, `ClassAdapter`) using `Annotated[int, {'min_amount': 1}]`, `field(default_factory=...)`, or `number: int = {'min_amount': 1}`, with no base-class inheritance or metaclasses.
* **Drop-in Pydantic v2 Interface:** Use `BaseModel`, `Field`, `ConfigDict`, `TypeAdapter`, `ValidationError`, and `model_tool_schema()` for FastAPI routes, serverless functions, and JSON or tool-calling schemas without binary wheel dependencies.
* **Encrypted Data Validation:** Validate encrypted fields in flight (`pre_transform` -> validate -> `transform`) so sensitive data stays encrypted before and after validation.
* **Zero Runtime Dependencies:** Uses only the Python standard library with PEP 561 `py.typed` metadata (`test-requirements.txt` is only for running the test suite).
* **Fast Pure-Python Engine:** Fastest pure-Python validation library in Pydantic's open-source benchmark suite (`5.0μs`, within `1.2x` of Rust-backed Pydantic v2).

---

## Installation

```sh
pip install maat
```

---

## Choose How You Want to Use Maat

Maat provides three ways to define schemas on top of the same validation engine. Pick the one that fits your codebase, or mix them in the same project:

| Option | Best For | Entry Points | Guide |
| --- | --- | --- | --- |
| **[1. Dictionary Schemas](#option-1-dictionary-schemas)** | Dynamic payloads, config dicts, zero object allocation (`dict -> dict`) | `validate`, `scale` | [Section 1](#1-quickstart-validate-and-fail-fast-invalid) |
| **[2. Plain Classes and Dataclasses](#option-2-plain-classes-and-dataclasses)** | Domain models using regular Python classes or `@dataclass` (`frozen`, `slots`) with zero base class | `validate_class`, `to_instance`, `to_dict` | [Section 7](#7-plain-python-class-and-dataclass-schemas) |
| **[3. Pydantic-Compatible `BaseModel`](#option-3-pydantic-compatible-basemodel)** | FastAPI apps, AWS Lambda / Cloud Run startup, JSON Schema and AI tool definitions, `e.errors()` | `BaseModel`, `Field`, `TypeAdapter` | [Section 7.5](#75-pydantic-compatible-adapter-basemodel-field-configdict-typeadapter-ai-tool-schemas-and-fastapi) |

### Option 1: Dictionary Schemas

Full guide: [Section 1: Quickstart (`validate` and `Invalid`)](#1-quickstart-validate-and-fail-fast-invalid).

```python
from maat import validate

raw = {
    "number": 123,
    "street": "John Doe Street",
}

address_schema = {
    "number": {"type": "int", "min_amount": 1},
    "street": {"type": "str", "min_length": 5, "max_length": 99},
}

validated = validate(raw, address_schema)
assert validated == {"number": 123, "street": "John Doe Street"}
```

### Option 2: Plain Classes and Dataclasses

Full guide: [Section 7: Plain Python Class and Dataclass Schemas](#7-plain-python-class-and-dataclass-schemas).

```python
from dataclasses import field
from maat import to_dict, to_instance, validate_class


class Address:
    number: int = {"min_amount": 1}
    street: str = {"min_length": 5, "max_length": 99}
    meta: dict = field(default_factory=dict)  # no {'default': {}} wrapper needed


raw = {"number": 123, "street": "John Doe Street"}

# 1. Fast dict -> dict validation (compiled once and cached; zero object allocation)
validated = validate_class(raw, Address)
assert validated == {"number": 123, "street": "John Doe Street", "meta": {}}

# 2. Hydrate an Address instance in 1 line, and unwrap back automatically
address = to_instance(raw, Address)
assert address.street == "John Doe Street"
assert address.meta == {}
assert to_dict(address) == validated
```

### Option 3: Pydantic-Compatible BaseModel

Full guide: [Section 7.5: Pydantic-Compatible Adapter](#75-pydantic-compatible-adapter-basemodel-field-configdict-typeadapter-ai-tool-schemas-and-fastapi).

```python
from maat import BaseModel, Field


class AddressModel(BaseModel):
    number: int = Field(ge=1)
    street: str = Field(min_length=5, max_length=99)


address = AddressModel.model_validate({"number": "123", "street": "John Doe Street"})
assert address.number == 123
assert address.model_dump() == {"number": 123, "street": "John Doe Street"}
```

---

## 1. Quickstart (`validate` and Fail-Fast `Invalid`)

`validate(input_dict, counter_dict)` validates an input dictionary against a schema and returns a new validated dictionary. By default, Maat follows a **fail-fast** policy and raises `maat.Invalid` immediately when a value, type, or key is invalid; pass `handle_all_errors=True` to `validate()` or `scale()` (or call `collect_all_errors()`) when you want every validation error collected in `exc.errors` across a full payload.

```python
from maat import Invalid, validate

user_schema = {
    "name": {"type": "str", "choices": ["John Doe", "Jane Doe"]},
    "street": {"type": "str", "min_length": 5, "max_length": 99},
    "number": {"type": "int", "min_amount": 1},
}

# Valid input returns a new validated dictionary
valid_user = validate(
    {"name": "John Doe", "street": "John Doe Street", "number": 123},
    user_schema,
)
assert valid_user == {
    "name": "John Doe",
    "street": "John Doe Street",
    "number": 123,
}

# 1. Disallowed choice
try:
    validate({"name": "Peter Pan", "street": "Main Street", "number": 1}, user_schema)
except Invalid as exc:
    assert str(exc) == (
        'key: "name" contains invalid item "Peter Pan": '
        "not in valid choices ['John Doe', 'Jane Doe']"
    )

# 2. Wrong type
try:
    validate({"name": 42, "street": "Main Street", "number": 1}, user_schema)
except Invalid as exc:
    assert str(exc) == 'key: "name" contains invalid item "42" with type "int": not of type string'

# 3. Unknown extra key
try:
    validate({"user": "John Doe"}, user_schema)
except Invalid as exc:
    assert str(exc) == "invalid keys: user :expected keys: name, street, number"

# 4. Missing required key
try:
    validate({"name": "Jane Doe", "street": "Main Street"}, user_schema)
except Invalid as exc:
    assert str(exc) == 'key:"number" is not set'
```

---

## 2. Built-in Types and Constraints Reference

### Built-in Types

| Type | Python Input | Supported Validator Constraints |
| --- | --- | --- |
| `'str'` | `str` | `min_length`, `max_length`, `regex`, `choices`, `cast` |
| `'int'` | `int` | `min_amount`, `max_amount`, `gt`, `lt`, `cast` |
| `'float'` | `float` (rejects `NaN`) | `min_amount`, `max_amount`, `gt`, `lt`, `cast` |
| `'bool'` | `bool` | `choices`, `cast` (`'true'`/`'false'`/`1`/`0`) |
| `'bytes'` | `bytes` | `min_length`, `max_length`, `choices`, `encoding`, `cast` (`str` / `bytearray`) |
| `'decimal'` | `decimal.Decimal` (finite) | `min_amount`, `max_amount`, `gt`, `lt`, `max_digits`, `decimal_places`, `choices`, `cast` |
| `'datetime'` | `datetime.datetime` | `formats` (default ISO-8601), `min_amount`, `max_amount`, `gt`, `lt`, `tz` (`'aware'` / `'naive'`), `cast` |
| `'date'` | `datetime.date` | `formats` (default `YYYY-MM-DD`), `min_amount`, `max_amount`, `gt`, `lt`, `cast` |
| `'time'` | `datetime.time` | `formats` (default ISO time), `min_amount`, `max_amount`, `gt`, `lt`, `tz` (`'aware'` / `'naive'`), `cast` |
| `'timedelta'` | `datetime.timedelta` | `min_amount`, `max_amount`, `gt`, `lt`, `cast` (ISO duration / `HH:MM:SS` / seconds) |
| `'uuid'` | `str` or `uuid.UUID` | `version` (default `4`; `None` for any UUID version), `cast` (returns `UUID`) |
| `'enum'` | `enum.Enum` (or exact literal) | `enum_cls`, `choices`, `cast` |
| `'email'` | `str` (`Email` / `EmailStr`) | `min_length`, `max_length`, `regex`, `choices`, `cast` (strips whitespace and lowercases domain) |
| `'url'` | `str` (`Url` / `HttpUrl` / `AnyUrl`) | `schemes` (default `('http', 'https')`), `min_length`, `max_length`, `regex`, `choices`, `cast` |
| `'ip'`, `'ipv4'`, `'ipv6'` | `str`, `IPv4Address`, `IPv6Address` | `version` (`None`, `4`, `6`), `cast` (returns `IPv4Address` / `IPv6Address`) |
| `'path'` | `pathlib.PurePath` (`Path`) | `allow_relative` (default `True`), `cast` (`str` -> `Path`) |
| `'list'` | `list` | `min_amount`, `max_amount`, plus optional `nested`, `skip_failed`, `empty_list` |
| `'set'`, `'frozenset'` | `set` / `frozenset` | `min_amount`, `max_amount`, `items` (element validator spec), `cast` |
| `'tuple'` | `tuple` | `min_amount`, `max_amount`, `items` (uniform element spec or tuple of positional specs), `cast` |
| `'dict'` | `dict` | `min_amount`, `max_amount`, `key_regex`, plus optional `nested` |
| `'list_dicts'` | `list` of `dict` | `min_amount`, `max_amount`, `nested` (dict schema), `skip_failed` |
| `'aso_array'` | `dict` mapping dynamic keys to `dict` | `min_amount`, `max_amount`, `key_regex`, `nested` (dict schema) |

### Starting Point Example

Copy and adapt this self-contained template covering all built-in types and constraint options:

```python
from maat import validate

starting_schema = {
    "name": {
        "type": "str",
        "cast": True,
        "min_length": 1,
        "max_length": 12,
        "regex": r"(\w+ )(\w+)",
        "choices": ["John Doe", "Jane Doe"],
    },
    "age": {"type": "int", "cast": True, "min_amount": 1, "max_amount": 150},
    "score": {"type": "float", "cast": True, "min_amount": 1, "max_amount": 150},
    "request_id": {"type": "uuid"},
    "items": {"type": "list", "min_amount": 1, "max_amount": 5},
    "metadata": {"type": "dict", "min_amount": 1, "max_amount": 2, "key_regex": r"^[a-z_]+$"},
    "members": {
        "type": "list_dicts",
        "min_amount": 1,
        "nested": {
            "handle": {"type": "str", "min_length": 2},
            "points": {"type": "int", "min_amount": 0},
        },
    },
    "regions": {
        "type": "aso_array",
        "key_regex": r"^[a-z]{2}$",
        "nested": {
            "city": {"type": "str", "min_length": 2},
        },
    },
}

payload = {
    "name": "John Doe",
    "age": "33",
    "score": "98.5",
    "request_id": "c9bf9e57-1685-4c89-bafb-ff5af830be8a",
    "items": ["alpha", "beta"],
    "metadata": {"env": "prod", "tier": "core"},
    "members": [{"handle": "jdoe", "points": 42}],
    "regions": {"nl": {"city": "Amsterdam"}},
}

result = validate(payload, starting_schema)
assert result["age"] == 33
assert result["score"] == 98.5
assert result["regions"]["nl"]["city"] == "Amsterdam"
```

---

## 3. Field Control (`default`, `optional`, `nullable`, `skip_failed`, `empty_list`)

Every field in a Maat schema can control missing, `None`, and invalid list elements:

* **`'default': <value>`:** Supplies `<value>` when the key is omitted from the input dictionary.
* **`'optional': True`:** Allows the key to be omitted without inserting it into the output dictionary.
* **`'nullable': True`:** Allows an explicitly provided `None` value (`{'field': None}`). Combine `'optional': True` and `'nullable': True` when a field may be either omitted or `None`.
* **`'skip_failed': True`:** On `'list'` (with `'nested'`) and `'list_dicts'`, silently drops elements that fail nested validation instead of raising `Invalid`.
* **`'empty_list': <fallback>`:** On `'list'` (with `'nested'`), replaces an empty input list `[]` with `<fallback>` (defaults to `[]`).

```python
from maat import validate

schema = {
    "retries": {"type": "int", "min_amount": 1, "default": 3},
    "timeout": {"type": "float", "optional": True},
    "nickname": {"type": "str", "nullable": True},
    "note": {"type": "str", "optional": True, "nullable": True},
    "valid_ports": {
        "type": "list",
        "skip_failed": True,
        "nested": {"type": "int", "min_amount": 1, "max_amount": 65535},
    },
    "tags": {
        "type": "list",
        "empty_list": ["untagged"],
        "nested": {"type": "str", "min_length": 1},
    },
}

validated = validate(
    {
        "nickname": None,
        "valid_ports": [80, -5, "bad", 443, 99999],
        "tags": [],
    },
    schema,
)

assert validated == {
    "retries": 3,                 # populated from 'default'
    "nickname": None,             # allowed by 'nullable'
    "valid_ports": [80, 443],     # invalid items filtered by 'skip_failed'
    "tags": ["untagged"],         # [] replaced by 'empty_list'
}
assert "timeout" not in validated
assert "note" not in validated
```

---

## 4. Nesting and Collection Shapes

Maat supports nested data structures across four composable container shapes:

1. **Nested dictionary (`'type': 'dict'` + `'nested'`):** Fixed schema for an embedded dictionary.
2. **Typed scalar list (`'type': 'list'` + `'nested'`):** Validates every element in a list against a scalar validator spec.
3. **List of dictionaries (`'type': 'list_dicts'` + `'nested'`):** Validates each list element against a nested `counter_dict`.
4. **Associative array (`'type': 'aso_array'` + `'nested'`):** Validates dynamic dictionary keys (optionally constrained with `key_regex`) whose values all share a nested `counter_dict`.

> **Deep Nesting:** Maat supports nesting up to Python's recursion limit (~1,000 levels by default, adjustable via `sys.setrecursionlimit()`). See [`tests/test_corner_case.py`](https://github.com/Attumm/Maat/blob/main/tests/test_corner_case.py) for 800+ level nesting benchmarks and tests.

```python
from maat import validate

order_schema = {
    # 1. Nested dictionary
    "shipping": {
        "type": "dict",
        "key_regex": r"^\w+$",
        "nested": {
            "street": {"type": "str", "min_length": 5, "max_length": 99},
            "number": {"type": "int", "min_amount": 1},
        },
    },
    # 2. Typed scalar list
    "coupons": {
        "type": "list",
        "nested": {"type": "str", "min_length": 3, "max_length": 16},
    },
    # 3. List of dictionaries
    "line_items": {
        "type": "list_dicts",
        "min_amount": 1,
        "nested": {
            "sku": {"type": "str", "min_length": 2},
            "qty": {"type": "int", "min_amount": 1},
        },
    },
    # 4. Associative map (dynamic keys -> validated dict values)
    "warehouses": {
        "type": "aso_array",
        "key_regex": r"^[A-Z]{2}$",
        "nested": {
            "city": {"type": "str", "min_length": 2},
            "stock": {"type": "int", "min_amount": 0},
        },
    },
}

order_input = {
    "shipping": {"street": "John Doe Street", "number": 123},
    "coupons": ["WELCOME10", "VIP2026"],
    "line_items": [
        {"sku": "KB-01", "qty": 2},
        {"sku": "MS-09", "qty": 1},
    ],
    "warehouses": {
        "NL": {"city": "Amsterdam", "stock": 50},
        "DE": {"city": "Berlin", "stock": 25},
    },
}

validated_order = validate(order_input, order_schema)
assert validated_order == order_input
```

---

## 5. Transformations and Serialization (`scale`)

Maat separates pure validation from transformation so pure validation pays zero transformation overhead:

* **`validate(input_dict, counter_dict)`:** Runs validation only (ignores `pre_transform` and `transform`).
* **`scale(input_dict, counter_dict)`:** Runs `pre_transform` **before** validating the value, then runs `transform` **after** validation succeeds.

### Built-in Transformations (`maat.registered_transformation`)

`'int'`, `'str'`, `'float'`, `'list'`, `'json'` (`json.dumps`), and `'json_dict'` (`json.loads`). You can register your own transformations in `maat.registered_transformation`.

```python
import json
from maat import registered_transformation, scale, validate

registered_transformation["normalize_email"] = lambda s: s.strip().lower()

payload_schema = {
    "email": {
        "type": "str",
        "pre_transform": "normalize_email",
        "regex": r"^[^@\s]+@[^@\s]+\.[^@\s]+$",
    },
    "count": {
        "type": "int",
        "pre_transform": "int",
        "min_amount": 1,
        "transform": "str",
    },
    "ratios": {
        "type": "list",
        "pre_transform": "float",
        "nested": {"type": "float", "min_amount": 0.0},
    },
    "letters": {
        "type": "list",
        "pre_transform": "list",
        "min_amount": 1,
    },
    "raw_payload": {
        "type": "dict",
        "pre_transform": "json_dict",
        "key_regex": r"^[a-z_]+$",
    },
    "config": {
        "type": "dict",
        "transform": "json",
        "nested": {
            "mode": {"type": "str", "choices": ["fast", "strict"]},
            "workers": {"type": "int", "min_amount": 1},
        },
    },
}

raw_input = {
    "email": "  Alice@Example.COM  ",
    "count": "7",
    "ratios": ["0.5", "1.25"],
    "letters": "abc",
    "raw_payload": '{"source": "api"}',
    "config": {"mode": "fast", "workers": 4},
}

scaled = scale(raw_input, payload_schema)
assert scaled == {
    "email": "alice@example.com",
    "count": "7",
    "ratios": [0.5, 1.25],
    "letters": ["a", "b", "c"],
    "raw_payload": {"source": "api"},
    "config": json.dumps({"mode": "fast", "workers": 4}),
}

# Pure validate() skips pre_transform / transform when data is already typed
already_typed = {
    "email": "alice@example.com",
    "count": 7,
    "ratios": [0.5, 1.25],
    "letters": ["a", "b", "c"],
    "raw_payload": {"source": "api"},
    "config": {"mode": "fast", "workers": 4},
}
assert validate(already_typed, payload_schema) == already_typed

registered_transformation.pop("normalize_email", None)
```

---

## 6. Function Argument Protection (`@protected`)

`@protected(schema)` validates and scales positional and keyword arguments before executing a function:

* Default behavior raises `maat.Invalid` on invalid arguments.
* `fail_is_none=True` returns `None` instead of raising when validation fails.
* `custom_exception=<ExceptionInstanceOrClass>` raises your own exception on failure.

```python
from maat import Invalid, protected

create_user_schema = {
    "name": {"type": "str", "choices": ["John Doe", "Jane Doe"]},
    "age": {"type": "int", "pre_transform": "int", "min_amount": 18},
    "role": {"type": "str", "default": "member"},
}


@protected(create_user_schema)
def create_user(name, age, role="member"):
    return f"{name} ({age}) [{role}]"


# Positional and keyword arguments are both validated and scaled
assert create_user("John Doe", "29") == "John Doe (29) [member]"
assert create_user(name="Jane Doe", age=34, role="admin") == "Jane Doe (34) [admin]"

try:
    create_user("Peter Pan", 25)
except Invalid as exc:
    assert 'not in valid choices' in str(exc)


# Return None on invalid input with fail_is_none=True
@protected(create_user_schema, fail_is_none=True)
def try_create_user(name, age, role="member"):
    return f"{name} ({age}) [{role}]"


assert try_create_user("Peter Pan", 25) is None


# Raise a custom domain exception on invalid input
@protected(create_user_schema, custom_exception=ValueError("invalid user arguments"))
def strict_create_user(name, age, role="member"):
    return f"{name} ({age}) [{role}]"


try:
    strict_create_user("John Doe", 12)
except ValueError as exc:
    assert str(exc) == "invalid user arguments"
```

---

## 7. Plain Python Class and Dataclass Schemas

Maat follows an **`out -> inner -> out`** architecture for class schemas:

1. **Zero Inheritance:** Write plain Python classes (`class Address:`) or **any `@dataclass`** (`@dataclass`, `@dataclass(frozen=True)`, `@dataclass(slots=True)`, `@dataclass(kw_only=True)`), with no `BaseModel` and no metaclasses.
2. **Both Constraint Syntaxes Supported:** Attach constraints either via PEP 593 `Annotated[int, {'min_amount': 1}]` (compatible with `mypy`, `pyright`, VS Code, and PyCharm), `dataclasses.field(metadata={...})`, or concise `number: int = {'min_amount': 1}` class attributes, plus `field(default_factory=dict)` and `field(default_factory=list)` on both dataclasses and plain classes.
3. **Zero-Setup Cached API (`WeakKeyDictionary`):**
   * `validate_class(data, Cls)` and `scale_class(data, Cls)`: compile `Cls` on first call (cached in a `WeakKeyDictionary` for ~25 ns lookups thereafter) and validate `dict -> dict` with **zero object allocation**.
   * `to_instance(data, Cls)`: hydrates typed `Cls` instances in one line, and `to_dict(instance)` unwraps them back to plain dictionaries automatically.
   * `ClassAdapter(Cls)` (aliased as `ClassAdaptor`) and `compile_class(Cls)` (which returns a defensive deep copy of the compiled `counter_dict`) are also available when you want an explicit adapter object or raw schema dict.

### 7.1 Plain Classes with `validate_class`, `to_instance`, and `to_dict`

No `ClassAdapter(...)` setup variable is required: `User` is compiled on first call and cached automatically. Standard annotations (`int`, `str`, `float`, `UUID`, `Optional[T]`, `List[T]`, `List[NestedClass]`, `Dict[str, NestedClass]`, `dict`, and `ClassVar`) work alongside methods, `@property`, and foreign DTO objects:

```python
from dataclasses import field
from typing import ClassVar, Dict, List, Optional
from uuid import UUID
from maat import ClassAdapter, compile_class, to_dict, to_instance, validate_class


class Address:
    city: str = {"min_length": 1, "max_length": 64}
    house_number: int = {"min_amount": 1}


class User:
    SCHEMA_VERSION: ClassVar[int] = 1

    id: int = {"min_amount": 1}
    uid: UUID
    name: str = {"min_length": 1, "max_length": 35}
    role: str = "member"
    nickname: Optional[str] = None
    tags: List[str] = ["user"]
    labels: List[str] = {"optional": True, "min_amount": 1, "nested": {"min_length": 2}}
    notes: str = {"optional": True}
    meta: dict = field(default_factory=dict)
    address: Address
    offices: Dict[str, Address] = {"optional": True}

    @property
    def summary(self) -> str:
        return f"{self.name} @ {self.address.city}"


raw = {
    "id": 23,
    "uid": "c9bf9e57-1685-4c89-bafb-ff5af830be8a",
    "name": "John Doe",
    "address": {"city": "Amsterdam", "house_number": 42},
    "offices": {"hq": {"city": "Utrecht", "house_number": 7}},
}

# 1. Fast dict -> dict validation (zero object allocation)
validated_dict = validate_class(raw, User)
assert validated_dict["role"] == "member"
assert validated_dict["meta"] == {}
assert "notes" not in validated_dict

# 2. Hydrate plain instances in 1 line (mutable defaults stay isolated per call)
user = to_instance(raw, User)
user.tags.append("mutated")
fresh_user = to_instance(raw, User)
assert fresh_user.tags == ["user"]
assert fresh_user.summary == "John Doe @ Amsterdam"
assert fresh_user.offices["hq"].city == "Utrecht"
assert to_dict(fresh_user) == validated_dict

# Omitted 'optional: True' fields raise AttributeError (never leak constraint dicts)
try:
    _ = fresh_user.notes
    raise AssertionError("Expected AttributeError")
except AttributeError:
    pass

# 3. Validate or hydrate from arbitrary foreign DTO objects via __dict__
class ExternalUserDTO:
    def __init__(self, payload):
        self.__dict__ = dict(payload)


dto = ExternalUserDTO(raw)
assert validate_class(dto, User) == validated_dict
assert to_instance(dto, User).address.city == "Amsterdam"

# Explicit handle or defensive counter_dict copy when needed
assert ClassAdapter(User).validate(raw) == validated_dict
assert "SCHEMA_VERSION" not in compile_class(User)
```

### 7.2 Any `@dataclass` (`@dataclass`, `frozen=True`, `slots=True`) with `Annotated`

No `maat` imports are needed in your model definitions. Models work cleanly with `mypy`, `pyright`, VS Code, and PyCharm, keeping standard `__init__`, `__repr__`, and `==` equality:

```python
from dataclasses import dataclass, field
from typing import Annotated, List, Optional
from maat import to_dict, to_instance, validate_class


@dataclass(frozen=True)
class GeoPoint:
    lat: Annotated[float, {"min_amount": -90.0, "max_amount": 90.0}]
    lng: Annotated[float, {"min_amount": -180.0, "max_amount": 180.0}]


@dataclass(slots=True)
class StoreLocation:
    id: Annotated[int, {"min_amount": 1}]
    name: Annotated[str, {"min_length": 2, "max_length": 64}]
    coords: GeoPoint
    tags: Annotated[List[Annotated[str, {"min_length": 2}]], {"min_amount": 1}] = field(
        default_factory=lambda: ["retail"]
    )
    meta: dict = field(default_factory=dict)
    notes: Annotated[Optional[str], {"max_length": 120}] = None


raw_store = {
    "id": 10,
    "name": "Amsterdam Flagship",
    "coords": {"lat": 52.3676, "lng": 4.9041},
}

# Hydrates slotted StoreLocation and nested frozen GeoPoint
store = to_instance(raw_store, StoreLocation)
assert store == StoreLocation(
    id=10,
    name="Amsterdam Flagship",
    coords=GeoPoint(lat=52.3676, lng=4.9041),
    tags=["retail"],
    meta={},
    notes=None,
)
assert to_dict(store) == validate_class(raw_store, StoreLocation)
```

### 7.3 Mixing Styles (`Annotated`, `field(metadata=...)`, and `= {...}` Together)

You can mix constraint styles across classes, or inside the same class:

```python
from dataclasses import dataclass, field
from typing import Annotated
from maat import to_instance


@dataclass
class OrderItem:
    sku: Annotated[str, {"min_length": 2}]                  # PEP 593 Annotated
    qty: int = field(default=1, metadata={"min_amount": 1}) # dataclass field metadata and default


class Order:
    order_id: Annotated[int, {"min_amount": 1}]
    priority: int = {"min_amount": 1, "max_amount": 5}      # classic Maat dict syntax
    items: list[OrderItem]                                  # plain class embedding @dataclass
    context: dict = field(default_factory=dict)


order = to_instance(
    {"order_id": 42, "priority": 2, "items": [{"sku": "KB-01"}]},
    Order,
)
assert order.items[0] == OrderItem(sku="KB-01", qty=1)
assert order.context == {}
```

### 7.4 Inheritance, Transformations (`scale_class`), and `@protected` on Classes or Functions

Subclasses inherit and override parent fields along Python's MRO, `to_instance()` automatically uses `scale` when transforms are present, and `@protected` works directly on **annotated functions** or **schema classes**:

```python
from typing import Annotated
from maat import Invalid, protected, registered_transformation, scale_class, to_instance

registered_transformation["strip_title"] = lambda s: s.strip()


class BaseAccount:
    id: int = {"min_amount": 1}
    role: str = "member"
    tier: str = "free"


class AdminAccount(BaseAccount):
    role: str = {"choices": ["admin", "superadmin"]}
    tier = "enterprise"
    department: str = {"pre_transform": "strip_title", "min_length": 2}


admin = to_instance(
    {"id": 1, "role": "superadmin", "department": "  Security  "},
    AdminAccount,
)
assert admin.tier == "enterprise"
assert admin.department == "Security"
assert scale_class({"id": 2, "role": "admin", "department": "  Infra  "}, AdminAccount) == {
    "id": 2,
    "role": "admin",
    "tier": "enterprise",
    "department": "Infra",
}


# Option A: Decorate an annotated function directly (compiled once at decoration time)
@protected
def open_store(
    name: Annotated[str, {"min_length": 2}],
    capacity: Annotated[int, {"cast": True, "min_amount": 1}],
    country: str = "NL",
):
    return {"name": name, "capacity": capacity, "country": country}


assert open_store("Delft Hub", "150") == {
    "name": "Delft Hub",
    "capacity": 150,
    "country": "NL",
}


# Option B: Pass a plain class or @dataclass directly to @protected(...)
class CreateAccountArgs:
    username: str = {"min_length": 3}
    age: int = {"cast": True, "min_amount": 18}
    role: str = "member"


@protected(CreateAccountArgs)
def create_account(username, age, role="member"):
    return {"username": username, "age": age, "role": role}


assert create_account("alice", "24") == {"username": "alice", "age": 24, "role": "member"}

try:
    create_account("alice", "15")
except Invalid as exc:
    assert "integer is less then 18" in str(exc)

registered_transformation.pop("strip_title", None)
```

### 7.5 Pydantic-Compatible Adapter (`BaseModel`, `Field`, `ConfigDict`, `TypeAdapter`, AI Tool Schemas, and FastAPI)

When migrating or integrating with frameworks, AWS Lambda handlers, FastAPI routes, or LLM tool-calling pipelines that expect Pydantic's interface, Maat includes a zero-dependency 1:1 Pydantic-compatible adapter (`BaseModel`, `ConfigDict`, `Field`, `TypeAdapter`, `@field_validator`, `@model_validator`, `@pydantic_model`, and `ValidationError`) backed directly by Maat's engine:

```python
from typing import Literal
from maat import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, field_validator


class SearchHotelsTool(BaseModel):
    """Search available hotels for an AI travel assistant."""
    model_config = ConfigDict(str_strip_whitespace=True)

    city: str = Field(min_length=2, max_length=64, description="Target city")
    guests: int = Field(default=2, gt=0, le=16, description="Number of guests")
    tier: Literal["budget", "standard", "luxury"] = "standard"
    verified_only: bool = False

    @field_validator("city")
    @classmethod
    def reject_placeholder(cls, v: str) -> str:
        if v.lower() == "unknown":
            raise ValueError("city must be known")
        return v


# 1. Lax coercion and default extra='ignore' match Pydantic v2 out of the box
call = SearchHotelsTool.model_validate_json(
    '{"city": "  Amsterdam  ", "guests": "3", "verified_only": "true", "extra_env": 1}'
)
assert call.city == "Amsterdam"
assert call.guests == 3
assert call.verified_only is True
assert call.model_dump(exclude_unset=True) == {
    "city": "Amsterdam",
    "guests": 3,
    "verified_only": True,
}

# 2. Generate JSON Schema or strict OpenAI / MCP function-calling tool definitions
tool_def = SearchHotelsTool.model_tool_schema()
assert tool_def["type"] == "function"
assert tool_def["function"]["parameters"]["required"] == ["city"]

# 3. 1:1 Pydantic v2 error codes and nested loc tuples (subclasses maat.Invalid and ValueError)
try:
    TypeAdapter(SearchHotelsTool).validate_python({"city": "A", "guests": 0})
except ValidationError as exc:
    assert [(e["type"], e["loc"]) for e in exc.errors()] == [
        ("string_too_short", ("city",)),
        ("greater_than", ("guests",)),
    ]
```

---

## 8. Extending Maat with Custom Validation Types (`maat.types`)

Register custom validation functions in `maat.types` to support domain-specific types (such as ISO datetimes, strict booleans, money types, or custom business rules; see [`tests/test_extend_types.py`](https://github.com/Attumm/Maat/blob/main/tests/test_extend_types.py) and [`tests/tests.py`](https://github.com/Attumm/Maat/blob/main/tests/tests.py)).

Any keyword parameters accepted by your validator function (such as `formats` below) automatically become valid schema keys in **both** dictionary `counter_dict` schemas and `ClassAdaptor` plain classes.

```python
from datetime import datetime
from maat import ClassAdaptor, Invalid, types, validate


def datetime_parse(val, key=None, formats="%Y-%m-%dT%H:%M:%S.%f", *args, **kwargs):
    """Parse datetime string 'val' using 'formats' and return a datetime object."""
    try:
        return datetime.strptime(val, formats)
    except Exception:
        raise Invalid(f'key: "{key}" contains invalid item "{type(val).__name__}": unable to convert from type')


def strict_bool(val, key=None, *args, **kwargs):
    if not isinstance(val, bool):
        raise Invalid(f'key: "{key}" contains invalid item "{val}": not a bool')
    return val


orig_datetime = types["datetime"]
orig_bool = types["bool"]
types["custom_datetime"] = datetime_parse
types["datetime"] = datetime_parse
types["bool"] = strict_bool

# 1. Use custom types in dictionary counter_dict schemas
dict_schema = {
    "created": {"type": "custom_datetime"},
    "release_date": {"type": "custom_datetime", "formats": "%Y-%m-%d"},
    "published": {"type": "bool"},
}

validated = validate(
    {
        "created": "2022-01-28T15:01:46.0000",
        "release_date": "2026-12-25",
        "published": True,
    },
    dict_schema,
)
assert validated == {
    "created": datetime(2022, 1, 28, 15, 1, 46),
    "release_date": datetime(2026, 12, 25, 0, 0),
    "published": True,
}


# 2. Use custom types in plain Python classes (by Python type or registered string name)
class ReleaseEvent:
    title: str = {"min_length": 1}
    published: bool = True
    created: datetime
    release_date: "custom_datetime" = {"formats": "%Y-%m-%d"}


event_adaptor = ClassAdaptor(ReleaseEvent)
event = event_adaptor.to_instance({
    "title": "Maat 3",
    "created": "2022-01-28T15:01:46.0000",
    "release_date": "2026-12-25",
})
assert event.published is True
assert event.created == datetime(2022, 1, 28, 15, 1, 46)
assert event.release_date == datetime(2026, 12, 25, 0, 0)

types.pop("custom_datetime", None)
types["datetime"] = orig_datetime
types["bool"] = orig_bool
```

---

## 9. Secure Validation on Encrypted Data

Maat supports validating encrypted data **without keeping plaintext in the resulting payload**. By pairing `pre_transform` (decrypt) with `transform` (re-encrypt), Maat decrypts each field momentarily during validation, enforces all validation rules, and immediately re-encrypts valid values, helping maintain data privacy and regulatory compliance (e.g., GDPR).

```python
import base64
import os
from Crypto.Cipher import AES
import maat
from maat import ClassAdaptor, Invalid


def encode(msg_text):
    """Encrypt plaintext with AES-GCM and return base64 string."""
    secret_key = base64.b64decode(os.environ["secret"])
    cipher = AES.new(secret_key, AES.MODE_GCM, nonce=os.urandom(12))
    ciphertext, tag = cipher.encrypt_and_digest(msg_text.encode("utf-8"))
    return base64.b64encode(cipher.nonce + tag + ciphertext).decode("utf-8")


def decode(encoded):
    """Verify and decrypt base64 AES-GCM ciphertext."""
    secret_key = base64.b64decode(os.environ["secret"])
    raw = base64.b64decode(encoded)
    cipher = AES.new(secret_key, AES.MODE_GCM, nonce=raw[:12])
    return cipher.decrypt_and_verify(raw[28:], raw[12:28]).decode("utf-8")


os.environ["secret"] = base64.b64encode(os.urandom(32)).decode("utf-8")
maat.registered_transformation["encode"] = encode
maat.registered_transformation["decode"] = decode

# 1. Validate incoming plaintext and encrypt on output
ingest_schema = {
    "name": {"type": "str", "regex": "John Doe", "transform": "encode"},
    "address": {"type": "str", "regex": "John Doe Street", "transform": "encode"},
}

encrypted_record = maat.scale(
    {"name": "John Doe", "address": "John Doe Street"},
    ingest_schema,
)
assert encrypted_record["name"] != "John Doe"
assert decode(encrypted_record["name"]) == "John Doe"
assert decode(encrypted_record["address"]) == "John Doe Street"

# 2. Decrypt -> validate -> re-encrypt already-encrypted records via maat.scale()
encrypted_validation_schema = {
    "name": {
        "type": "str",
        "regex": "John Doe",
        "pre_transform": "decode",
        "transform": "encode",
    },
    "address": {
        "type": "str",
        "regex": "John Doe Street",
        "pre_transform": "decode",
        "transform": "encode",
    },
}

revalidated_record = maat.scale(encrypted_record, encrypted_validation_schema)
assert revalidated_record != encrypted_record
assert decode(revalidated_record["name"]) == "John Doe"
assert decode(revalidated_record["address"]) == "John Doe Street"


# 3. Same decrypt -> validate -> re-encrypt workflow with ClassAdaptor
class EncryptedCustomer:
    name: str = {"regex": "John Doe", "pre_transform": "decode", "transform": "encode"}
    address: str = {"regex": "John Doe Street", "pre_transform": "decode", "transform": "encode"}


customer_adaptor = ClassAdaptor(EncryptedCustomer)
customer = customer_adaptor.to_instance(encrypted_record)
assert customer.name != encrypted_record["name"]
assert decode(customer.name) == "John Doe"
assert decode(customer.address) == "John Doe Street"

# Invalid underlying plaintext inside ciphertext still fails validation before re-encrypting
strict_jane_schema = {
    **encrypted_validation_schema,
    "name": {
        "type": "str",
        "regex": "Jane",
        "pre_transform": "decode",
        "transform": "encode",
    },
}
try:
    maat.scale(encrypted_record, strict_jane_schema)
except Invalid as exc:
    assert str(exc) == 'key: "name" contains invalid item "John Doe": does not adhere to regex rules Jane'
```

---

## License

This project is licensed under the MIT License. See the [LICENSE](https://github.com/Attumm/Maat/blob/main/LICENSE) file for details.

## Note

This project is being used in production by multiple companies.

## Benchmark

Benchmark open-sourced from [Pydantic](https://github.com/pydantic/pydantic/tree/7f90b2f342ba338957bb8dfff3ead760edcdd9bf/benchmarks). Run on Apple M4 with Python 3.12:

Package | Version | Relative Performance | Mean validation time
--- | --- | --- | ---
pydantic2 | `2.14.4` |  | 4.0μs
maat | `3.2.0` | 1.2x slower | 5.0μs
maat (classes) | `3.2.0` | 1.4x slower | 5.5μs
maat (pydantic) | `3.2.0` | 3.5x slower | 14.0μs
valideer | `0.4.2` | 4.0x slower | 16.2μs
attrs + cattrs | `26.1.0` | 4.5x slower | 18.3μs
pydantic | `1.10.27` | 5.3x slower | 21.3μs
marshmallow | `4.4.0` | 8.8x slower | 35.4μs
voluptuous | `0.16.0` | 11.0x slower | 44.3μs
trafaret | `2.1.1` | 11.5x slower | 46.2μs
schematics | `2.1.1` | 46.3x slower | 186.7μs
django-rest-framework | `3.18.3` | 46.4x slower | 187.1μs
cerberus | `1.3.8` | 97.2x slower | 391.8μs

### Startup Cost and One-Shot Process Benchmark

End-to-end fresh OS process startup cost (`Startup`: module import and one-time schema compilation), single-pass validation time (`Validate`), hardware CPU instructions retired, kernel syscalls (`unix+mach`), and peak physical memory footprint from [`benchmarks/startup_cost.py`](https://github.com/Attumm/Maat/blob/main/benchmarks/startup_cost.py) on Apple M4:

#### Python 3.12

Size | Validator | Total Wall (ms) | Startup (ms) | Validate (ms) | Instructions (M) | Syscalls (unix+mach) | Peak Mem (MiB)
--- | --- | --- | --- | --- | --- | --- | ---
`1KB` | `maat_dict` | 60.1 ms | 2.6 ms | 0.02 ms | 323.6 M | 2,454 (2070+384) | 18.8 MiB
`1KB` | `maat_class` | 75.0 ms | 12.6 ms | 0.02 ms | 401.0 M | 2,703 (2302+401) | 21.5 MiB
`1KB` | `maat_pydantic` | 67.3 ms | 13.8 ms | 0.22 ms | 424.2 M | 2,849 (2447+402) | 21.9 MiB
`1KB` | `pydantic_v2` | 120.9 ms | 64.6 ms | 0.04 ms | 854.1 M | 4,519 (4035+484) | 33.2 MiB
`100KB` | `maat_dict` | 51.7 ms | 2.3 ms | 0.30 ms | 332.6 M | 2,451 (2070+381) | 19.3 MiB
`100KB` | `maat_class` | 59.9 ms | 10.2 ms | 0.27 ms | 394.8 M | 2,683 (2302+381) | 21.0 MiB
`100KB` | `maat_pydantic` | 61.8 ms | 13.0 ms | 0.50 ms | 418.0 M | 2,833 (2447+386) | 22.0 MiB
`100KB` | `pydantic_v2` | 111.8 ms | 59.5 ms | 0.20 ms | 840.5 M | 4,516 (4035+481) | 33.6 MiB
`1MB` | `maat_dict` | 52.5 ms | 2.0 ms | 2.94 ms | 398.9 M | 2,447 (2071+376) | 22.4 MiB
`1MB` | `maat_class` | 59.8 ms | 9.5 ms | 2.41 ms | 462.3 M | 2,688 (2303+385) | 24.7 MiB
`1MB` | `maat_pydantic` | 67.2 ms | 12.7 ms | 3.51 ms | 492.7 M | 2,832 (2448+384) | 25.7 MiB
`1MB` | `pydantic_v2` | 114.8 ms | 58.5 ms | 1.43 ms | 885.6 M | 4,515 (4037+478) | 37.8 MiB

#### PyPy 3.11 (PyPy 7.3.19)

Size | Validator | Total Wall (ms) | Startup (ms) | Validate (ms) | Instructions (M) | Syscalls (unix+mach) | Peak Mem (MiB)
--- | --- | --- | --- | --- | --- | --- | ---
`1KB` | `maat_dict` | 123.9 ms | 2.3 ms | 0.04 ms | 611.2 M | 2,734 (2520+214) | 44.5 MiB
`1KB` | `maat_class` | 127.9 ms | 13.3 ms | 0.04 ms | 704.2 M | 2,971 (2756+212) | 48.0 MiB
`1KB` | `maat_pydantic` | 135.2 ms | 21.9 ms | 0.83 ms | 765.9 M | 3,153 (2943+210) | 49.0 MiB
`1KB` | `pydantic_v2` | 309.9 ms | 202.7 ms | 0.18 ms | 1,459.4 M | 4,920 (4688+232) | 61.9 MiB
`100KB` | `maat_dict` | 104.7 ms | 2.6 ms | 1.20 ms | 629.5 M | 2,734 (2520+214) | 45.0 MiB
`100KB` | `maat_class` | 117.5 ms | 16.2 ms | 1.18 ms | 723.4 M | 2,972 (2756+216) | 48.3 MiB
`100KB` | `maat_pydantic` | 111.7 ms | 25.2 ms | 1.77 ms | 785.4 M | 3,158 (2943+215) | 49.3 MiB
`100KB` | `pydantic_v2` | 213.1 ms | 129.5 ms | 1.88 ms | 1,478.2 M | 4,917 (4688+229) | 62.0 MiB
`1MB` | `maat_dict` | 93.4 ms | 2.4 ms | 14.09 ms | 806.6 M | 2,729 (2520+209) | 49.8 MiB
`1MB` | `maat_class` | 95.7 ms | 12.6 ms | 13.33 ms | 888.9 M | 2,960 (2756+204) | 51.6 MiB
`1MB` | `maat_pydantic` | 107.1 ms | 19.0 ms | 16.80 ms | 993.7 M | 3,159 (2943+216) | 54.3 MiB
`1MB` | `pydantic_v2` | 192.0 ms | 103.9 ms | 12.49 ms | 1,645.2 M | 4,916 (4688+227) | 69.3 MiB
