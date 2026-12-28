"""Regression tests for BaseModel defects found while reviewing PR #33.

PR #33 adds a pydantic-v2-compatible adapter (maat/adaptors/pydantic.py).
Every test in this file asserts the behaviour of real pydantic v2; each one
pins a point where the adapter currently behaves differently.

Run against the Maat adapter (default):

    python -m unittest tests.test_pydantic_parity_model

Run the very same assertions against real pydantic to confirm them:

    MAAT_TEST_WITH_REAL_PYDANTIC=1 python -m unittest \
        tests.test_pydantic_parity_model
"""

import decimal
import json
import os
import sys
from typing import Any, Dict, Generic, List, Optional, Tuple, TypeVar, Union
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
    )
else:
    from maat import (
        BaseModel,
        ConfigDict,
        Field,
        TypeAdapter,
        ValidationError,
    )


def _pairs(exc):
    """Return the (type, loc) pairs of a ValidationError."""
    return [(e['type'], tuple(e['loc'])) for e in exc.errors()]


def _outcome(func):
    """Return 'ok' or the exception class name raised by func()."""
    try:
        func()
    except Exception as exc:  # noqa: BLE001 - the class name is the result
        return type(exc).__name__
    return 'ok'


class TestSelfReferencingModels(unittest.TestCase):

    def _tree(self):
        class Tree(BaseModel):
            v: int
            parent: Optional['Tree'] = None

        return Tree

    def _node(self):
        class Node(BaseModel):
            v: int
            children: List['Node'] = []

        return Node

    def test_optional_self_reference_without_value(self):
        """Optional['Tree'] model cannot be instantiated (pydantic.py:536)."""
        Tree = self._tree()
        t = Tree(v=1)
        self.assertEqual(t.v, 1)
        self.assertIsNone(t.parent)

    def test_optional_self_reference_with_value(self):
        """Optional['Tree'] value is not built as a Tree (pydantic.py:536)."""
        Tree = self._tree()
        t = Tree(v=1, parent={'v': 2})
        self.assertIsInstance(t.parent, Tree)
        self.assertEqual(t.model_dump(), {'v': 1, 'parent': {'v': 2, 'parent': None}})

    def test_self_reference_second_call_also_works(self):
        """Second call hits the half-built cached adapter (pydantic.py:536)."""
        Tree = self._tree()
        outcomes = [_outcome(lambda: Tree(v=1)), _outcome(lambda: Tree(v=1))]
        self.assertEqual(outcomes, ['ok', 'ok'])

    def test_list_self_reference(self):
        """List['Node'] children are not validated (pydantic.py:536)."""
        Node = self._node()
        n = Node(v=1, children=[{'v': 2}])
        self.assertIsInstance(n.children[0], Node)
        self.assertEqual(
            n.model_dump(),
            {'v': 1, 'children': [{'v': 2, 'children': []}]},
        )

    def test_list_self_reference_nested_error_loc(self):
        """Recursive model errors carry the nested loc (pydantic.py:536)."""
        Node = self._node()
        with self.assertRaises(ValidationError) as ctx:
            Node(v=1, children=[{'v': 2, 'children': [{'v': 'x'}]}])
        self.assertEqual(
            _pairs(ctx.exception),
            [('int_parsing', ('children', 0, 'children', 0, 'v'))],
        )

    def test_self_reference_json_schema(self):
        """model_json_schema() fails on a recursive model (pydantic.py:536)."""
        Tree = self._tree()
        schema = Tree.model_json_schema()
        self.assertIn('Tree', schema['$defs'])
        self.assertIn('$ref', json.dumps(schema))

    def test_failed_compile_does_not_poison_cache(self):
        """A failed compile leaves a broken adapter cached (pydantic.py:536)."""
        class Bad(BaseModel):
            c: complex = 1j

        first = _outcome(lambda: Bad())
        second = _outcome(lambda: Bad())
        # Same call, same outcome: maat gives TypeError then AttributeError.
        self.assertEqual(first, second)

    def test_generic_model(self):
        """Generic[T] models are unsupported (_pydantic_types.py:708)."""
        T = TypeVar('T')

        class G(BaseModel, Generic[T]):
            v: T

        self.assertEqual(G[int](v='5').v, 5)

    def test_generic_model_repeated_call_same_outcome(self):
        """Unparametrised Generic model poisons the cache (pydantic.py:536)."""
        T = TypeVar('T')

        class G(BaseModel, Generic[T]):
            v: T

        first = _outcome(lambda: G(v=1))
        second = _outcome(lambda: G(v=1))
        # Same call, same outcome: maat gives TypeError then AttributeError.
        self.assertEqual(first, second)


