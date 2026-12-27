# The MIT License (MIT)
#
# Copyright (c) 2017 to present Pydantic Services Inc. and individual contributors.
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.
#
# Upstream provenance:
# Adapted from https://github.com/pydantic/pydantic at commit
# 99d50aabed934136152734be418fe238c6448fa9 across:
#   - tests/test_main.py
#   - tests/test_strict.py
#   - tests/test_fields.py
#   - tests/test_aliases.py
#   - tests/test_validators.py
#   - tests/test_model_validator.py
#   - tests/test_type_adapter.py
#   - tests/test_datetime.py
#   - tests/test_serialize.py
# Wrapped in stdlib unittest.TestCase so Maat's zero-dependency CI runs every
# assertion across Python 3.8-3.13 (and can also run directly against real
# pydantic via MAAT_TEST_WITH_REAL_PYDANTIC=1 to verify 1:1 upstream fidelity).

from datetime import date, datetime, time, timedelta, timezone
from functools import cached_property, partial
import json
import os
import sys
from typing import Any, Dict, List, Optional, Tuple, Union
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../')))

os.environ.setdefault('PYDANTIC_ERRORS_INCLUDE_URL', '0')

if os.environ.get('MAAT_TEST_WITH_REAL_PYDANTIC') == '1':  # pragma: no cover
    from pydantic import (  # type: ignore[no-redef]
        BaseModel,
        ConfigDict,
        Field,
        TypeAdapter,
        ValidationError,
        field_validator,
        model_validator,
    )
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

UTC = timezone.utc


def _create_tz(minutes: int) -> timezone:
    return timezone(timedelta(minutes=minutes))


def _make_ultra_simple_model():
    class UltraSimpleModel(BaseModel):
        a: float
        b: int = 10

    return UltraSimpleModel


