"""Regression tests for integration defects found while reviewing PR #33.

PR #33 adds a pydantic-v2 compatible adapter (maat/adaptors/pydantic.py).
Every test in this module asserts the behaviour that real pydantic v2 gives,
so each one fails (or errors) against the adapter until the defect named in
its docstring is fixed.  Areas covered: dataclass detection, FastAPI
serialisation / response_model options / OpenAPI / parameter models,
model_fields_set surviving pickle and copy, JSON schema output and the
first-use thread race on the adapter cache.

Run against the Maat adapter (the tests pin open defects, so they fail)::

    python -m unittest tests.test_pydantic_parity_integration

Run against real pydantic to check the expectations (all must pass)::

    MAAT_TEST_WITH_REAL_PYDANTIC=1 \\
        python -m unittest tests.test_pydantic_parity_integration

The FastAPI tests need fastapi, httpx and pydantic installed in both modes
(FastAPI itself depends on pydantic); they are skipped when those are
missing.  In Maat mode the Maat ``BaseModel`` is what is plugged into the
FastAPI app.
"""

import copy
import dataclasses
from datetime import datetime
import enum
import importlib.util
import json
import os
import pickle
import sys
import threading
from typing import List, Optional, Set
import unittest
import warnings

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../')))

os.environ.setdefault('PYDANTIC_ERRORS_INCLUDE_URL', '0')

USING_REAL_PYDANTIC = os.environ.get('MAAT_TEST_WITH_REAL_PYDANTIC') == '1'

if USING_REAL_PYDANTIC:  # pragma: no cover
    from pydantic import (  # type: ignore[no-redef]
        BaseModel,
        ConfigDict,
        Field,
        model_validator,
    )
else:
    from maat import (
        BaseModel,
        ConfigDict,
        Field,
        model_validator,
    )

try:
    from typing import Literal
except ImportError:  # pragma: no cover
    Literal = None  # type: ignore[assignment]


def _has_module(name):
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):  # pragma: no cover
        return False


HAS_FASTAPI = all(_has_module(n) for n in ('fastapi', 'pydantic', 'httpx'))

needs_fastapi = unittest.skipUnless(
    HAS_FASTAPI,
    'fastapi, httpx and pydantic are required for the FastAPI tests',
)


# Pickle can only round-trip classes it can import by name, so these two
# models live at module level.  The guard keeps a definition failure from
# breaking the import of the whole file; the tests then fail on their own.
try:
    class PickledModel(BaseModel):
        a: int
        b: str = 'x'
except Exception:  # pragma: no cover
    PickledModel = None  # type: ignore[assignment,misc]

try:
    class PickledExtraModel(BaseModel):
        model_config = ConfigDict(extra='allow')
        a: int
except Exception:  # pragma: no cover
    PickledExtraModel = None  # type: ignore[assignment,misc]


class Colour(enum.Enum):
    RED = 'r'


def _item_model():
    class Item(BaseModel):
        name: str
        when: Optional[datetime] = None
        price: float = Field(1.5, alias='itemPrice')

    return Item


def _partial_model():
    class Partial(BaseModel):
        a: int
        b: str = 'x'

    return Partial


def _extra_model():
    class Loose(BaseModel):
        model_config = ConfigDict(extra='allow')
        a: int

    return Loose


def _filter_model():
    class Filt(BaseModel):
        limit: int = Field(10, le=100)
        q: Optional[str] = None

    return Filt


def _fastapi():
    import fastapi

    return fastapi


def _client(app):
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        from fastapi.testclient import TestClient

        return TestClient(app)


def _detail_pairs(response):
    return [(e['type'], e['loc']) for e in response.json()['detail']]


FULL_ITEM = {'name': 'a', 'when': None, 'itemPrice': 1.5}