class TestUserDefinedMethodsPreserved(unittest.TestCase):

    def test_custom_init_runs(self):
        """User __init__(**data) is overwritten (pydantic.py:1493)."""
        class UO(BaseModel):
            x: int

            def __init__(self, **data):
                data['x'] = data.get('x', 0) + 100
                super().__init__(**data)

        self.assertEqual(UO(x=1).x, 101)

    def test_custom_init_with_positional_argument(self):
        """User __init__(self, x, **kw) raises TypeError (pydantic.py:1493)."""
        class PO(BaseModel):
            x: int

            def __init__(self, x, **kw):
                super().__init__(x=x, **kw)

        self.assertEqual(PO(7).x, 7)

    def test_custom_model_dump_kept(self):
        """User model_dump override is overwritten (pydantic.py:1493)."""
        class UO(BaseModel):
            x: int

            def model_dump(self, **kw):
                return {'custom': True}

        self.assertEqual(UO(x=1).model_dump(), {'custom': True})

    def test_custom_model_dump_json_kept(self):
        """User model_dump_json override is overwritten (pydantic.py:1493)."""
        class UO(BaseModel):
            x: int

            def model_dump_json(self, **kw):
                return 'custom-json'

        self.assertEqual(UO(x=1).model_dump_json(), 'custom-json')

    def test_custom_model_validate_kept(self):
        """User model_validate override is overwritten (pydantic.py:1493)."""
        class UO(BaseModel):
            x: int

            @classmethod
            def model_validate(cls, obj, **kw):
                return 'custom-validate'

        self.assertEqual(UO.model_validate({'x': 1}), 'custom-validate')

    def test_custom_model_copy_kept(self):
        """User model_copy override is overwritten (pydantic.py:1493)."""
        class UO(BaseModel):
            x: int

            def model_copy(self, **kw):
                return 'custom-copy'

        self.assertEqual(UO(x=1).model_copy(), 'custom-copy')

    def test_custom_model_validate_json_kept(self):
        """User model_validate_json override is overwritten
        (pydantic.py:1493)."""
        class UO(BaseModel):
            x: int = 1

            @classmethod
            def model_validate_json(cls, data, **kw):
                return 'custom-validate-json'

        self.assertEqual(UO.model_validate_json('{}'), 'custom-validate-json')

    def test_custom_model_json_schema_kept(self):
        """User model_json_schema override is overwritten
        (pydantic.py:1493)."""
        class UO(BaseModel):
            x: int = 1

            @classmethod
            def model_json_schema(cls, **kw):
                return 'custom-schema'

        self.assertEqual(UO.model_json_schema(), 'custom-schema')

    def test_custom_model_construct_kept(self):
        """User model_construct override is overwritten (pydantic.py:1493)."""
        class UO(BaseModel):
            x: int = 1

            @classmethod
            def model_construct(cls, **kw):
                return 'custom-construct'

        self.assertEqual(UO.model_construct(), 'custom-construct')

    def test_custom_legacy_dict_method_kept(self):
        """User dict() method is overwritten (pydantic.py:1493)."""
        class UO(BaseModel):
            x: int = 1

            def dict(self, **kw):
                return 'custom-dict'

        self.assertEqual(UO().dict(), 'custom-dict')

    def test_custom_legacy_json_method_kept(self):
        """User json() method is overwritten (pydantic.py:1493)."""
        class UO(BaseModel):
            x: int = 1

            def json(self, **kw):
                return 'custom-json'

        self.assertEqual(UO().json(), 'custom-json')

    def test_custom_legacy_copy_method_kept(self):
        """User copy() method is overwritten (pydantic.py:1493)."""
        class UO(BaseModel):
            x: int = 1

            def copy(self, **kw):
                return 'custom-copy'

        self.assertEqual(UO().copy(), 'custom-copy')

    def test_inherited_custom_init_runs_in_subclass(self):
        """Base __init__ is replaced again in subclasses (pydantic.py:1493)."""
        class Base(BaseModel):
            x: int = 1

            def __init__(self, **data):
                data['x'] = 50
                super().__init__(**data)

        class Child(Base):
            y: int = 2

        self.assertEqual(Child().x, 50)

    def test_inherited_custom_model_dump_kept_in_subclass(self):
        """Base model_dump is replaced again in subclasses
        (pydantic.py:1493)."""
        class Base(BaseModel):
            x: int = 1

            def model_dump(self, **kw):
                return {'custom': True}

        class Child(Base):
            y: int = 2

        self.assertEqual(Child().model_dump(), {'custom': True})

    def test_inherited_str_kept_in_subclass(self):
        """Base __str__ is replaced in subclasses (pydantic.py:1493)."""
        class Base(BaseModel):
            id: int = 0

            def __str__(self):
                return '<%d>' % self.id

        class Child(Base):
            name: str = ''

        self.assertEqual(str(Child(id=3)), '<3>')

    def test_inherited_repr_kept_in_subclass(self):
        """Base __repr__ is replaced in subclasses (pydantic.py:1493)."""
        class Base(BaseModel):
            id: int = 0

            def __repr__(self):
                return 'R<%d>' % self.id

        class Child(Base):
            name: str = ''

        self.assertEqual(repr(Child(id=3)), 'R<3>')

    def test_inherited_eq_kept_in_subclass(self):
        """Base __eq__ is replaced in subclasses (pydantic.py:1493)."""
        class Base(BaseModel):
            id: int = 0

            def __eq__(self, other):
                return self.id == other.id

        class Child(Base):
            name: str = ''

        self.assertTrue(Child(id=1) == Child(id=1, name='z'))