class TestUpstreamPydanticMain(unittest.TestCase):
    """Upstream tests from pydantic/tests/test_main.py."""

    def test_success_and_ultra_simple_missing_failed_repr_and_comparing(self):
        class Model(BaseModel):
            a: float
            b: int = 10

        m0 = Model(a=10.2)
        self.assertEqual(m0.a, 10.2)
        self.assertEqual(m0.b, 10)

        UltraSimpleModel = _make_ultra_simple_model()

        # test_ultra_simple_missing
        with self.assertRaises(ValidationError) as ctx_miss:
            UltraSimpleModel()
        self.assertEqual(
            ctx_miss.exception.errors(include_url=False),
            [{'loc': ('a',), 'msg': 'Field required', 'type': 'missing', 'input': {}}],
        )
        self.assertEqual(
            str(ctx_miss.exception),
            '1 validation error for UltraSimpleModel\na\n  Field required [type=missing, input_value={}, input_type=dict]',
        )

        # test_ultra_simple_failed
        with self.assertRaises(ValidationError) as ctx_fail:
            UltraSimpleModel(a='x', b='x')
        self.assertEqual(
            ctx_fail.exception.errors(include_url=False),
            [
                {
                    'type': 'float_parsing',
                    'loc': ('a',),
                    'msg': 'Input should be a valid number, unable to parse string as a number',
                    'input': 'x',
                },
                {
                    'type': 'int_parsing',
                    'loc': ('b',),
                    'msg': 'Input should be a valid integer, unable to parse string as an integer',
                    'input': 'x',
                },
            ],
        )

        # test_ultra_simple_repr
        m = UltraSimpleModel(a=10.2)
        self.assertEqual(str(m), 'a=10.2 b=10')
        self.assertEqual(repr(m), 'UltraSimpleModel(a=10.2, b=10)')
        self.assertEqual(repr(UltraSimpleModel.model_fields['a']), 'FieldInfo(annotation=float, required=True)')
        self.assertEqual(repr(UltraSimpleModel.model_fields['b']), 'FieldInfo(annotation=int, required=False, default=10)')
        self.assertEqual(dict(m), {'a': 10.2, 'b': 10})
        self.assertEqual(m.model_dump(), {'a': 10.2, 'b': 10})
        self.assertEqual(m.model_dump_json(), '{"a":10.2,"b":10}')

        # test_comparing
        mc = UltraSimpleModel(a=10.2, b='100')
        self.assertEqual(mc.model_dump(), {'a': 10.2, 'b': 100})
        self.assertNotEqual(mc, {'a': 10.2, 'b': 100})
        self.assertEqual(mc, UltraSimpleModel(a=10.2, b=100))

    def test_default_factory_nullable_strings_bytes_and_parent_sub_model(self):
        # test_default_factory_field
        def myfunc():
            return 1

        class FactoryModel(BaseModel):
            a: int = Field(default_factory=myfunc)

        fm = FactoryModel()
        self.assertEqual(str(fm), 'a=1')
        self.assertEqual(repr(FactoryModel.model_fields['a']), 'FieldInfo(annotation=int, required=False, default_factory=myfunc)')
        self.assertEqual(dict(fm), {'a': 1})
        self.assertEqual(fm.model_dump_json(), '{"a":1}')

        # test_nullable_strings_success & test_nullable_strings_fails
        class NoneCheckModel(BaseModel):
            existing_str_value: str = 'foo'
            required_str_value: str = ...  # type: ignore[assignment]
            required_str_none_value: Optional[str] = ...  # type: ignore[assignment]
            existing_bytes_value: bytes = b'foo'
            required_bytes_value: bytes = ...  # type: ignore[assignment]
            required_bytes_none_value: Optional[bytes] = ...  # type: ignore[assignment]

        nm = NoneCheckModel(
            required_str_value='v1',
            required_str_none_value=None,
            required_bytes_value=b'v2',
            required_bytes_none_value=None,
        )
        self.assertEqual(nm.required_str_value, 'v1')
        self.assertIsNone(nm.required_str_none_value)
        self.assertEqual(nm.required_bytes_value, b'v2')
        self.assertEqual(nm.model_dump(mode='json')['required_bytes_value'], 'v2')
        self.assertEqual(
            NoneCheckModel(
                required_str_value='v1',
                required_str_none_value=None,
                required_bytes_value=bytearray(b'v3'),
                required_bytes_none_value='v4',
            ).required_bytes_value,
            b'v3',
        )

        class ConstrainedBytesModel(BaseModel):
            raw: bytes = Field(..., min_length=2, max_length=4)

        self.assertEqual(ConstrainedBytesModel(raw=b'ab').raw, b'ab')
        for bad_b, exp_btp in ((b'a', 'bytes_too_short'), (b'abcde', 'bytes_too_long')):
            with self.assertRaises(ValidationError) as ctx_cb:
                ConstrainedBytesModel(raw=bad_b)
            self.assertEqual(ctx_cb.exception.errors(include_url=False)[0]['type'], exp_btp)
        self.assertIsNone(nm.required_bytes_none_value)

        with self.assertRaises(ValidationError) as ctx_none:
            NoneCheckModel(
                required_str_value=None,
                required_str_none_value=None,
                required_bytes_value=None,
                required_bytes_none_value=None,
            )
        self.assertEqual(
            ctx_none.exception.errors(include_url=False),
            [
                {
                    'type': 'string_type',
                    'loc': ('required_str_value',),
                    'msg': 'Input should be a valid string',
                    'input': None,
                },
                {
                    'type': 'bytes_type',
                    'loc': ('required_bytes_value',),
                    'msg': 'Input should be a valid bytes',
                    'input': None,
                },
            ],
        )

        # test_parent_sub_model & test_not_required
        UltraSimpleModel = _make_ultra_simple_model()

        class ParentModel(BaseModel):
            grape: bool
            banana: UltraSimpleModel  # type: ignore[valid-type]

        pm = ParentModel(grape=1, banana={'a': 1})
        self.assertIs(pm.grape, True)
        self.assertEqual(pm.banana.a, 1.0)
        self.assertEqual(pm.banana.b, 10)
        self.assertEqual(repr(pm), 'ParentModel(grape=True, banana=UltraSimpleModel(a=1.0, b=10))')
        with self.assertRaises(ValidationError):
            ParentModel(grape=1, banana=123)

        class NotRequiredFloat(BaseModel):
            a: float = None  # type: ignore[assignment]

        self.assertEqual(NotRequiredFloat(a=12.2).a, 12.2)
        self.assertIsNone(NotRequiredFloat().a)
        with self.assertRaises(ValidationError) as ctx_nr:
            NotRequiredFloat(a=None)
        self.assertEqual(
            ctx_nr.exception.errors(include_url=False),
            [{'type': 'float_type', 'loc': ('a',), 'msg': 'Input should be a valid number', 'input': None}],
        )

    def test_extra_modes_from_attributes_and_setattr_validation(self):
        # test_allow_extra & test_allow_extra_repr & test_field_order_is_preserved_with_extra
        class AllowModel(BaseModel):
            model_config = ConfigDict(extra='allow')
            a: float

        m = AllowModel(a='10.2', b=12)
        self.assertEqual(m.__dict__, {'a': 10.2})
        self.assertEqual(m.__pydantic_extra__, {'b': 12})
        self.assertEqual(m.a, 10.2)
        self.assertEqual(m.b, 12)
        self.assertEqual(m.model_extra, {'b': 12})
        self.assertEqual(str(AllowModel(a='10.2', b=12)), 'a=10.2 b=12')
        m.c = 42
        self.assertNotIn('c', m.__dict__)
        self.assertEqual(m.__pydantic_extra__, {'b': 12, 'c': 42})
        self.assertEqual(m.model_dump(), {'a': 10.2, 'b': 12, 'c': 42})
        mc_extra = m.model_copy(deep=True)
        self.assertEqual(mc_extra.model_dump(), {'a': 10.2, 'b': 12, 'c': 42})
        with self.assertRaises(AttributeError):
            _ = m.nonexistent_extra_attr

        class OrderedExtra(BaseModel):
            model_config = ConfigDict(extra='allow')
            a: int
            b: str
            c: float

        om = OrderedExtra(a=1, b='2', c=3.0, d=4)
        self.assertEqual(repr(om), "OrderedExtra(a=1, b='2', c=3.0, d=4)")
        self.assertEqual(om.model_dump_json(), '{"a":1,"b":"2","c":3.0,"d":4}')

        # test_reassign_instance_method_with_extra_allow
        class MethodAllow(BaseModel):
            model_config = ConfigDict(extra='allow')
            name: str

            def not_extra_func(self) -> str:
                return f'hello {self.name}'

        def replacement(self_sub):
            return f'hi {self_sub.name}'

        mm = MethodAllow(name='james')
        mm.not_extra_func = partial(replacement, mm)  # type: ignore[method-assign]
        self.assertEqual(mm.not_extra_func(), 'hi james')
        self.assertIn('not_extra_func', mm.__dict__)

        # test_allow_extra_from_attributes
        class TestClass:
            a = 1.0
            b = 12

        for extra_opt in ('ignore', 'forbid', 'allow'):
            class FromAttrModel(BaseModel):
                a: float
                model_config = ConfigDict(extra=extra_opt, from_attributes=True)

            fam = FromAttrModel.model_validate(TestClass())
            self.assertEqual(fam.a, 1.0)
            self.assertFalse(hasattr(fam, 'b'))

        # test_forbidden_extra_fails (field errors before extra errors regardless of input order)
        class ForbiddenExtra(BaseModel):
            model_config = ConfigDict(extra='forbid')
            foo: int = 0

        self.assertIsNone(ForbiddenExtra().model_extra)
        for validate_fn in (
            ForbiddenExtra.model_validate,
            lambda d: ForbiddenExtra.model_validate_json(json.dumps(d)),
        ):
            with self.assertRaises(ValidationError) as ctx_fe:
                validate_fn({'bar': 'wrong', 'foo': 'not_an_int', 'spam': 'xx'})
            self.assertEqual(
                ctx_fe.exception.errors(include_url=False),
                [
                    {
                        'type': 'int_parsing',
                        'loc': ('foo',),
                        'msg': 'Input should be a valid integer, unable to parse string as an integer',
                        'input': 'not_an_int',
                    },
                    {
                        'type': 'extra_forbidden',
                        'loc': ('bar',),
                        'msg': 'Extra inputs are not permitted',
                        'input': 'wrong',
                    },
                    {
                        'type': 'extra_forbidden',
                        'loc': ('spam',),
                        'msg': 'Extra inputs are not permitted',
                        'input': 'xx',
                    },
                ],
            )

        # test_extra_ignored & test_set_attr & test_set_attr_invalid
        class IgnoredModel(BaseModel):
            model_config = ConfigDict(extra='ignore')
            a: float
            b: int = 10

        im = IgnoredModel(a=0.2, extra_x=0.1)
        self.assertFalse(hasattr(im, 'extra_x'))
        im.b = 20
        self.assertEqual(im.model_dump(), {'a': 0.2, 'b': 20})
        del im.b
        self.assertFalse(hasattr(im, 'b'))
        with self.assertRaises(ValueError) as ctx_no_f:
            im.c = 1
        self.assertIn('"IgnoredModel" object has no field "c"', str(ctx_no_f.exception))

    def test_frozen_models_frozen_fields_and_hashing(self):
        # test_frozen_model & test_frozen_model_cached_property
        class FrozenModel(BaseModel):
            model_config = ConfigDict(extra='forbid', frozen=True)
            a: int = 10

            @cached_property
            def plus_one(self) -> int:
                return self.a + 1

        fm = FrozenModel()
        self.assertEqual(fm.plus_one, 11)
        del fm.plus_one
        fm.plus_one = 3
        self.assertEqual(fm.plus_one, 3)

        with self.assertRaises(ValidationError) as ctx_set:
            fm.a = 11
        self.assertEqual(
            ctx_set.exception.errors(include_url=False),
            [{'type': 'frozen_instance', 'loc': ('a',), 'msg': 'Instance is frozen', 'input': 11}],
        )
        with self.assertRaises(ValidationError) as ctx_del:
            del fm.a
        self.assertEqual(
            ctx_del.exception.errors(include_url=False),
            [{'type': 'frozen_instance', 'loc': ('a',), 'msg': 'Instance is frozen', 'input': None}],
        )

        # test_frozen_field & test_frozen_field_repr
        class FrozenFieldModel(BaseModel):
            a: int = Field(10, frozen=True)
            b: Optional[int] = None

        self.assertIn('frozen=True', repr(FrozenFieldModel.model_fields['a']))
        self.assertIn('default=None', repr(FrozenFieldModel.model_fields['b']))

        ffm = FrozenFieldModel()
        ffm.b = 25
        with self.assertRaises(ValidationError) as ctx_ff:
            ffm.a = 11
        self.assertEqual(
            ctx_ff.exception.errors(include_url=False),
            [{'type': 'frozen_field', 'loc': ('a',), 'msg': 'Field is frozen', 'input': 11}],
        )
        with self.assertRaises(ValidationError) as ctx_ff_del:
            del ffm.a
        self.assertEqual(
            ctx_ff_del.exception.errors(include_url=False),
            [{'type': 'frozen_field', 'loc': ('a',), 'msg': 'Field is frozen', 'input': None}],
        )

        # test_not_frozen_are_not_hashable & test_with_declared_hash & test_frozen_with_hashable_fields
        class UnfrozenHashTest(BaseModel):
            a: int = 10

        with self.assertRaises(TypeError):
            hash(UnfrozenHashTest())

        class CustomHash(BaseModel):
            x: int

            def __hash__(self):
                return self.x ** 2

        self.assertEqual(hash(CustomHash(x=3)), 9)

        class HashableFrozen(BaseModel):
            model_config = ConfigDict(frozen=True)
            a: int = 10

        self.assertEqual(hash(HashableFrozen()), hash(HashableFrozen()))
        self.assertNotEqual(hash(HashableFrozen()), hash(HashableFrozen(a=11)))

        class UnhashableFrozen(BaseModel):
            model_config = ConfigDict(frozen=True)
            y: List[int] = [1, 2, 3]

        with self.assertRaises(TypeError):
            hash(UnhashableFrozen())