class TestNotADataclass(unittest.TestCase):
    """A BaseModel must not look like a stdlib dataclass."""

    def test_is_dataclass_false_for_model_class(self):
        """Empty __dataclass_fields__ set on every model (pydantic.py:1527)."""
        Item = _item_model()
        self.assertFalse(dataclasses.is_dataclass(Item))

    def test_is_dataclass_false_for_model_instance(self):
        """Instances report is_dataclass() True (pydantic.py:1527)."""
        Item = _item_model()
        self.assertFalse(dataclasses.is_dataclass(Item(name='a')))

    def test_asdict_rejects_model_instance(self):
        """dataclasses.asdict() returns {} instead of raising (pydantic.py:1527)."""
        Item = _item_model()
        with self.assertRaises(TypeError):
            dataclasses.asdict(Item(name='a'))

    @needs_fastapi
    def test_jsonable_encoder_keeps_fields(self):
        """jsonable_encoder() encodes a model as {} (pydantic.py:1527)."""
        from fastapi.encoders import jsonable_encoder

        Item = _item_model()
        self.assertEqual(jsonable_encoder(Item(name='a')), FULL_ITEM)

    @needs_fastapi
    def test_endpoint_returning_model_without_response_model(self):
        """Un-annotated endpoint returning a model sends {} (pydantic.py:1527)."""
        Item = _item_model()
        app = _fastapi().FastAPI()

        @app.get('/plain')
        def plain():
            return Item(name='a')

        response = _client(app).get('/plain')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), FULL_ITEM)

    @needs_fastapi
    def test_endpoint_returning_model_nested_in_dict(self):
        """Models nested in a dict/list response are sent as {} (pydantic.py:1527)."""
        Item = _item_model()
        app = _fastapi().FastAPI()

        @app.get('/plainlist')
        def plainlist():
            return {'items': [Item(name='a')]}

        response = _client(app).get('/plainlist')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'items': [FULL_ITEM]})

    @needs_fastapi
    def test_endpoint_echoing_embedded_body_model(self):
        """Echoing a Body(embed=True) model sends {} (pydantic.py:1527)."""
        fastapi = _fastapi()
        Item = _item_model()
        app = fastapi.FastAPI()

        @app.post('/embed')
        def embed(item: Item = fastapi.Body(embed=True)):
            return item

        response = _client(app).post(
            '/embed', json={'item': {'name': 'x', 'itemPrice': 2}})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(), {'name': 'x', 'when': None, 'itemPrice': 2.0})


@needs_fastapi
class TestFastAPIResponseModelOptions(unittest.TestCase):
    """response_model_* options must reach the model serializer."""

    def test_response_model_exclude_unset(self):
        """response_model_exclude_unset is ignored (pydantic.py:1458)."""
        Item = _item_model()
        app = _fastapi().FastAPI()

        @app.get('/rm', response_model=Item, response_model_exclude_unset=True)
        def rm():
            return Item(name='a')

        self.assertEqual(_client(app).get('/rm').json(), {'name': 'a'})

    def test_response_model_by_alias_false(self):
        """response_model_by_alias=False is ignored (pydantic.py:1458)."""
        Item = _item_model()
        app = _fastapi().FastAPI()

        @app.get('/rm', response_model=List[Item],
                 response_model_by_alias=False)
        def rm():
            return [Item(name='a')]

        self.assertEqual(
            _client(app).get('/rm').json(),
            [{'name': 'a', 'when': None, 'price': 1.5}])

    def test_response_model_exclude(self):
        """response_model_exclude leaks the excluded field (pydantic.py:1458)."""
        Item = _item_model()
        app = _fastapi().FastAPI()

        @app.get('/rm', response_model=Item, response_model_exclude={'when'})
        def rm():
            return Item(name='a')

        self.assertEqual(
            _client(app).get('/rm').json(), {'name': 'a', 'itemPrice': 1.5})

    def test_response_model_include(self):
        """response_model_include is ignored (pydantic.py:1458)."""
        Item = _item_model()
        app = _fastapi().FastAPI()

        @app.get('/rm', response_model=Item, response_model_include={'name'})
        def rm():
            return Item(name='a')

        self.assertEqual(_client(app).get('/rm').json(), {'name': 'a'})

    def test_response_model_exclude_defaults(self):
        """response_model_exclude_defaults is ignored (pydantic.py:1458)."""
        Item = _item_model()
        app = _fastapi().FastAPI()

        @app.get('/rm', response_model=Item,
                 response_model_exclude_defaults=True)
        def rm():
            return Item(name='a')

        self.assertEqual(_client(app).get('/rm').json(), {'name': 'a'})

    def test_response_model_exclude_none(self):
        """response_model_exclude_none is ignored (pydantic.py:1458)."""
        Item = _item_model()
        app = _fastapi().FastAPI()

        @app.get('/rm', response_model=Item,
                 response_model_exclude_none=True)
        def rm():
            return Item(name='a')

        self.assertEqual(
            _client(app).get('/rm').json(), {'name': 'a', 'itemPrice': 1.5})