class TestFieldsShadowingLegacyMethods(unittest.TestCase):

    def _check(self, model, name, expected):
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            cls = model()
            inst = cls()
        self.assertEqual(getattr(inst, name), expected)
        self.assertEqual(inst.model_dump(), {name: expected})

    def test_field_named_json_keeps_default(self):
        """A field named json loses its default (pydantic.py:1493)."""
        def make():
            class Shadow(BaseModel):
                json: Dict[str, int] = Field(default_factory=dict)

            return Shadow

        self._check(make, 'json', {})

    def test_field_named_copy_keeps_default(self):
        """A field named copy loses its default (pydantic.py:1493)."""
        def make():
            class Shadow(BaseModel):
                copy: bool = False

            return Shadow

        self._check(make, 'copy', False)

    def test_field_named_dict_keeps_default(self):
        """A field named dict loses its default (pydantic.py:1493)."""
        def make():
            class Shadow(BaseModel):
                dict: int = 0

            return Shadow

        self._check(make, 'dict', 0)


class TestValidateAssignment(unittest.TestCase):

    def _model(self):
        class VA(BaseModel):
            model_config = ConfigDict(validate_assignment=True)
            x: int = Field(gt=0)

        return VA

    def test_constraint_enforced_on_assignment(self):
        """validate_assignment ignores Field(gt=0) (pydantic.py:1267)."""
        va = self._model()(x=1)
        with self.assertRaises(ValidationError) as ctx:
            va.x = -5
        self.assertEqual(_pairs(ctx.exception), [('greater_than', ('x',))])
        self.assertEqual(va.x, 1)

    def test_type_enforced_on_assignment(self):
        """validate_assignment stores a wrong-typed value (pydantic.py:1267)."""
        va = self._model()(x=1)
        with self.assertRaises(ValidationError) as ctx:
            va.x = 'str'
        self.assertEqual(_pairs(ctx.exception), [('int_parsing', ('x',))])
        self.assertEqual(va.model_dump_json(), '{"x":1}')

    def test_value_coerced_on_assignment(self):
        """validate_assignment does not coerce '5' to 5 (pydantic.py:1267)."""
        va = self._model()(x=1)
        va.x = '5'
        self.assertEqual(va.x, 5)
        self.assertIsInstance(va.x, int)


