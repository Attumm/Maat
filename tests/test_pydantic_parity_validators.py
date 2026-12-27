"""Regression tests for defects found while reviewing PR #33 (validators and errors).

Every test asserts the behaviour of real pydantic v2; none of them branches on
which implementation is under test. Against the Maat pydantic adapter they pin
open defects, so they are expected to fail until the adapter is fixed.

Run against the Maat adapter (default):

    python -m unittest tests.test_pydantic_parity_validators

Run against real pydantic to check the expectations themselves:

    MAAT_TEST_WITH_REAL_PYDANTIC=1 python -m unittest tests.test_pydantic_parity_validators

The FastAPI tests are skipped when fastapi, httpx or pydantic is not installed
(FastAPI itself needs pydantic even when a Maat model is plugged into the app).
"""

import importlib
import importlib.util
import os
import sys
from typing import Dict, List, Union
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../')))

os.environ.setdefault('PYDANTIC_ERRORS_INCLUDE_URL', '0')

USING_REAL_PYDANTIC = os.environ.get('MAAT_TEST_WITH_REAL_PYDANTIC') == '1'

if USING_REAL_PYDANTIC:  # pragma: no cover
    from pydantic import (  # type: ignore[no-redef]
        BaseModel,
        ConfigDict,
        Field,
        TypeAdapter,
        ValidationError,
        field_validator,
        model_validator,
    )
    PYDANTIC_MODULE = 'pydantic'
else:
    from maat import (
        BaseModel,
        ConfigDict,
        Field,
        TypeAdapter,
        ValidationError,
        field_validator,
        model_validator,
    )
    PYDANTIC_MODULE = 'maat.adaptors.pydantic'


def _has_module(name):
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


HAS_FASTAPI = all(_has_module(name) for name in ('fastapi', 'httpx', 'pydantic'))
FASTAPI_SKIP_REASON = 'fastapi, httpx and pydantic are required for the FastAPI tests'


def _type_locs(exc):
    """Return the (type, loc) pairs of a ValidationError, in reported order."""
    return [(err['type'], tuple(err['loc'])) for err in exc.errors()]


def _detail_type_locs(response):
    """Return the (type, loc) pairs of a FastAPI 422 response body."""
    return [(err['type'], tuple(err['loc'])) for err in response.json()['detail']]


class NestedAfterValidatorTests(unittest.TestCase):
    """A failing mode='after' validator on a nested model must surface an error."""

    def _models(self):
        class Sub(BaseModel):
            a: int
            b: int

            @model_validator(mode='after')
            def check(self):
                if self.a > self.b:
                    raise ValueError('a>b')
                return self

        class Outer(BaseModel):
            s: Sub

        return Sub, Outer

    def test_nested_after_validator_failure_reports_value_error(self):
        """Nested after-validator failure gives 0 errors (pydantic.py:769, _collect_errors)."""
        _, Outer = self._models()
        with self.assertRaises(ValidationError) as ctx:
            Outer(s={'a': 2, 'b': 1})
        self.assertEqual(_type_locs(ctx.exception), [('value_error', ('s',))])
        self.assertEqual(ctx.exception.error_count(), 1)

    def test_nested_after_validator_failure_message_names_the_error(self):
        """Nested after-validator failure renders '0 validation errors' (pydantic.py:769)."""
        _, Outer = self._models()
        with self.assertRaises(ValidationError) as ctx:
            Outer(s={'a': 2, 'b': 1})
        text = str(ctx.exception)
        self.assertTrue(text.startswith('1 validation error for Outer'), text)
        self.assertIn('Value error, a>b', text)

    @unittest.skipUnless(HAS_FASTAPI, FASTAPI_SKIP_REASON)
    def test_fastapi_rejects_body_with_nested_after_validator_failure(self):
        """FastAPI answers 200 for a body failing a nested after-validator (pydantic.py:769)."""
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        class Item(BaseModel):
            name: str = Field(min_length=2)
            qty: int = Field(gt=0)

        class Order(BaseModel):
            items: List[Item]
            note: str = ''

            @model_validator(mode='after')
            def check_note(self):
                if self.note == 'bad':
                    raise ValueError('bad note')
                return self

        class Wrap(BaseModel):
            order: Order

        app = FastAPI()

        @app.post('/wrap')
        def wrap(w: Wrap):
            return {'ok': True}

        body = {'order': {'items': [{'name': 'ab', 'qty': 1}], 'note': 'bad'}}
        response = TestClient(app).post('/wrap', json=body)
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(_detail_type_locs(response), [('value_error', ('body', 'order'))])