class TestUpstreamPydanticStrictFieldsAliasesAndValidators(unittest.TestCase):
    """Upstream tests from test_strict.py, test_fields.py, test_aliases.py, test_validators.py, test_model_validator.py."""

    def test_strict_field_and_strict_config_precedence(self):
        if sys.version_info < (3, 9):
            self.skipTest('Annotated requires Python 3.9+')
        from typing import Annotated

        class ModelWithStrictField(BaseModel):
            a: Annotated[int, Field(strict=True, alias='aAlias', description='Strict int')]

        self.assertEqual(ModelWithStrictField.model_fields['a'].alias, 'aAlias')
        self.assertEqual(ModelWithStrictField(aAlias=1).model_dump(), {'a': 1})
        for bad_v in ('1', True, 1.0):
            with self.assertRaises(ValidationError) as ctx:
                ModelWithStrictField(aAlias=bad_v)
            self.assertEqual(
                ctx.exception.errors(include_url=False),
                [{'type': 'int_type', 'loc': ('aAlias',), 'msg': 'Input should be a valid integer', 'input': bad_v}],
            )

        class ModelWithStrictConfig(BaseModel):
            a: int
            b: Annotated[int, Field(strict=False)]
            c: Annotated[int, Field(strict=None)]
            d: Annotated[int, Field()]
            model_config = ConfigDict(strict=True)

        self.assertEqual(ModelWithStrictConfig(a=1, b='2', c=3, d=4).model_dump(), {'a': 1, 'b': 2, 'c': 3, 'd': 4})
        for kwargs, err_loc in (({'a': '1', 'b': 2, 'c': 3, 'd': 4}, ('a',)), ({'a': 1, 'b': 2, 'c': '3', 'd': 4}, ('c',))):
            with self.assertRaises(ValidationError) as ctx_sc:
                ModelWithStrictConfig(**kwargs)
            self.assertEqual(ctx_sc.exception.errors(include_url=False)[0]['loc'], err_loc)

        classSub = type('RelaxedSub', (ModelWithStrictConfig,), {'model_config': ConfigDict(strict=False)})
        self.assertEqual(classSub(a='1', b='2', c='3', d='4').model_dump(), {'a': 1, 'b': 2, 'c': 3, 'd': 4})

    def test_coerce_numbers_to_str_and_aliases(self):
        # test_coerce_numbers_to_str_field_option & precedence
        for num in (1, 42, 443, 11.11, 0.553):
            class NumStrField(BaseModel):
                field: str = Field(coerce_numbers_to_str=True, max_length=10)

            self.assertEqual(NumStrField(field=num).field, str(num))

            class DisabledOverride(BaseModel):
                model_config = ConfigDict(coerce_numbers_to_str=True)
                field: str = Field(coerce_numbers_to_str=False)

            with self.assertRaises(ValidationError):
                DisabledOverride(field=num)

        # test_alias_generator, test_alias_error_loc_by_alias, test_annotation_config, test_pop_by_field_name, test_alias_override_behavior
        def to_camel(s: str) -> str:
            return ''.join(x.capitalize() for x in s.split('_'))

        class CamelModel(BaseModel):
            model_config = ConfigDict(alias_generator=to_camel)
            a: Optional[List[str]] = None
            foo_bar: str

        cm = CamelModel(**{'A': ['foo', 'bar'], 'FooBar': 'foobar'})
        self.assertEqual(cm.a, ['foo', 'bar'])
        self.assertEqual(cm.foo_bar, 'foobar')
        self.assertEqual(cm.model_dump(by_alias=True), {'A': ['foo', 'bar'], 'FooBar': 'foobar'})

        with self.assertRaises(TypeError):
            class BadAliasGen(BaseModel):
                model_config = ConfigDict(alias_generator=lambda s: b'bytes')
                bar: Any

            BadAliasGen.model_fields  # trigger build if deferred

        class LocByFieldName(BaseModel):
            model_config = ConfigDict(loc_by_alias=False)
            a: int = Field(123, alias='_a')

        with self.assertRaises(ValidationError) as ctx_loc:
            LocByFieldName(_a='foo')
        self.assertEqual(ctx_loc.exception.errors(include_url=False)[0]['loc'], ('a',))

        class PrivateUnderscoreModel(BaseModel):
            b: float = Field(alias='foobar')
            a: int = 10
            _c: str

        self.assertEqual(list(PrivateUnderscoreModel.model_fields.keys()), ['b', 'a'])
        self.assertEqual(PrivateUnderscoreModel(foobar='123').b, 123.0)

        class PopByNameForbid(BaseModel):
            model_config = ConfigDict(extra='forbid', validate_by_name=True)
            last_updated_by: Optional[str] = Field(None, alias='lastUpdatedBy')

        self.assertIn("alias='lastUpdatedBy'", repr(PopByNameForbid.model_fields['last_updated_by']))
        self.assertEqual(PopByNameForbid.model_validate({'lastUpdatedBy': 'foo'}).last_updated_by, 'foo')
        self.assertEqual(PopByNameForbid.model_validate({'last_updated_by': 'foo'}).last_updated_by, 'foo')
        for dup_in in (
            {'lastUpdatedBy': 'foo', 'last_updated_by': 'bar'},
            {'last_updated_by': 'bar', 'lastUpdatedBy': 'foo'},
        ):
            with self.assertRaises(ValidationError) as ctx_both:
                PopByNameForbid.model_validate(dup_in)
            self.assertEqual(ctx_both.exception.errors(include_url=False)[0]['type'], 'extra_forbidden')

        class AliasedFromAttr(BaseModel):
            model_config = ConfigDict(from_attributes=True)
            val: int = Field(alias='extVal')

        class ExtSource:
            extVal = '42'

        self.assertEqual(AliasedFromAttr.model_validate(ExtSource()).val, 42)

        class AliasParent(BaseModel):
            x: int = Field(alias='x1', gt=0)

        class AliasChild(AliasParent):
            x: int = Field(alias='x2')
            y: int = Field(alias='y2')

        self.assertEqual(AliasChild(x2=-1, y2=2).x, -1)
        with self.assertRaises(ValidationError) as ctx_old_alias:
            AliasChild(x1=1, y2=2)
        self.assertEqual(ctx_old_alias.exception.errors(include_url=False)[0]['loc'], ('x2',))

    def test_validators_model_validators_and_serialize_extra_subclasses(self):
        # test_simple (test_validators.py)
        class SimpleVal(BaseModel):
            a: str

            @field_validator('a')
            @classmethod
            def check_a(cls, v: Any):
                if 'foobar' not in v:
                    raise ValueError('"foobar" not found in a')
                return v

        self.assertEqual(SimpleVal(a='this is foobar good').a, 'this is foobar good')
        with self.assertRaises(ValidationError) as ctx_sv:
            SimpleVal(a='snap')
        e0 = ctx_sv.exception.errors(include_url=False)[0]
        self.assertEqual((e0['type'], e0['loc'], e0['msg']), ('value_error', ('a',), 'Value error, "foobar" not found in a'))

        # test_model_validator_before (with optional info parameter) & test_model_validator_after
        tc = self

        class MVModel(BaseModel):
            x: int
            y: int

            @model_validator(mode='before')
            @classmethod
            def inc_before(cls, values: Any, info: Any) -> Any:
                tc.assertIsNone(info.context)
                if isinstance(values, dict):
                    return {'x': values['x'] + 1, 'y': values['y'] + 1}
                return values

            @model_validator(mode='after')
            def inc_after(self, info: Any) -> 'MVModel':
                tc.assertIsNone(info.context)
                self.x += 10
                return self

        self.assertEqual(MVModel(x=1, y=2).model_dump(), {'x': 12, 'y': 3})

        # test_serialize_extra_allow_subclass_1 & _2 (test_serialize.py)
        class ParentNoExtra(BaseModel):
            x: int

        class ChildAllowExtra(ParentNoExtra):
            model_config = ConfigDict(extra='allow')

        class Holder1(BaseModel):
            inner: ParentNoExtra

        h1 = Holder1(inner=ChildAllowExtra(x=1, y=2))
        self.assertEqual(h1.inner.y, 2)  # type: ignore[attr-defined]
        self.assertEqual(h1.model_dump(), {'inner': {'x': 1}})