class TestNestedModelSerialisation(unittest.TestCase):

    def _sub(self):
        class S(BaseModel):
            a: int = 1

        return S

    def test_model_dump_tuple_of_models(self):
        """model_dump leaves models inside Tuple[S, ...] (pydantic.py:1041)."""
        S = self._sub()

        class M(BaseModel):
            t: Tuple[S, ...] = ()

        self.assertEqual(M(t=[{}]).model_dump(), {'t': ({'a': 1},)})

    def test_model_dump_dict_of_list_of_models(self):
        """model_dump leaves models in Dict[str, List[S]] (pydantic.py:1041)."""
        S = self._sub()

        class M(BaseModel):
            d: Dict[str, List[S]] = Field(default_factory=dict)

        self.assertEqual(
            M(d={'k': [{}]}).model_dump(), {'d': {'k': [{'a': 1}]}},
        )

    def test_model_dump_list_of_list_of_models(self):
        """model_dump leaves models in List[List[S]] (pydantic.py:1041)."""
        S = self._sub()

        class M(BaseModel):
            ll: List[List[S]] = []

        self.assertEqual(M(ll=[[{}]]).model_dump(), {'ll': [[{'a': 1}]]})

    def test_model_dump_union_with_model(self):
        """model_dump leaves a model in Union[S, int] (pydantic.py:1041)."""
        S = self._sub()

        class M(BaseModel):
            u: Union[S, int] = 1

        self.assertEqual(M(u={'a': 2}).model_dump(), {'u': {'a': 2}})

    def test_model_dump_json_tuple_of_models(self):
        """model_dump_json TypeError for Tuple[S, ...] (pydantic.py:1041)."""
        S = self._sub()

        class M(BaseModel):
            t: Tuple[S, ...] = ()

        self.assertEqual(M(t=[{}]).model_dump_json(), '{"t":[{"a":1}]}')

    def test_model_dump_json_dict_of_list_of_models(self):
        """model_dump_json TypeError for Dict[str, List[S]] (pydantic.py:1041)."""
        S = self._sub()

        class M(BaseModel):
            d: Dict[str, List[S]] = Field(default_factory=dict)

        self.assertEqual(
            M(d={'k': [{}]}).model_dump_json(), '{"d":{"k":[{"a":1}]}}',
        )

    def test_model_dump_json_list_of_list_of_models(self):
        """model_dump_json TypeError for List[List[S]] (pydantic.py:1041)."""
        S = self._sub()

        class M(BaseModel):
            ll: List[List[S]] = []

        self.assertEqual(M(ll=[[{}]]).model_dump_json(), '{"ll":[[{"a":1}]]}')

    def test_model_dump_json_union_with_model(self):
        """model_dump_json TypeError for Union[S, int] (pydantic.py:1041)."""
        S = self._sub()

        class M(BaseModel):
            u: Union[S, int] = 1

        self.assertEqual(M(u={'a': 2}).model_dump_json(), '{"u":{"a":2}}')

    def test_model_dump_mode_json_nested_containers(self):
        """model_dump(mode='json') keeps live models (pydantic.py:1041)."""
        S = self._sub()

        class M(BaseModel):
            t: Tuple[S, ...] = ()
            u: Union[S, int] = 1

        self.assertEqual(
            M(t=[{}], u={'a': 2}).model_dump(mode='json'),
            {'t': [{'a': 1}], 'u': {'a': 2}},
        )

    def test_type_adapter_dump_python_json_nested_containers(self):
        """TypeAdapter.dump_python(mode='json'), the FastAPI serialiser path,
        keeps live models (pydantic.py:1041)."""
        S = self._sub()

        class M(BaseModel):
            ll: List[List[S]] = []
            u: Union[S, int] = 1

        m = M(ll=[[{}]], u={'a': 2})
        self.assertEqual(
            TypeAdapter(M).dump_python(m, mode='json'),
            {'ll': [[{'a': 1}]], 'u': {'a': 2}},
        )


class TestNestedIncludeExclude(unittest.TestCase):

    def _outer(self):
        class S(BaseModel):
            x: int
            y: int = 5

        class O(BaseModel):  # noqa: E742
            s: S
            z: int = 1

        return O(s={'x': 1})

    def test_nested_exclude(self):
        """exclude={'s': {'y'}} drops the whole sub-model (pydantic.py:1101)."""
        o = self._outer()
        self.assertEqual(
            o.model_dump(exclude={'s': {'y'}}), {'s': {'x': 1}, 'z': 1},
        )

    def test_nested_include(self):
        """include={'s': {'x'}} leaks all nested fields (pydantic.py:1101)."""
        o = self._outer()
        self.assertEqual(o.model_dump(include={'s': {'x'}}), {'s': {'x': 1}})

    def test_nested_exclude_json(self):
        """model_dump_json nested exclude drops the model (pydantic.py:1101)."""
        o = self._outer()
        self.assertEqual(
            o.model_dump_json(exclude={'s': {'y'}}), '{"s":{"x":1},"z":1}',
        )

    def test_nested_include_json(self):
        """model_dump_json nested include leaks fields (pydantic.py:1101)."""
        o = self._outer()
        self.assertEqual(
            o.model_dump_json(include={'s': {'x'}}), '{"s":{"x":1}}',
        )