class TestFieldsSetSurvivesCloning(unittest.TestCase):
    """model_fields_set / extras must travel with pickled or copied models."""

    def test_fields_set_after_pickle_round_trip(self):
        """Fields-set keyed by id() is lost on pickle (pydantic.py:57)."""
        self.assertIsNotNone(PickledModel, 'model definition failed')
        clone = pickle.loads(pickle.dumps(PickledModel(a=1)))
        self.assertEqual(clone.model_fields_set, {'a'})

    def test_exclude_unset_after_pickle_round_trip(self):
        """exclude_unset dumps defaults after pickle (pydantic.py:57)."""
        self.assertIsNotNone(PickledModel, 'model definition failed')
        clone = pickle.loads(pickle.dumps(PickledModel(a=1)))
        self.assertEqual(clone.model_dump(exclude_unset=True), {'a': 1})

    def test_fields_set_after_copy_copy(self):
        """Fields-set keyed by id() is lost on copy.copy (pydantic.py:57)."""
        Partial = _partial_model()
        self.assertEqual(copy.copy(Partial(a=1)).model_fields_set, {'a'})

    def test_fields_set_after_copy_deepcopy(self):
        """Fields-set keyed by id() is lost on copy.deepcopy (pydantic.py:57)."""
        Partial = _partial_model()
        self.assertEqual(copy.deepcopy(Partial(a=1)).model_fields_set, {'a'})

    def test_exclude_unset_after_copy_deepcopy(self):
        """exclude_unset dumps defaults after deepcopy (pydantic.py:57)."""
        Partial = _partial_model()
        clone = copy.deepcopy(Partial(a=1))
        self.assertEqual(clone.model_dump(exclude_unset=True), {'a': 1})

    def test_extra_data_after_pickle_round_trip(self):
        """extra='allow' data keyed by id() is lost on pickle (pydantic.py:57)."""
        self.assertIsNotNone(PickledExtraModel, 'model definition failed')
        clone = pickle.loads(pickle.dumps(PickledExtraModel(a=1, z=2)))
        self.assertEqual(clone.model_extra, {'z': 2})
        self.assertEqual(clone.model_dump(), {'a': 1, 'z': 2})

    def test_extra_data_after_copy_copy(self):
        """extra='allow' data keyed by id() is lost on copy.copy (pydantic.py:57)."""
        Loose = _extra_model()
        clone = copy.copy(Loose(a=1, z=2))
        self.assertEqual(clone.model_extra, {'z': 2})

    def test_extra_data_after_copy_deepcopy(self):
        """extra='allow' data is lost on copy.deepcopy (pydantic.py:57)."""
        Loose = _extra_model()
        clone = copy.deepcopy(Loose(a=1, z=2))
        self.assertEqual(clone.model_extra, {'z': 2})
        self.assertEqual(clone.model_dump(), {'a': 1, 'z': 2})


class TestJsonSchema(unittest.TestCase):
    """model_json_schema() must match pydantic's shape and be JSON-safe."""

    def test_nested_model_uses_defs_and_ref(self):
        """Nested models are inlined, no $defs/$ref (pydantic.py:1173)."""
        class Sub(BaseModel):
            a: int = 1

        class Outer(BaseModel):
            sub: Sub

        schema = Outer.model_json_schema()
        self.assertIn('Sub', schema.get('$defs', {}))
        self.assertEqual(schema['properties']['sub'], {'$ref': '#/$defs/Sub'})

    def test_enum_uses_defs_and_ref(self):
        """Enums are inlined instead of $defs/$ref (pydantic.py:1173)."""
        class HasEnum(BaseModel):
            colours: List[Colour]

        schema = HasEnum.model_json_schema()
        self.assertIn('Colour', schema.get('$defs', {}))
        self.assertEqual(
            schema['properties']['colours']['items'],
            {'$ref': '#/$defs/Colour'})

    def test_set_default_is_emitted_as_json_array(self):
        """A set default is copied into the schema as a set (pydantic.py:1173)."""
        class Tagged(BaseModel):
            tags: Set[str] = set()

        schema = Tagged.model_json_schema()
        self.assertEqual(schema['properties']['tags']['default'], [])
        self.assertIsInstance(schema['properties']['tags']['default'], list)

    def test_model_default_is_emitted_as_json_object(self):
        """A model-instance default is copied in unconverted (pydantic.py:1173)."""
        class Sub(BaseModel):
            a: int = 1

        class Outer(BaseModel):
            sub: Sub = Sub()

        schema = Outer.model_json_schema()
        self.assertEqual(schema['properties']['sub']['default'], {'a': 1})
        self.assertIsInstance(schema['properties']['sub']['default'], dict)

    def test_schema_with_set_default_is_json_serialisable(self):
        """json.dumps(schema) raises TypeError for a set default (pydantic.py:1173)."""
        class Tagged(BaseModel):
            tags: Set[str] = set()

        dumped = json.dumps(Tagged.model_json_schema())
        self.assertIn('"tags"', dumped)

    def test_schema_with_model_default_is_json_serialisable(self):
        """json.dumps(schema) fails for a model default (pydantic.py:1173)."""
        class Sub(BaseModel):
            a: int = 1

        class Outer(BaseModel):
            sub: Sub = Sub()

        dumped = json.dumps(Outer.model_json_schema())
        self.assertIn('"sub"', dumped)

    @unittest.skipIf(
        USING_REAL_PYDANTIC, 'model_tool_schema is a Maat-only extension')
    def test_model_tool_schema_is_json_serialisable(self):
        """model_tool_schema() holds raw Python defaults (pydantic.py:1173)."""
        class Sub(BaseModel):
            a: int = 1

        class Tool(BaseModel):
            sub: Sub = Sub()
            tags: Set[str] = set()

        dumped = json.dumps(Tool.model_tool_schema())
        self.assertIn('"tags"', dumped)

    def test_properties_carry_a_title(self):
        """Per-property 'title' is missing from the schema (pydantic.py:1173)."""
        class Titled(BaseModel):
            count: int

        schema = Titled.model_json_schema()
        self.assertEqual(schema['properties']['count'].get('title'), 'Count')

    @unittest.skipIf(Literal is None, 'typing.Literal is unavailable')
    def test_single_value_literal_is_const(self):
        """Literal['x'] is emitted as enum, not const (pydantic.py:1173)."""
        class Lit(BaseModel):
            kind: Literal['x']

        prop = Lit.model_json_schema()['properties']['kind']
        self.assertEqual(prop.get('const'), 'x')
        self.assertNotIn('enum', prop)