class ValidatorModeTests(unittest.TestCase):
    """Every documented validator mode must actually be dispatched."""

    def test_field_validator_wildcard_runs_on_every_field(self):
        """field_validator('*') is stored as a literal field name (pydantic.py:343)."""
        class Model(BaseModel):
            x: int
            y: int

            @field_validator('*')
            @classmethod
            def inc(cls, v):
                return v + 1

        m = Model(x=1, y=2)
        self.assertEqual((m.x, m.y), (2, 3))

    def test_field_validator_wrap_mode_runs(self):
        """field_validator(mode='wrap') is collected but never called (pydantic.py:268)."""
        class Model(BaseModel):
            x: int

            @field_validator('x', mode='wrap')
            @classmethod
            def wrap(cls, v, handler):
                return handler(v) * 10

        self.assertEqual(Model(x='1').x, 10)

    def test_field_validator_wrap_mode_can_recover_from_inner_error(self):
        """A wrap validator cannot intercept the inner validation error (pydantic.py:268)."""
        class Model(BaseModel):
            x: int

            @field_validator('x', mode='wrap')
            @classmethod
            def wrap(cls, v, handler):
                try:
                    return handler(v)
                except ValidationError:
                    return -1

        self.assertEqual(Model(x='not a number').x, -1)

    def test_field_validator_plain_mode_replaces_type_validation(self):
        """field_validator(mode='plain') is collected but never called (pydantic.py:268)."""
        class Model(BaseModel):
            x: int

            @field_validator('x', mode='plain')
            @classmethod
            def plain(cls, v):
                return 'plain:%r' % (v,)

        self.assertEqual(Model(x='zz').x, "plain:'zz'")

    def test_model_validator_wrap_mode_runs(self):
        """model_validator(mode='wrap') is run as 'after' and raises TypeError (pydantic.py:348)."""
        class Model(BaseModel):
            x: int

            @model_validator(mode='wrap')
            @classmethod
            def wrap(cls, data, handler):
                data = dict(data)
                data['x'] = data['x'] + 1
                return handler(data)

        self.assertEqual(Model(x=1).x, 2)


class ValidationInfoTests(unittest.TestCase):
    """The info argument of validators must match pydantic's ValidationInfo."""

    def _password_model(self):
        class Account(BaseModel):
            pw: str
            pw2: str

            @field_validator('pw2')
            @classmethod
            def check(cls, v, info):
                if v != info.data['pw']:
                    raise ValueError('mismatch')
                return v

        return Account

    def test_info_data_holds_previously_validated_fields(self):
        """_ValidationInfo has no .data, so valid input raises AttributeError (pydantic.py:42)."""
        Account = self._password_model()
        self.assertEqual(Account(pw='a', pw2='a').pw2, 'a')

    def test_info_data_cross_field_mismatch_is_a_validation_error(self):
        """info.data mismatch raises AttributeError, not ValidationError (pydantic.py:42)."""
        Account = self._password_model()
        with self.assertRaises(ValidationError) as ctx:
            Account(pw='a', pw2='b')
        self.assertEqual(_type_locs(ctx.exception), [('value_error', ('pw2',))])

    def test_validation_info_is_importable(self):
        """ValidationInfo is not exported by the adapter module (pydantic.py:42)."""
        module = importlib.import_module(PYDANTIC_MODULE)
        self.assertTrue(hasattr(module, 'ValidationInfo'))
        info_type = module.ValidationInfo

        class Model(BaseModel):
            x: int

            @field_validator('x')
            @classmethod
            def check(cls, v, info: info_type):
                return v

        self.assertEqual(Model(x=1).x, 1)

    def test_model_validate_accepts_context(self):
        """model_validate() takes no context= keyword (pydantic.py:457)."""
        class Model(BaseModel):
            x: int

            @field_validator('x')
            @classmethod
            def add(cls, v, info):
                return v + (info.context or {}).get('add', 0)

        self.assertEqual(Model.model_validate({'x': 1}, context={'add': 5}).x, 6)

    def test_model_validate_json_accepts_context(self):
        """model_validate_json() takes no context= keyword (pydantic.py:1014)."""
        class Model(BaseModel):
            x: int

            @field_validator('x')
            @classmethod
            def add(cls, v, info):
                return v + (info.context or {}).get('add', 0)

        self.assertEqual(Model.model_validate_json('{"x": 1}', context={'add': 5}).x, 6)

    def test_type_adapter_validate_python_accepts_context(self):
        """TypeAdapter.validate_python() takes no context= keyword (pydantic.py:457)."""
        class Model(BaseModel):
            x: int

            @field_validator('x')
            @classmethod
            def add(cls, v, info):
                return v + (info.context or {}).get('add', 0)

        adapter = TypeAdapter(Model)
        self.assertEqual(adapter.validate_python({'x': 1}, context={'add': 5}).x, 6)