class TestModelFieldsSet(unittest.TestCase):

    def _outer(self):
        class S(BaseModel):
            x: int
            y: int = 5

        class O(BaseModel):  # noqa: E742
            s: S
            z: int = 1

        return O.model_validate({'s': {'x': 1}})

    def test_nested_model_fields_set(self):
        """Nested model reports every field as set (pydantic.py:738)."""
        o = self._outer()
        self.assertEqual(o.s.model_fields_set, {'x'})

    def test_exclude_unset_nested_defaults(self):
        """exclude_unset emits nested defaults (pydantic.py:738)."""
        o = self._outer()
        self.assertEqual(o.model_dump(exclude_unset=True), {'s': {'x': 1}})

    def test_fields_set_updated_on_assignment(self):
        """Assignment does not update model_fields_set (pydantic.py:1257)."""
        o = self._outer()
        o.z = 5
        self.assertEqual(o.model_fields_set, {'s', 'z'})

    def test_exclude_unset_keeps_assigned_value(self):
        """exclude_unset drops an assigned value (pydantic.py:1257)."""
        class P(BaseModel):
            a: int
            z: int = 1

        p = P(a=1)
        p.z = 5
        self.assertEqual(p.model_dump(exclude_unset=True), {'a': 1, 'z': 5})


class TestDeeplyNestedJson(unittest.TestCase):

    def _model(self):
        class M(BaseModel):
            a: Any = None

        return M

    def test_deep_array_payload_is_validation_error(self):
        """'[' * 100000 raises RecursionError (pydantic.py:1014)."""
        M = self._model()
        with self.assertRaises(ValidationError) as ctx:
            M.model_validate_json('[' * 100000)
        self.assertEqual(_pairs(ctx.exception), [('json_invalid', ())])

    def test_deep_array_in_field_is_validation_error(self):
        """Balanced deep JSON in a field raises RecursionError
        (pydantic.py:1014)."""
        M = self._model()
        payload = '{"a":' + '[' * 100000 + ']' * 100000 + '}'
        with self.assertRaises(ValidationError) as ctx:
            M.model_validate_json(payload)
        self.assertEqual(_pairs(ctx.exception), [('json_invalid', ())])

    def test_type_adapter_deep_payload_is_validation_error(self):
        """TypeAdapter.validate_json raises RecursionError (pydantic.py:1014)."""
        M = self._model()
        with self.assertRaises(ValidationError) as ctx:
            TypeAdapter(M).validate_json('[' * 100000)
        self.assertEqual(_pairs(ctx.exception), [('json_invalid', ())])


class TestModelDumpJsonEncoding(unittest.TestCase):

    def _model(self):
        class M(BaseModel):
            s: str = ''
            f: float = 0.0
            a: Any = None

        return M

    def test_non_ascii_not_escaped(self):
        """Non-ASCII text is escaped to \\uXXXX (pydantic.py:103)."""
        M = self._model()
        self.assertEqual(
            M(s='caf\u00e9 \u2603').model_dump_json(),
            '{"s":"caf\u00e9 \u2603","f":0.0,"a":null}',
        )

    def test_nan_serialised_as_null(self):
        """NaN is written as bare NaN, invalid JSON (pydantic.py:103)."""
        M = self._model()
        self.assertEqual(
            M(f=float('nan')).model_dump_json(), '{"s":"","f":null,"a":null}',
        )

    def test_infinity_serialised_as_null(self):
        """Infinity is written as bare Infinity (pydantic.py:103)."""
        M = self._model()
        self.assertEqual(
            M(f=float('inf')).model_dump_json(), '{"s":"","f":null,"a":null}',
        )

    def test_negative_infinity_serialised_as_null(self):
        """-Infinity is written as bare -Infinity (pydantic.py:103)."""
        M = self._model()
        self.assertEqual(
            M(f=float('-inf')).model_dump_json(), '{"s":"","f":null,"a":null}',
        )

    def test_decimal_in_any_field(self):
        """Decimal in an Any field raises TypeError (pydantic.py:103)."""
        M = self._model()
        self.assertEqual(
            M(a=decimal.Decimal('1')).model_dump_json(),
            '{"s":"","f":0.0,"a":"1"}',
        )

    def test_decimal_annotated_field(self):
        """A decimal.Decimal field is rejected (_pydantic_types.py)."""
        class D(BaseModel):
            d: decimal.Decimal

        d = D(d='1.5')
        self.assertEqual(d.d, decimal.Decimal('1.5'))
        self.assertEqual(d.model_dump_json(), '{"d":"1.5"}')