@needs_fastapi
class TestFastAPIOpenAPI(unittest.TestCase):
    """Models must be registered under OpenAPI components.schemas."""

    def _spec(self):
        class Item(BaseModel):
            name: str = Field(min_length=2)
            qty: int = Field(default=1, ge=1)

        app = _fastapi().FastAPI()

        @app.post('/items', response_model=Item)
        def create(item: Item):
            return item

        @app.get('/items', response_model=List[Item])
        def listing():
            return []

        return app.openapi()

    def test_model_listed_in_components(self):
        """components.schemas has no entry for the model (pydantic.py:1525)."""
        self.assertIn('Item', self._spec()['components']['schemas'])

    def test_request_body_is_a_component_ref(self):
        """Request body schema is inlined, not a $ref (pydantic.py:1525)."""
        post = self._spec()['paths']['/items']['post']
        schema = post['requestBody']['content']['application/json']['schema']
        self.assertEqual(schema, {'$ref': '#/components/schemas/Item'})

    def test_response_is_a_component_ref(self):
        """Response schema is inlined and titled 'Response ...' (pydantic.py:1525)."""
        post = self._spec()['paths']['/items']['post']
        schema = post['responses']['200']['content']['application/json'][
            'schema']
        self.assertEqual(schema, {'$ref': '#/components/schemas/Item'})

    def test_list_response_items_are_a_component_ref(self):
        """List[Model] response items are inlined, not a $ref (pydantic.py:1525)."""
        get = self._spec()['paths']['/items']['get']
        schema = get['responses']['200']['content']['application/json'][
            'schema']
        self.assertEqual(
            schema.get('items'), {'$ref': '#/components/schemas/Item'})