class BeforeValidatorAliasTests(unittest.TestCase):
    """mode='before' validators must run for fields populated through an alias."""

    def test_before_validator_runs_for_field_with_alias(self):
        """Before-validator skipped when input key is the alias (pydantic.py:694)."""
        class Model(BaseModel):
            x: int = Field(alias='X')

            @field_validator('x', mode='before')
            @classmethod
            def double(cls, v):
                return int(v) * 2 if isinstance(v, str) else v

        self.assertEqual(Model(X='3').x, 6)

    def test_before_validator_runs_for_field_with_alias_generator(self):
        """Before-validator skipped when alias_generator renames the key (pydantic.py:694)."""
        class Model(BaseModel):
            model_config = ConfigDict(alias_generator=lambda name: name.upper())
            x: int

            @field_validator('x', mode='before')
            @classmethod
            def double(cls, v):
                return int(v) * 2 if isinstance(v, str) else v

        self.assertEqual(Model(X='3').x, 6)

    def test_before_validator_can_reject_aliased_field(self):
        """Before-validator rejection is skipped for an aliased field (pydantic.py:694)."""
        class Model(BaseModel):
            x: int = Field(alias='X')

            @field_validator('x', mode='before')
            @classmethod
            def reject_strings(cls, v):
                if isinstance(v, str):
                    raise ValueError('no strings')
                return v

        with self.assertRaises(ValidationError) as ctx:
            Model(X='3')
        self.assertEqual(_type_locs(ctx.exception), [('value_error', ('X',))])


class ValidatorInheritanceAndDefaultTests(unittest.TestCase):
    """Overriding replaces a parent validator; defaults are not validated."""

    def test_subclass_validator_with_same_name_replaces_parent_validator(self):
        """Overridden parent validator still runs, MRO dedup is by identity (pydantic.py:326)."""
        class Parent(BaseModel):
            x: int

            @field_validator('x')
            @classmethod
            def check(cls, v):
                return v + 1

        class Child(Parent):
            @field_validator('x')
            @classmethod
            def check(cls, v):
                return v + 100

        self.assertEqual(Child(x=1).x, 101)

    def test_after_validator_does_not_run_on_default_value(self):
        """After-validators run on injected defaults (pydantic.py:704)."""
        class Model(BaseModel):
            x: int = 5

            @field_validator('x')
            @classmethod
            def check(cls, v):
                return v + 1

        self.assertEqual(Model().x, 5)

    def test_rejecting_after_validator_does_not_run_on_default_value(self):
        """A sentinel default is rejected by the field's after-validator (pydantic.py:704)."""
        class Model(BaseModel):
            x: int = -1

            @field_validator('x')
            @classmethod
            def check(cls, v):
                if v < 0:
                    raise ValueError('negative')
                return v

        self.assertEqual(Model().x, -1)