class TestModelConstruct(unittest.TestCase):

    def _model(self):
        class C(BaseModel):
            x: int = 1
            y: List[int] = []

        return C

    def test_defaults_available_as_attributes(self):
        """model_construct() after a normal build has no default attributes
        (pydantic.py:1341)."""
        C = self._model()
        C()  # compiles the adapter, which strips the class-level defaults
        c = C.model_construct()
        self.assertEqual(c.x, 1)
        self.assertEqual(c.y, [])

    def test_mutable_default_not_shared(self):
        """model_construct() hands out the class-level default list, so a
        mutation leaks into later instances (pydantic.py:1341)."""
        C = self._model()
        C.model_construct().y.append(1)
        self.assertEqual(C.model_construct().y, [])
        self.assertEqual(C().y, [])

    def test_defaults_in_model_dump(self):
        """model_construct().model_dump() is empty (pydantic.py:1341)."""
        c = self._model().model_construct()
        self.assertEqual(c.model_dump(), {'x': 1, 'y': []})

    def test_defaults_in_repr(self):
        """repr(model_construct()) shows no fields (pydantic.py:1341)."""
        c = self._model().model_construct()
        self.assertEqual(repr(c), 'C(x=1, y=[])')

    def test_equal_to_normally_built_instance(self):
        """model_construct() != Model() (pydantic.py:1341)."""
        C = self._model()
        self.assertEqual(C.model_construct(), C())

    def test_default_factory_applied(self):
        """model_construct() skips default_factory (pydantic.py:1341)."""
        class F(BaseModel):
            tags: List[str] = Field(default_factory=lambda: ['a'])

        self.assertEqual(F.model_construct().tags, ['a'])

    def test_partial_construct_fills_other_defaults(self):
        """model_construct(x=..) drops other defaults (pydantic.py:1341)."""
        c = self._model().model_construct(x=9)
        self.assertEqual(c.model_dump(), {'x': 9, 'y': []})

    def test_model_copy_update_with_extra_key(self):
        """model_copy(update=) drops extras on extra='allow'
        (pydantic.py:1341)."""
        class E(BaseModel):
            model_config = ConfigDict(extra='allow')
            x: int = 1

        copied = E().model_copy(update={'zz': 2})
        self.assertEqual(copied.model_extra, {'zz': 2})
        self.assertEqual(copied.model_dump_json(), '{"x":1,"zz":2}')

    def test_model_copy_update_adds_to_existing_extras(self):
        """model_copy(update=) drops a new extra key when extras exist
        (pydantic.py:1341)."""
        class E(BaseModel):
            model_config = ConfigDict(extra='allow')
            x: int = 1

        copied = E(q=1).model_copy(update={'zz': 2})
        self.assertEqual(copied.model_dump(), {'x': 1, 'q': 1, 'zz': 2})


class TestModelInstanceDefault(unittest.TestCase):

    def _model(self):
        class S(BaseModel):
            a: List[int] = []

        class D(BaseModel):
            s: S = S()

        return D

    def test_default_instance_not_shared(self):
        """A model-instance default is shared by identity (pydantic.py:585)."""
        D = self._model()
        self.assertIsNot(D().s, D().s)

    def test_mutating_default_does_not_leak(self):
        """Mutating a model default leaks to new instances (pydantic.py:585)."""
        D = self._model()
        d1 = D()
        d1.s.a.append(1)
        self.assertEqual(D().s.a, [])