@needs_fastapi
class TestFastAPIParameterModels(unittest.TestCase):
    """A BaseModel must be usable as a Query()/Header()/Cookie() model."""

    def test_query_model_route_can_be_declared(self):
        """Declaring `f: Model = Query()` raises AssertionError (pydantic.py:1444)."""
        fastapi = _fastapi()
        Filt = _filter_model()
        app = fastapi.FastAPI()

        @app.get('/items')
        def items(f: Filt = fastapi.Query()):
            return {'limit': f.limit, 'q': f.q}

        response = _client(app).get('/items?limit=5&q=x')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'limit': 5, 'q': 'x'})

    def test_query_model_constraint_violation_is_422(self):
        """Query() model constraints cannot be enforced (pydantic.py:1444)."""
        fastapi = _fastapi()
        Filt = _filter_model()
        app = fastapi.FastAPI()

        @app.get('/items')
        def items(f: Filt = fastapi.Query()):
            return {'limit': f.limit, 'q': f.q}

        response = _client(app).get('/items?limit=500')
        self.assertEqual(response.status_code, 422)
        self.assertEqual(
            _detail_pairs(response),
            [('less_than_equal', ['query', 'limit'])])

    def test_header_model_fields_are_read_from_headers(self):
        """Header() model is treated as one header named 'f' (pydantic.py:1444)."""
        fastapi = _fastapi()
        Filt = _filter_model()
        app = fastapi.FastAPI()

        @app.get('/items')
        def items(f: Filt = fastapi.Header()):
            return {'limit': f.limit, 'q': f.q}

        response = _client(app).get(
            '/items', headers={'limit': '5', 'q': 'x'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'limit': 5, 'q': 'x'})

    def test_cookie_model_fields_are_read_from_cookies(self):
        """Cookie() model is treated as one cookie named 'f' (pydantic.py:1444)."""
        fastapi = _fastapi()
        Filt = _filter_model()
        app = fastapi.FastAPI()

        @app.get('/items')
        def items(f: Filt = fastapi.Cookie()):
            return {'limit': f.limit, 'q': f.q}

        response = _client(app).get(
            '/items', headers={'cookie': 'limit=5; q=x'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'limit': 5, 'q': 'x'})


@needs_fastapi
class TestFastAPIBodyValidation(unittest.TestCase):
    """Request-body validation errors must match pydantic's."""

    def test_non_object_body_error_type(self):
        """Non-dict body reports 'model_type' (pydantic.py:1444)."""
        class Item(BaseModel):
            a: int

        app = _fastapi().FastAPI()

        @app.post('/items')
        def create(item: Item):
            return {'ok': True}

        response = _client(app).post('/items', json=[1])
        self.assertEqual(response.status_code, 422)
        self.assertEqual(
            _detail_pairs(response), [('model_attributes_type', ['body'])])

    def test_nested_body_after_validator_failure_is_422(self):
        """Nested model's failing after-validator gives 200 (pydantic.py:1444)."""
        class Span(BaseModel):
            a: int
            b: int

            @model_validator(mode='after')
            def check_order(self):
                if self.a > self.b:
                    raise ValueError('a must not exceed b')
                return self

        class Outer(BaseModel):
            inner: Span

        app = _fastapi().FastAPI()

        @app.post('/outer')
        def create(outer: Outer):
            return {'ok': True}

        response = _client(app).post(
            '/outer', json={'inner': {'a': 2, 'b': 1}})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(
            _detail_pairs(response), [('value_error', ['body', 'inner'])])


class TestFirstUseThreadRace(unittest.TestCase):
    """Concurrent first use of a model class must be safe."""

    ROUNDS = 25
    THREADS = 8
    FIELDS = 60

    def test_concurrent_first_instantiation(self):
        """Adapter cached before it is initialised (pydantic.py:536)."""
        self.addCleanup(sys.setswitchinterval, sys.getswitchinterval())
        sys.setswitchinterval(1e-6)
        names = ['f%d' % j for j in range(self.FIELDS)]
        payload = dict((name, j) for j, name in enumerate(names))
        errors = []

        def run_round():
            model = type('RaceModel', (BaseModel,), {
                '__annotations__': dict((name, int) for name in names),
                '__module__': __name__,
            })
            barrier = threading.Barrier(self.THREADS, timeout=10)

            def work():
                try:
                    barrier.wait()
                    instance = model(**payload)
                    if instance.f1 != 1:
                        errors.append('wrong value %r' % (instance.f1,))
                except BaseException as exc:  # noqa: B902
                    errors.append(repr(exc)[:200])

            threads = [
                threading.Thread(target=work) for _ in range(self.THREADS)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()

        for _ in range(self.ROUNDS):
            run_round()
            if errors:
                break
        self.assertEqual(errors, [])


class TestMaatCoreIntCastOverflow(unittest.TestCase):
    """Pre-existing Maat core defect behind the red CI job (not PR #33).

    This class uses ``maat`` directly and runs in both modes.  It is expected
    to FAIL in both modes (also with MAAT_TEST_WITH_REAL_PYDANTIC=1) until
    ``int_validation`` in maat/validations.py catches OverflowError.
    """

    def test_int_cast_of_infinity_raises_invalid(self):
        """int cast of float('inf') raises OverflowError (validations.py:37)."""
        import maat

        with self.assertRaises(maat.Invalid):
            maat.validate(
                {'b': float('inf')}, {'b': {'type': 'int', 'cast': True}})


if __name__ == '__main__':
    unittest.main()