class ContainerErrorCollectionTests(unittest.TestCase):
    """All errors inside containers must be reported, each with its full loc."""

    def _sub(self):
        class Sub(BaseModel):
            a: int
            b: int

        return Sub

    def test_all_errors_reported_for_models_in_list_field(self):
        """Only the first error of List[Model] items is kept (pydantic.py:899)."""
        Sub = self._sub()

        class Model(BaseModel):
            items: List[Sub]

        with self.assertRaises(ValidationError) as ctx:
            Model(items=[{'a': 'x'}, {'a': 1, 'b': 'y'}])
        self.assertEqual(_type_locs(ctx.exception), [
            ('int_parsing', ('items', 0, 'a')),
            ('missing', ('items', 0, 'b')),
            ('int_parsing', ('items', 1, 'b')),
        ])

    def test_all_errors_reported_for_models_in_dict_field(self):
        """Only the first error of Dict[str, Model] values is kept (pydantic.py:899)."""
        Sub = self._sub()

        class Model(BaseModel):
            d: Dict[str, Sub]

        with self.assertRaises(ValidationError) as ctx:
            Model(d={'k': {'a': 'q', 'b': 'z'}})
        self.assertEqual(_type_locs(ctx.exception), [
            ('int_parsing', ('d', 'k', 'a')),
            ('int_parsing', ('d', 'k', 'b')),
        ])

    def test_all_errors_reported_for_scalar_list_field(self):
        """Only the first bad element of a List[int] field is reported (pydantic.py:899)."""
        class Model(BaseModel):
            xs: List[int]

        with self.assertRaises(ValidationError) as ctx:
            Model(xs=[1, 'a', 'b'])
        self.assertEqual(_type_locs(ctx.exception), [
            ('int_parsing', ('xs', 1)),
            ('int_parsing', ('xs', 2)),
        ])

    def test_all_errors_reported_for_scalar_dict_field(self):
        """Only the first bad value of a Dict[str, int] field is reported (pydantic.py:899)."""
        class Model(BaseModel):
            d: Dict[str, int]

        with self.assertRaises(ValidationError) as ctx:
            Model(d={'k1': 'a', 'k2': 'b'})
        self.assertEqual(_type_locs(ctx.exception), [
            ('int_parsing', ('d', 'k1')),
            ('int_parsing', ('d', 'k2')),
        ])

    def test_all_errors_reported_for_type_adapter_list_of_int(self):
        """TypeAdapter(List[int]) reports only the first bad element (pydantic.py:460)."""
        with self.assertRaises(ValidationError) as ctx:
            TypeAdapter(List[int]).validate_python([1, 'a', 'b'])
        self.assertEqual(_type_locs(ctx.exception), [
            ('int_parsing', (1,)),
            ('int_parsing', (2,)),
        ])

    def test_all_errors_reported_for_type_adapter_list_of_models(self):
        """TypeAdapter(List[Model]) reports only the first nested error (pydantic.py:460)."""
        Sub = self._sub()
        with self.assertRaises(ValidationError) as ctx:
            TypeAdapter(List[Sub]).validate_python([{'a': 'x'}, {'a': 1, 'b': 'y'}])
        self.assertEqual(_type_locs(ctx.exception), [
            ('int_parsing', (0, 'a')),
            ('missing', (0, 'b')),
            ('int_parsing', (1, 'b')),
        ])

    def test_type_adapter_union_failure_reports_one_error_per_member(self):
        """Union failure is one error with loc () instead of one per member (pydantic.py:460)."""
        with self.assertRaises(ValidationError) as ctx:
            TypeAdapter(Union[int, Dict[str, int]]).validate_python([1])
        self.assertEqual(_type_locs(ctx.exception), [
            ('int_type', ('int',)),
            ('dict_type', ('dict[str,int]',)),
        ])

    def test_union_field_failure_reports_one_error_per_member(self):
        """Union field failure loses the member segment of the loc (pydantic.py:899)."""
        class Model(BaseModel):
            v: Union[int, Dict[str, int]]

        with self.assertRaises(ValidationError) as ctx:
            Model(v=[1])
        self.assertEqual(_type_locs(ctx.exception), [
            ('int_type', ('v', 'int')),
            ('dict_type', ('v', 'dict[str,int]')),
        ])

    @unittest.skipUnless(HAS_FASTAPI, FASTAPI_SKIP_REASON)
    def test_fastapi_422_lists_every_error_of_list_items(self):
        """FastAPI 422 body carries one detail entry instead of three (pydantic.py:899)."""
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        class Item(BaseModel):
            name: str = Field(min_length=2)
            qty: int = Field(gt=0)

        class Order(BaseModel):
            items: List[Item]

        app = FastAPI()

        @app.post('/order')
        def order(o: Order):
            return {'ok': True}

        body = {'items': [{'name': 'a', 'qty': 0}, {'name': 'ab'}]}
        response = TestClient(app).post('/order', json=body)
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(_detail_type_locs(response), [
            ('string_too_short', ('body', 'items', 0, 'name')),
            ('greater_than', ('body', 'items', 0, 'qty')),
            ('missing', ('body', 'items', 1, 'qty')),
        ])


if __name__ == '__main__':
    unittest.main()