class TestDictLiteralDefault(unittest.TestCase):

    def test_empty_dict_default(self):
        """Dict[str, int] = {} makes the field required (pydantic.py:378)."""
        class C(BaseModel):
            x: int = 0
            opts: Dict[str, int] = {}

        self.assertEqual(C().model_dump(), {'x': 0, 'opts': {}})

    def test_non_empty_dict_default(self):
        """Dict[str, int] = {'retries': 3} is required (pydantic.py:378)."""
        class E(BaseModel):
            opts: Dict[str, int] = {'retries': 3}

        self.assertEqual(E().opts, {'retries': 3})

    def test_bare_dict_annotation_default(self):
        """d: dict = {} makes the field required (pydantic.py:378)."""
        class B(BaseModel):
            d: dict = {}

        self.assertEqual(B().d, {})

    def test_optional_dict_default(self):
        """Optional[Dict[str, int]] = {} is required (pydantic.py:378)."""
        class B(BaseModel):
            d: Optional[Dict[str, int]] = {}

        self.assertEqual(B().d, {})

    def test_dict_of_models_empty_default(self):
        """Dict[str, Model] = {} is required (pydantic.py:378)."""
        class A(BaseModel):
            v: int

        class B(BaseModel):
            d: Dict[str, A] = {}

        self.assertEqual(B().d, {})

    def test_dict_of_models_instance_default(self):
        """Dict[str, Model] = {'k': A(v=1)} is required (pydantic.py:378)."""
        class A(BaseModel):
            v: int

        class B(BaseModel):
            h: Dict[str, A] = {'k': A(v=1)}

        self.assertEqual(B().model_dump(), {'h': {'k': {'v': 1}}})

    def test_missing_errors_not_raised(self):
        """Dict-literal defaults give 'missing' errors (pydantic.py:378)."""
        class M(BaseModel):
            extra: Dict[str, int] = {}
            d2: Dict[str, int] = {'a': 1}

        m = M()
        self.assertEqual((m.extra, m.d2), ({}, {'a': 1}))

    def test_dict_default_not_shared_between_instances(self):
        """Dict-literal default must be copied per instance
        (pydantic.py:378)."""
        class M(BaseModel):
            extra: Dict[str, int] = {}

        first = M()
        first.extra['k'] = 1
        self.assertEqual(M().extra, {})

    def test_json_schema_not_required(self):
        """Dict-literal default lands in schema 'required' (pydantic.py:378)."""
        class M(BaseModel):
            extra: Dict[str, int] = {}
            d2: Dict[str, int] = {'a': 1}

        self.assertIsNone(M.model_json_schema().get('required'))

    def test_json_schema_has_defaults(self):
        """Dict-literal default missing from JSON schema (pydantic.py:378)."""
        class M(BaseModel):
            extra: Dict[str, int] = {}
            d2: Dict[str, int] = {'a': 1}

        props = M.model_json_schema()['properties']
        self.assertEqual(props['extra'].get('default'), {})
        self.assertEqual(props['d2'].get('default'), {'a': 1})

    def test_field_info_is_not_required(self):
        """is_required() is True for a dict-literal default
        (pydantic.py:378)."""
        class M(BaseModel):
            extra: Dict[str, int] = {}
            d2: Dict[str, int] = {'a': 1}

        self.assertEqual(
            {k: v.is_required() for k, v in M.model_fields.items()},
            {'extra': False, 'd2': False},
        )

    def test_dict_default_not_read_as_constraints(self):
        """Default {'min_length': 3} is applied as a constraint
        (pydantic.py:378)."""
        class Cfg(BaseModel):
            name: str
            opts: dict = {'min_length': 3}

        self.assertEqual(Cfg(name='a', opts={'a': 1}).opts, {'a': 1})

    def test_dict_default_with_constraint_key_is_default(self):
        """Default {'min_length': 3} is not returned as the default
        (pydantic.py:378)."""
        class Cfg(BaseModel):
            name: str
            opts: dict = {'min_length': 3}

        self.assertEqual(Cfg(name='a').opts, {'min_length': 3})

    def test_dict_default_with_default_key_is_whole_default(self):
        """Default {'default': 2} is unwrapped to 2 (pydantic.py:378)."""
        class Cfg(BaseModel):
            opts: Dict[str, int] = {'default': 2}

        self.assertEqual(Cfg().opts, {'default': 2})


if __name__ == '__main__':
    unittest.main()