class TestUpstreamPydanticTypeAdapterAndDatetime(unittest.TestCase):
    """Upstream tests from test_type_adapter.py and test_datetime.py."""

    def test_type_adapter_types_and_runtime_strict_override(self):
        class PydanticModel(BaseModel):
            x: int

        class StrictCollectionModel(BaseModel):
            items: List[int]
            scores: Dict[int, int]

        cases = [
            (PydanticModel, PydanticModel(x=1), PydanticModel(x=1)),
            (PydanticModel, {'x': 1}, PydanticModel(x=1)),
            (List[str], ['1', '2'], ['1', '2']),
            (Tuple[str], ('1',), ('1',)),
            (Tuple[str, int], ('1', 1), ('1', 1)),
            (Tuple[PydanticModel, int], ({'x': '3'}, '4'), (PydanticModel(x=3), 4)),
            (Tuple[PydanticModel, ...], ({'x': 5},), (PydanticModel(x=5),)),
            (Dict[str, int], {'foo': 123}, {'foo': 123}),
            (Union[int, str], 1, 1),
            (Union[int, str], '2', '2'),
            (Union[int, bool], '7', 7),
            (Union[PydanticModel, int, None], {'x': 9}, PydanticModel(x=9)),
            (Union[PydanticModel, int, None], None, None),
            (List[List[int]], [['1']], [[1]]),
        ]
        for tp, val, expected in cases:
            self.assertEqual(TypeAdapter(tp).validate_python(val), expected)

        self.assertIn('prefixItems', TypeAdapter(Tuple[str, int]).json_schema())
        self.assertIn('anyOf', TypeAdapter(Union[PydanticModel, int, None]).json_schema())

        for bad_tp, bad_in, exp_err_tp in (
            (Tuple[str, int], 123, 'tuple_type'),
            (Tuple[str, int], ('only_one',), 'missing'),
            (Tuple[str, int], ('a', 1, 2), 'too_long'),
            (Tuple[str, int], ('a', 'not_int'), 'int_parsing'),
            (Union[int, bool], 'neither', 'int_parsing'),
        ):
            with self.assertRaises(ValidationError) as ctx_t:
                TypeAdapter(bad_tp).validate_python(bad_in)
            self.assertEqual(ctx_t.exception.errors(include_url=False)[0]['type'], exp_err_tp)

        ta_coll = TypeAdapter(StrictCollectionModel)
        with self.assertRaises(ValidationError):
            ta_coll.validate_python({'items': ['1'], 'scores': {'2': '3'}}, strict=True)

        ta_int_model = TypeAdapter(PydanticModel)
        self.assertEqual(ta_int_model.validate_python({'x': '1'}, strict=False), PydanticModel(x=1))
        with self.assertRaises(ValidationError) as ctx_st:
            ta_int_model.validate_python({'x': '1'}, strict=True)
        self.assertEqual(
            ctx_st.exception.errors(include_url=False),
            [{'type': 'int_type', 'loc': ('x',), 'msg': 'Input should be a valid integer', 'input': '1'}],
        )

    def test_upstream_date_time_and_datetime_parsing(self):
        class DateModel(BaseModel):
            d: date

        valid_dates = [
            (1_493_942_400, date(2017, 5, 5)),
            (1_493_942_400_000, date(2017, 5, 5)),
            (0, date(1970, 1, 1)),
            ('2012-04-23', date(2012, 4, 23)),
            (b'2012-04-23', date(2012, 4, 23)),
            (date(2012, 4, 9), date(2012, 4, 9)),
            (datetime(2012, 4, 9, 0, 0), date(2012, 4, 9)),
        ]
        for raw_v, exp_d in valid_dates:
            self.assertEqual(DateModel(d=raw_v).d, exp_d)

        for bad_d in (datetime(2012, 4, 9, 12, 15), 'x20120423', '2012-04-56', float('inf'), float('nan')):
            with self.assertRaises(ValidationError):
                DateModel(d=bad_d)

        class TimeModel(BaseModel):
            d: time

        valid_times = [
            ('09:15:00', time(9, 15)),
            ('10:10', time(10, 10)),
            ('10:20:30.400', time(10, 20, 30, 400_000)),
            (b'10:20:30.400', time(10, 20, 30, 400_000)),
            (time(4, 8, 16), time(4, 8, 16)),
            ('11:05:00-05:30', time(11, 5, 0, tzinfo=_create_tz(-330))),
            ('11:05:00Z', time(11, 5, 0, tzinfo=UTC)),
            ('11:05:00+00:00', time(11, 5, 0, tzinfo=UTC)),
        ]
        for raw_t, exp_t in valid_times:
            self.assertEqual(TimeModel(d=raw_t).d, exp_t)

        for bad_t in ('xxx', '09:15:90', '11:05:00-25:00'):
            with self.assertRaises(ValidationError):
                TimeModel(d=bad_t)

        class DatetimeModel(BaseModel):
            dt: datetime

        valid_dts = [
            (1_494_012_444.883_309, datetime(2017, 5, 5, 19, 27, 24, 883_309, tzinfo=UTC)),
            (1_494_012_444, datetime(2017, 5, 5, 19, 27, 24, tzinfo=UTC)),
            (1_494_012_444_000, datetime(2017, 5, 5, 19, 27, 24, tzinfo=UTC)),
            ('2012-04-23T09:15:00', datetime(2012, 4, 23, 9, 15)),
            ('2012-04-23T09:15:00Z', datetime(2012, 4, 23, 9, 15, 0, 0, UTC)),
            ('2012-04-23T10:20:30.400+02:30', datetime(2012, 4, 23, 10, 20, 30, 400_000, _create_tz(150))),
            (b'2012-04-23T10:20:30.400-02:00', datetime(2012, 4, 23, 10, 20, 30, 400_000, _create_tz(-120))),
            (datetime(2017, 5, 5), datetime(2017, 5, 5)),
            (0, datetime(1970, 1, 1, 0, 0, 0, tzinfo=UTC)),
            ('1494012444', datetime(2017, 5, 5, 19, 27, 24, tzinfo=UTC)),
            (b'1494012444', datetime(2017, 5, 5, 19, 27, 24, tzinfo=UTC)),
        ]
        for raw_dt, exp_dt in valid_dts:
            self.assertEqual(DatetimeModel(dt=raw_dt).dt, exp_dt)

        for bad_dt in (1_549_316_052_104_324, float('inf'), float('-inf'), float('nan')):
            with self.assertRaises(ValidationError):
                DatetimeModel(dt=bad_dt)


if __name__ == '__main__':
    unittest.main()
