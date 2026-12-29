from collections import OrderedDict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
import decimal
import enum
import gc
import importlib.machinery
import json
import os
import sys
import types as _py_types
from typing import Any, ClassVar, Dict, Generic, List, Literal, Optional, Set, Tuple, TypeVar, Union
import unittest
from uuid import UUID
import weakref

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../')))

from maat import (  # noqa: E402
    BaseModel,
    ClassAdaptor,
    ConfigDict,
    Field,
    FieldInfo,
    Invalid,
    PydanticAdapter,
    TypeAdapter,
    ValidationError,
    collect_all_errors,
    field_validator,
    model_validator,
    pydantic_model,
    registered_transformation,
    scale,
    scale_class,
    to_instance,
    types,
    validate,
    validate_class,
)
from maat.adaptors import _pydantic_bridge as _pb  # noqa: E402
from maat.adaptors.pydantic import (  # noqa: E402
    BaseModel as SubBaseModel,
    ConfigDict as SubConfigDict,
    Field as SubField,
    PydanticAdapter as SubPydanticAdapter,
    TypeAdapter as SubTypeAdapter,
    ValidationError as SubValidationError,
    field_validator as sub_field_validator,
    model_validator as sub_model_validator,
    pydantic_model as sub_pydantic_model,
)


class TierColor(enum.Enum):
    RED = 'red'
    BLUE = 'blue'


class ToolLocation(BaseModel):
    """Geographic coordinates and city."""
    model_config: dict = ConfigDict(extra='forbid', str_strip_whitespace=True)
    city: str = Field(min_length=2, max_length=64, description='City name')
    lat: float = Field(ge=-90.0, le=90.0)
    lng: float = Field(gt=-180.0, lt=180.0)


class SearchHotelsTool(BaseModel):
    """Search available hotels for an AI travel assistant."""
    SCHEMA_VERSION: ClassVar[int] = 1
    request_id: UUID
    query: str = Field(min_length=1, max_length=120, pattern=r'^[A-Za-z0-9 ,.-]+$', description='Search query')
    guests: int = Field(default=2, gt=0, le=16, description='Number of guests')
    tier: Literal['budget', 'standard', 'luxury'] = 'standard'
    max_price: Optional[float] = Field(default=None, gt=0.0, allow_inf_nan=False)
    verified_only: bool = False
    tags: List[str] = Field(default_factory=lambda: ['hotel'], min_length=1, max_length=5)
    filters: dict = Field(default_factory=dict)
    extra_note: str = Field(optional=True, min_length=2)
    location: ToolLocation
    alternates: List[ToolLocation] = Field(default_factory=list)
    by_region: Dict[str, ToolLocation] = Field(optional=True)


class TestPydanticAdapter(unittest.TestCase):

    def setUp(self):
        self.uid = 'c9bf9e57-1685-4c89-bafb-ff5af830be8a'
        self.raw = {
            'request_id': self.uid,
            'query': 'Amsterdam canal hotel',
            'location': {'city': 'Amsterdam', 'lat': 52.3676, 'lng': 4.9041},
        }

    def test_exports_and_type_adapter_caching_and_gc(self):
        self.assertIs(BaseModel, SubBaseModel)
        self.assertIs(ConfigDict, SubConfigDict)
        self.assertIs(Field, SubField)
        self.assertIs(PydanticAdapter, SubPydanticAdapter)
        self.assertIs(TypeAdapter, SubTypeAdapter)
        self.assertIs(TypeAdapter, PydanticAdapter)
        self.assertIs(ValidationError, SubValidationError)
        self.assertIs(field_validator, sub_field_validator)
        self.assertIs(model_validator, sub_model_validator)
        self.assertIs(pydantic_model, sub_pydantic_model)
        self.assertTrue(issubclass(ValidationError, Invalid))
        self.assertTrue(issubclass(ValidationError, ValueError))

        ta1 = TypeAdapter(SearchHotelsTool)
        ta2 = PydanticAdapter(SearchHotelsTool)
        self.assertIs(ta1, ta2)

        def build_ephemeral():
            class EphemeralTool(BaseModel):
                x: int = Field(ge=1)

            inst = EphemeralTool(x=3)
            self.assertEqual(inst.model_dump(), {'x': 3})
            return weakref.ref(EphemeralTool)

        ref = build_ephemeral()
        gc.collect()
        self.assertIsNone(ref())

    def test_base_model_init_coercion_default_extra_ignore_and_dump_modes(self):
        # Default extra='ignore' silently drops extra AWS Lambda / webhook envelope keys
        t1 = SearchHotelsTool(**{**self.raw, 'lambda_envelope_key': 'ignored'})
        t2 = SearchHotelsTool.model_validate(self.raw)
        t3 = SearchHotelsTool.parse_obj(OrderedDict(self.raw))
        self.assertEqual(t1, t2)
        self.assertEqual(t2, t3)
        self.assertNotEqual(t1, {'not': 'a_model'})
        self.assertIn('SearchHotelsTool(', repr(t1))
        self.assertEqual(t1.request_id, UUID(self.uid))
        self.assertEqual(t1.guests, 2)
        self.assertEqual(t1.tier, 'standard')
        self.assertIs(t1.verified_only, False)
        self.assertIsNone(t1.max_price)
        self.assertEqual(t1.tags, ['hotel'])
        self.assertEqual(t1.filters, {})
        self.assertIs(type(t1.location), ToolLocation)
        self.assertEqual(t1.location.city, 'Amsterdam')
        self.assertIsNone(t1.model_extra)
        self.assertIn('query', t1.model_fields)

        # Re-validating an existing instance preserves model_fields_set
        reval = SearchHotelsTool.model_validate(t1)
        self.assertEqual(reval, t1)
        self.assertEqual(reval.model_fields_set, {'request_id', 'query', 'location'})

        # Python mode keeps UUID object; JSON mode serializes UUID to str
        unset_py = t1.model_dump(exclude_unset=True)
        self.assertEqual(unset_py['request_id'], UUID(self.uid))
        self.assertEqual(t1.model_dump(mode='json', exclude_unset=True), self.raw)

        no_none = t1.model_dump(mode='json', exclude_none=True)
        self.assertNotIn('max_price', no_none)
        self.assertIn('guests', no_none)

        no_defaults = t1.model_dump(exclude_defaults=True)
        self.assertNotIn('guests', no_defaults)
        self.assertNotIn('tier', no_defaults)
        self.assertNotIn('tags', no_defaults)
        self.assertIn('query', no_defaults)

        self.assertEqual(t1.model_dump(include={'query', 'guests'}), {'query': 'Amsterdam canal hotel', 'guests': 2})
        self.assertNotIn('filters', t1.model_dump(exclude={'filters', 'tags'}))
        self.assertEqual(t1.dict(mode='json', exclude_unset=True), self.raw)

        json_str = t1.model_dump_json(exclude_none=True)
        self.assertEqual(json.loads(json_str), no_none)
        self.assertEqual(t1.json(exclude_none=True), json_str)

        # model_validate_json / parse_raw (str, bytes, bytearray) including JSON integer -> float coercion!
        with_int_price = json.dumps({
            **self.raw,
            'max_price': 250,
            'alternates': [{'city': '  Delft  ', 'lat': 52, 'lng': 4}],
            'by_region': {'eu': {'city': 'Utrecht', 'lat': 52.09, 'lng': 5.12}},
        })
        parsed_price = SearchHotelsTool.model_validate_json(with_int_price)
        self.assertEqual(parsed_price.max_price, 250.0)
        self.assertIs(type(parsed_price.max_price), float)
        self.assertEqual(parsed_price.alternates[0].city, 'Delft')
        self.assertEqual(parsed_price.model_dump(mode='json')['by_region']['eu']['city'], 'Utrecht')
        self.assertEqual(SearchHotelsTool.model_validate_json(with_int_price.encode('utf-8')), parsed_price)
        self.assertEqual(SearchHotelsTool.parse_raw(bytearray(with_int_price.encode('utf-8'))), parsed_price)

        # model_copy / copy and model_construct / construct
        copied = t1.model_copy(update={'guests': 4}, deep=True)
        self.assertEqual(copied.guests, 4)
        self.assertEqual(t1.guests, 2)
        copied.tags.append('vip')
        self.assertEqual(t1.tags, ['hotel'])
        self.assertEqual(t1.copy(update={'tier': 'luxury'}).tier, 'luxury')

        constructed = SearchHotelsTool.model_construct(request_id=UUID(self.uid), query='Raw', guests=999)
        self.assertEqual(constructed.model_fields_set, {'request_id', 'query', 'guests'})
        self.assertEqual(SearchHotelsTool.construct(_fields_set={'query'}, query='Raw2').model_fields_set, {'query'})

    def test_1to1_pydantic_coercion_types_and_multi_error_nested_locs(self):
        class RichModel(BaseModel):
            model_config = ConfigDict(extra='forbid')
            s: str = Field(min_length=2, max_length=6, pattern=r'^[a-z]+$')
            i: int = Field(ge=2, le=20, multiple_of=2)
            f: float = Field(gt=0.0, lt=50.0, multiple_of=0.5)
            b: bool
            u: UUID
            dt: datetime
            d: date
            tm: time
            lit: Literal['x', 'y', 'z']
            col: TierColor = TierColor.RED
            any_v: Any = None
            items: List[int] = Field(min_length=1, max_length=2)
            uniq: Set[str] = Field(default_factory=set, max_length=2)
            pair: Tuple[int, ...] = Field(default=(), min_length=0, max_length=2)
            scores: Dict[str, int] = Field(default_factory=dict, max_length=2)
            loc: ToolLocation

        ok = RichModel.model_validate({
            's': b'hello',
            'i': 4.0,
            'f': '12.5',
            'b': 1,
            'u': b'550e8400-e29b-11d4-a716-446655440000',
            'dt': '2026-12-27T10:20:30Z',
            'd': datetime(2026, 12, 27, 0, 0),
            'tm': '09:15:00Z',
            'lit': 'y',
            'col': 'blue',
            'any_v': {'raw': 1},
            'items': ('10', True),
            'uniq': ['a', 'a', 'b'],
            'pair': ['1', 2],
            'scores': {'k1': '8'},
            'loc': {'city': 'Delft', 'lat': True, 'lng': '4.35'},
        })
        self.assertEqual(ok.s, 'hello')
        self.assertEqual(ok.i, 4)
        self.assertEqual(ok.b, True)
        self.assertEqual(ok.col, TierColor.BLUE)
        self.assertEqual(ok.items, [10, 1])
        self.assertEqual(ok.uniq, {'a', 'b'})
        self.assertEqual(ok.pair, (1, 2))
        self.assertEqual(ok.d, date(2026, 12, 27))
        dumped_json = ok.model_dump(mode='json')
        self.assertEqual(dumped_json['dt'], '2026-12-27T10:20:30Z')
        self.assertEqual(dumped_json['col'], 'blue')

        # Also test date -> datetime, epoch -> datetime, exact date/time objects, bool 0 / 'false'
        ok2 = RichModel.model_validate({
            's': 'ok',
            'i': '2',
            'f': 1.5,
            'b': 0,
            'u': UUID(self.uid),
            'dt': date(2026, 12, 27),
            'd': date(2026, 12, 27),
            'tm': time(8, 0),
            'lit': 'x',
            'col': TierColor.RED,
            'items': [2],
            'loc': ToolLocation(city='Haarlem', lat=52.38, lng=4.64),
        })
        self.assertIs(ok2.b, False)
        self.assertEqual(RichModel.model_validate({**ok2.model_dump(), 'dt': 1700000000, 'b': 'false'}).b, False)
        self.assertIs(TypeAdapter(bool).validate_python('true'), True)
        self.assertEqual(TypeAdapter(datetime).validate_python(datetime(2026, 1, 1)), datetime(2026, 1, 1))
        self.assertEqual(TypeAdapter(List[Optional[int]]).validate_python([1, None]), [1, None])

        # Multi-error collection across root + nested model + list + dict in one pass!
        with self.assertRaises(ValidationError) as ctx:
            RichModel.model_validate({
                's': 'A',
                'i': 5.5,
                'f': 60.0,
                'b': 2,
                'u': 'bad-uuid',
                'dt': 'bad-dt',
                'd': 'bad-date',
                'tm': 'bad-time',
                'lit': 'nope',
                'col': 'green',
                'items': [],
                'uniq': ['a', 'b', 'c'],
                'pair': 'not_a_list_or_tuple',  # str is not list/tuple/set
                'scores': {'k1': 'bad_int'},
                'loc': {'city': 'X', 'lat': -100.0, 'lng': 180.0, 'extra_loc': 1},
                'root_extra': 99,
            })
        err_shapes = [(e['type'], e['loc']) for e in ctx.exception.errors()]
        self.assertEqual(err_shapes, [
            ('string_too_short', ('s',)),
            ('int_from_float', ('i',)),
            ('less_than', ('f',)),
            ('bool_parsing', ('b',)),
            ('uuid_parsing', ('u',)),
            ('datetime_from_date_parsing', ('dt',)),
            ('date_from_datetime_parsing', ('d',)),
            ('time_parsing', ('tm',)),
            ('literal_error', ('lit',)),
            ('enum', ('col',)),
            ('too_short', ('items',)),
            ('too_long', ('uniq',)),
            ('tuple_type', ('pair',)),
            ('int_parsing', ('scores', 'k1')),
            ('string_too_short', ('loc', 'city')),
            ('greater_than_equal', ('loc', 'lat')),
            ('less_than', ('loc', 'lng')),
            ('extra_forbidden', ('loc', 'extra_loc')),
            ('extra_forbidden', ('root_extra',)),
        ])
        self.assertEqual(ctx.exception.error_count(), len(err_shapes))
        no_ctx = ctx.exception.errors(include_context=False, include_input=False)
        self.assertNotIn('ctx', no_ctx[0])
        self.assertNotIn('input', no_ctx[0])
        self.assertIsInstance(json.loads(ctx.exception.json()), list)

    def test_remaining_scalar_and_container_error_branches(self):
        # Cover remaining scalar/container error codes (string_unicode, string_too_long, pattern,
        # finite_number, float_parsing, float_type, bool_type, uuid_type, datetime_type,
        # date_from_datetime_inexact, date_type, time_type, multiple_of, set_type, list_type, dict_type, dict bounds/key)
        self.assertEqual(TypeAdapter(Literal['only']).json_schema(), {'const': 'only', 'type': 'string'})
        self.assertEqual(TypeAdapter(Literal[1, 2]).json_schema(), {'enum': [1, 2], 'type': 'integer'})
        self.assertEqual(TypeAdapter(Literal[1, 2.5]).json_schema(), {'enum': [1, 2.5], 'type': 'number'})
        self.assertEqual(TypeAdapter(Literal[True, False]).json_schema(), {'enum': [True, False], 'type': 'boolean'})

        for tp, bad_val, expected_type in [
            (str, b'\xff\xfe', 'string_unicode'),
            (str, 123, 'string_type'),
            (int, float('inf'), 'finite_number'),
            (int, 'not_int', 'int_parsing'),
            (int, [], 'int_type'),
            (float, 'not_float', 'float_parsing'),
            (float, [], 'float_type'),
            (bool, 'not_bool', 'bool_parsing'),
            (bool, [], 'bool_type'),
            (UUID, 123, 'uuid_type'),
            (datetime, [], 'datetime_type'),
            (date, datetime(2026, 12, 27, 5, 0), 'date_from_datetime_inexact'),
            (date, [], 'date_type'),
            (time, [], 'time_type'),
            (Literal['only'], 'other', 'literal_error'),
            (List[int], 123, 'list_type'),
            (List[int], ['bad'], 'int_parsing'),
            (Set[int], 123, 'set_type'),
            (Dict[int, int], 123, 'dict_type'),
            (Dict[int, int], {'bad_k': 1}, 'int_parsing'),
        ]:
            with self.assertRaises(ValidationError) as ctx:
                TypeAdapter(tp).validate_python(bad_val)
            self.assertEqual(ctx.exception.errors()[0]['type'], expected_type)

        class BoundsCheck(BaseModel):
            s: str = Field(max_length=3, pattern=r'^[a-z]+$', choices=['abc', 'def'])
            i: int = Field(le=5, multiple_of=2, choices=[2, 4])
            f: float = Field(allow_inf_nan=False, multiple_of=0.5)
            d_box: Dict[str, int] = Field(min_length=1, max_length=1)

        self.assertEqual(BoundsCheck.model_json_schema()['properties']['s']['enum'], ['abc', 'def'])
        for payload, exp_tp in [
            ({'s': 'abcd', 'i': 2, 'f': 1.0, 'd_box': {'a': 1}}, 'string_too_long'),
            ({'s': 'AB', 'i': 2, 'f': 1.0, 'd_box': {'a': 1}}, 'string_pattern_mismatch'),
            ({'s': 'xyz', 'i': 2, 'f': 1.0, 'd_box': {'a': 1}}, 'literal_error'),
            ({'s': 'abc', 'i': 8, 'f': 1.0, 'd_box': {'a': 1}}, 'less_than_equal'),
            ({'s': 'abc', 'i': 3, 'f': 1.0, 'd_box': {'a': 1}}, 'multiple_of'),
            ({'s': 'abc', 'i': 2, 'f': float('nan'), 'd_box': {'a': 1}}, 'finite_number'),
            ({'s': 'abc', 'i': 2, 'f': 1.0, 'd_box': {}}, 'too_short'),
            ({'s': 'abc', 'i': 2, 'f': 1.0, 'd_box': {'a': 1, 'b': 2}}, 'too_long'),
        ]:
            with self.assertRaises(ValidationError) as ctx_b:
                BoundsCheck.model_validate(payload)
            self.assertEqual(ctx_b.exception.errors()[0]['type'], exp_tp)

        # Missing required key, non-dict input, bad JSON, bad JSON input type
        with self.assertRaises(ValidationError) as ctx_missing:
            SearchHotelsTool.model_validate({'query': 'Hotel', 'max_price': None, 'location': 'not_a_dict'})
        self.assertEqual(ctx_missing.exception.errors()[0]['type'], 'missing')
        self.assertEqual(ctx_missing.exception.errors()[-1], {
            'type': 'model_type',
            'loc': ('location',),
            'msg': 'Input should be a valid dictionary or instance of ToolLocation',
            'input': 'not_a_dict',
        })

        # Re-validating an invalid model_construct instance hits _is_plain_instance inside _collect_errors
        bad_constructed = ToolLocation.model_construct(city='X', lat=0.0, lng=0.0)
        with self.assertRaises(ValidationError):
            ToolLocation.model_validate(bad_constructed)

        with self.assertRaises(ValidationError) as ctx_nondict:
            SearchHotelsTool.model_validate([1, 2, 3])
        self.assertEqual(ctx_nondict.exception.errors()[0]['type'], 'model_type')

        with self.assertRaises(ValidationError) as ctx_bad_json:
            SearchHotelsTool.model_validate_json('{bad json')
        self.assertEqual(ctx_bad_json.exception.errors()[0]['type'], 'json_invalid')

        with self.assertRaises(ValidationError) as ctx_bad_json_type:
            SearchHotelsTool.model_validate_json(12345)  # type: ignore[arg-type]
        self.assertEqual(ctx_bad_json_type.exception.errors()[0]['type'], 'json_type')

    def test_config_dict_strict_frozen_allow_aliases_and_v1_config(self):
        class StrictFrozen(BaseModel):
            model_config = ConfigDict(strict=True, extra='forbid', frozen=True)
            i: int
            f: float
            b: bool
            s: str
            lst: List[int]

        sf = StrictFrozen(i=1, f=2, b=True, s='ok', lst=[1, 2])
        self.assertEqual(sf.f, 2.0)
        with self.assertRaises(ValidationError) as ctx_frz:
            sf.i = 99
        self.assertEqual(ctx_frz.exception.errors()[0]['type'], 'frozen_instance')

        for bad_sf, exp_tp in [
            ({'i': '1', 'f': 2.0, 'b': True, 's': 'ok', 'lst': [1]}, 'int_type'),
            ({'i': 1, 'f': '2.0', 'b': True, 's': 'ok', 'lst': [1]}, 'float_type'),
            ({'i': 1, 'f': 2.0, 'b': 1, 's': 'ok', 'lst': [1]}, 'bool_type'),
            ({'i': 1, 'f': 2.0, 'b': True, 's': b'no', 'lst': [1]}, 'string_type'),
            ({'i': 1, 'f': 2.0, 'b': True, 's': 'ok', 'lst': (1,)}, 'list_type'),
        ]:
            with self.assertRaises(ValidationError) as ctx_sf:
                StrictFrozen.model_validate(bad_sf)
            self.assertEqual(ctx_sf.exception.errors()[0]['type'], exp_tp)

        # extra='allow' + alias + populate_by_name / validate_by_name + v1 Config class
        class V1ConfiguredModel(BaseModel):
            class Config:
                extra = 'allow'
                allow_population_by_field_name = True
                anystr_strip_whitespace = True

            item_id: int = Field(alias='itemId')
            label: str = 'default'

        v1m = V1ConfiguredModel.model_validate({'item_id': '7', 'label': '  hi  ', 'extra_field': UUID(self.uid)})
        self.assertEqual(v1m.item_id, 7)
        self.assertEqual(v1m.label, 'hi')
        self.assertEqual(v1m.model_extra, {'extra_field': UUID(self.uid)})
        self.assertEqual(v1m.model_dump(by_alias=True, mode='json'), {
            'itemId': 7,
            'label': 'hi',
            'extra_field': self.uid,
        })
        sch_allow = V1ConfiguredModel.model_json_schema(by_alias=True)
        self.assertIs(sch_allow['additionalProperties'], True)
        self.assertIn('itemId', sch_allow['properties'])

        class ValidateByNameModel(BaseModel):
            model_config = ConfigDict(validate_by_name=True, extra='forbid')
            user_name: str = Field(alias='userName', min_length=2)

        self.assertEqual(ValidateByNameModel(user_name='Bo').user_name, 'Bo')
        with self.assertRaises(ValidationError) as ctx_alias_err:
            ValidateByNameModel.model_validate({'userName': 'X', 'extra_bad': 1})
        self.assertEqual(ctx_alias_err.exception.errors()[0]['loc'], ('userName',))
        self.assertEqual(ctx_alias_err.exception.errors()[1]['type'], 'extra_forbidden')

    def test_field_validator_and_model_validator_before_and_after(self):
        # @field_validator (before & after) and @model_validator (before & after)
        class HookedOrder(BaseModel):
            code: str
            low: int
            high: int

            @model_validator(mode='before')
            def unpack_csv(cls, data):
                if isinstance(data, str):
                    c, lo, hi = data.split(':')
                    return {'code': c, 'low': lo, 'high': hi}
                if data == -1:
                    raise ValueError('negative sentinel rejected')
                return data

            @field_validator('code', mode='before')
            def strip_prefix(cls, v):
                if v == 'ERR_BEFORE':
                    raise ValueError('blocked before')
                return v.strip() if isinstance(v, str) else v

            @field_validator('code', mode='after')
            @classmethod
            def enforce_upper(cls, v: str) -> str:
                assert len(v) >= 2, 'too short in validator'
                return v.upper()

            @model_validator(mode='after')
            def verify_bounds(self):
                if self.low > self.high:
                    raise ValueError('low > high')
                return self

        ho = HookedOrder.model_validate('  ab : 2 : 9 ')
        self.assertEqual(ho.model_dump(), {'code': 'AB', 'low': 2, 'high': 9})

        for bad_ho, exp_tp, exp_loc in [
            (-1, 'value_error', ()),
            ({'code': 'ERR_BEFORE', 'low': 1, 'high': 2}, 'value_error', ('code',)),
            ({'code': 'a', 'low': 1, 'high': 2}, 'assertion_error', ('code',)),
            ({'code': 'ok', 'low': 9, 'high': 2}, 'value_error', ()),
        ]:
            with self.assertRaises(ValidationError) as ctx_ho:
                HookedOrder.model_validate(bad_ho)
            e0 = ctx_ho.exception.errors()[0]
            self.assertEqual((e0['type'], e0['loc']), (exp_tp, exp_loc))
            self.assertIsInstance(json.loads(ctx_ho.exception.json()), list)

    def test_delegating_validators_nested_error_propagation(self):
        # Nested ValidationError propagation from inside field_validator / model_validator
        class DelegatingHooks(BaseModel):
            raw_loc: Any

            @model_validator(mode='before')
            def check_before_delegated(cls, data):
                if data == 'bad_delegate':
                    ToolLocation.model_validate({'city': 'X', 'lat': 0, 'lng': 0})
                return data

            @field_validator('raw_loc', mode='after')
            def parse_loc(cls, v):
                return ToolLocation.model_validate(v)

        with self.assertRaises(ValidationError):
            DelegatingHooks.model_validate('bad_delegate')
        with self.assertRaises(ValidationError):
            DelegatingHooks.model_validate({'raw_loc': {'city': 'X', 'lat': 0, 'lng': 0}})

    def test_json_schema_tool_schema_and_standalone_type_adapter(self):
        schema = SearchHotelsTool.model_json_schema()
        self.assertEqual(SearchHotelsTool.schema(), schema)
        self.assertEqual(json.loads(SearchHotelsTool.schema_json()), schema)

        self.assertEqual(schema['title'], 'SearchHotelsTool')
        self.assertEqual(schema['type'], 'object')
        self.assertNotIn('additionalProperties', schema)  # default extra='ignore' omits additionalProperties
        self.assertIs(ToolLocation.model_json_schema()['additionalProperties'], False)
        self.assertIn('Search available hotels', schema['description'])
        self.assertEqual(set(schema['required']), {'request_id', 'query', 'location'})

        props = schema['properties']
        self.assertEqual(props['request_id'], {'type': 'string', 'format': 'uuid', 'title': 'Request Id'})
        self.assertEqual(props['query']['minLength'], 1)
        self.assertEqual(props['query']['maxLength'], 120)
        self.assertEqual(props['query']['pattern'], r'^[A-Za-z0-9 ,.-]+$')
        self.assertEqual(props['guests']['exclusiveMinimum'], 0)
        self.assertEqual(props['guests']['maximum'], 16)
        self.assertEqual(props['tier'], {'enum': ['budget', 'standard', 'luxury'], 'type': 'string', 'default': 'standard', 'title': 'Tier'})
        self.assertIn('anyOf', props['max_price'])
        self.assertEqual(props['tags']['minItems'], 1)
        self.assertEqual(props['tags']['maxItems'], 5)
        self.assertEqual(props['alternates']['items'], {'$ref': '#/$defs/ToolLocation'})
        self.assertEqual(props['by_region']['additionalProperties'], {'$ref': '#/$defs/ToolLocation'})
        self.assertEqual(schema['$defs']['ToolLocation']['title'], 'ToolLocation')

        # Strict OpenAI / MCP function-calling tool schema always sets additionalProperties=False
        tool_def = SearchHotelsTool.model_tool_schema()
        self.assertEqual(tool_def['type'], 'function')
        self.assertEqual(tool_def['function']['name'], 'SearchHotelsTool')
        self.assertIs(tool_def['function']['parameters']['additionalProperties'], False)
        self.assertIs(tool_def['function']['strict'], True)

        custom_tool_def = TypeAdapter(SearchHotelsTool).tool_schema(name='find_hotels', description='Custom desc')
        self.assertEqual(custom_tool_def['function']['name'], 'find_hotels')
        self.assertEqual(custom_tool_def['function']['description'], 'Custom desc')

        mf = SearchHotelsTool.model_fields
        self.assertIsInstance(mf['query'], FieldInfo)
        self.assertTrue(mf['query'].is_required())
        self.assertFalse(mf['guests'].is_required())
        self.assertFalse(mf['extra_note'].is_required())

        # Standalone TypeAdapter for List[Model], Dict[str, Model], Set[str], scalar types
        ta_list_loc = TypeAdapter(List[ToolLocation])
        locs = ta_list_loc.validate_json('[{"city": "Delft", "lat": 52.0, "lng": 4.3}]')
        self.assertEqual(locs[0].city, 'Delft')
        self.assertEqual(ta_list_loc.dump_python(locs, mode='json'), [{'city': 'Delft', 'lat': 52.0, 'lng': 4.3}])
        self.assertEqual(ta_list_loc.json_schema()['type'], 'array')

        ta_map_loc = TypeAdapter(Dict[str, ToolLocation])
        mlocs = ta_map_loc.validate_python({'nl': {'city': 'Delft', 'lat': 52.0, 'lng': 4.3}})
        self.assertEqual(ta_map_loc.dump_python(mlocs, mode='json')['nl']['city'], 'Delft')

        ta_opt_loc = TypeAdapter(Optional[ToolLocation])
        self.assertIsNone(ta_opt_loc.validate_python(None))
        opt_inst = ta_opt_loc.validate_python({'city': 'Delft', 'lat': 52.0, 'lng': 4.3})
        self.assertEqual(ta_opt_loc.dump_python(opt_inst, mode='json')['city'], 'Delft')
        with self.assertRaises(ValidationError):
            ta_opt_loc.validate_python({'city': 'X', 'lat': 52.0, 'lng': 4.3})

        ta_set = TypeAdapter(Set[int])
        self.assertIs(ta_set.json_schema()['uniqueItems'], True)
        self.assertEqual(ta_set.validate_strings(['1', '2']), {1, 2})
        self.assertEqual(json.loads(ta_set.dump_json({1})), [1])

    def test_plain_classes_dataclasses_maat_interop_and_fastapi_hooks(self):
        registered_transformation['trim_lower'] = lambda s: s.strip().lower()
        types['custom_code'] = lambda val, key=None, **kw: val if str(val).startswith('C') else (_ for _ in ()).throw(Invalid('bad custom_code'))
        try:
            @dataclass
            class PlainEventDC:
                name: str = Field(min_length=2)
                count: int = Field(ge=1)
                active: bool = True
                created_at: datetime = Field(default_factory=lambda: datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc))
                items: List[str] = Field(default_factory=list)

            ta = TypeAdapter(PlainEventDC)
            ev = ta.validate_strings({
                'name': 'Deploy',
                'count': '5',
                'active': 'false',
                'created_at': '2026-12-26T10:30:00Z',
            })
            self.assertEqual(ev.count, 5)
            self.assertIs(ev.active, False)
            self.assertEqual(ta.dump_python(ev, mode='json')['created_at'], '2026-12-26T10:30:00Z')
            self.assertEqual(ta.validate_json(ta.dump_json(ev)), ev)
            with self.assertRaises(ValidationError):
                ta.validate_strings('not_a_dict')  # type: ignore[arg-type]

            @pydantic_model
            @dataclass
            class WeatherToolArgs:
                """Fetch live weather for a city."""
                city: str = Field(min_length=2, title='City', examples=['Amsterdam'])
                units: TierColor = TierColor.RED

            w = WeatherToolArgs.model_validate_json('{"city": "Delft"}')
            self.assertEqual(w.model_dump(exclude_unset=True), {'city': 'Delft'})
            w_js = WeatherToolArgs.model_json_schema()
            self.assertEqual(w_js['properties']['city']['title'], 'City')
            self.assertEqual(w_js['properties']['units']['default'], 'red')

            @pydantic_model
            class PlainToolArgs:
                limit: int = Field(default=10, ge=1, le=100)
                slug: str = {'pre_transform': 'trim_lower', 'default': 'main'}
                code: 'custom_code' = 'C1'  # noqa: F821
                tags: List[str] = ['v1']

            p = PlainToolArgs(limit=25, slug='  API  ')
            p.limit = 30
            self.assertEqual(p.slug, 'api')
            self.assertEqual(p.limit, 30)
            self.assertEqual(PlainToolArgs.__get_pydantic_json_schema__(None, None), PlainToolArgs.model_json_schema())
            with self.assertRaises(ValidationError) as ctx_cc:
                PlainToolArgs(code='BAD')
            self.assertEqual(ctx_cc.exception.errors()[0]['loc'], ('code',))

            # Inheritance, Annotated metadata, and pre-compiled ClassAdaptor interoperability
            class SubLocation(ToolLocation):
                __private_hint: int = 0
                floor: int = Field(default=1, ge=0)
                sub_tags: List[str] = Field(default_factory=list)

            class BuildingWithSub(BaseModel):
                loc: SubLocation

            self.assertEqual(BuildingWithSub(loc={'city': 'Rotterdam', 'lat': 51.92, 'lng': 4.47}).loc.sub_tags, [])

            class SubIgnoreExtra(BaseModel):
                city: str = Field(min_length=2)

            class ParentWithSubIgnore(BaseModel):
                sub: SubIgnoreExtra
                opt_sub: Optional[SubIgnoreExtra] = None

            self.assertEqual(ParentWithSubIgnore(sub={'city': 'Delft', 'ignored_sub_extra': 1}).sub.city, 'Delft')
            self.assertEqual(ParentWithSubIgnore(sub=SubIgnoreExtra(city='Delft')).sub.city, 'Delft')

            class CustomCodeType:
                pass

            types['CustomCodeType'] = types['custom_code']

            class ClassCustomHolder(BaseModel):
                c: CustomCodeType

            self.assertEqual(ClassCustomHolder(c='C9').c, 'C9')
            types.pop('CustomCodeType', None)

            class V1OrmModel(BaseModel):
                class Config:
                    orm_mode = True

                x: int

            class PlainBox:
                x: int

            class ForeignObj:
                def __init__(self):
                    self.x = 19

            self.assertEqual(V1OrmModel.model_validate(ForeignObj()).x, 19)
            self.assertEqual(TypeAdapter(PlainBox).validate_python(ForeignObj()).x, 19)

            class PreCompiledTool:
                retries: int = {'min_amount': 0, 'default': 2}
                items: List[str] = ['a']

            ClassAdaptor(PreCompiledTool)
            ta_pre = TypeAdapter(PreCompiledTool)
            self.assertEqual(ta_pre.model_fields['retries'].default, 2)
            self.assertEqual(ta_pre.validate_python({}).items, ['a'])

            if sys.version_info >= (3, 9):
                from typing import Annotated

                class AnnModel(BaseModel):
                    x: Annotated[int, {'ge': 5}]

                self.assertEqual(AnnModel(x=6).x, 6)

            if sys.version_info >= (3, 10):
                @pydantic_model
                @dataclass(slots=True)
                class SlottedToolArgs:
                    model_config = ConfigDict(extra='allow')
                    code: int = Field(ge=1)

                st = SlottedToolArgs(code=10, extra_slot_ignored=1)
                self.assertEqual(st.code, 10)
                self.assertEqual(st.model_fields_set, {'code'})
                self.assertEqual(SlottedToolArgs.model_validate(st).code, 10)
                self.assertEqual(SlottedToolArgs.model_construct(code=99).code, 99)

            with self.assertRaises(TypeError):
                class UnsupportedComplex(BaseModel):
                    z: complex

                TypeAdapter(UnsupportedComplex)

            with self.assertRaises(TypeError):
                class RawSlotted:
                    __slots__ = ('a',)
                    a: int

                TypeAdapter(RawSlotted)
        finally:
            registered_transformation.pop('trim_lower', None)
            types.pop('custom_code', None)

    def test_fastapi_pydantic_core_hooks_and_error_translation(self):
        @pydantic_model
        class HookArgs:
            limit: int = Field(default=10, ge=1, le=100)

        # Simulate FastAPI / pydantic_core hook invocation (both direct and custom error fallback)
        class FakeCoreSchemaModule:
            @staticmethod
            def dict_schema():
                return {'type': 'dict'}

            @staticmethod
            def plain_serializer_function_ser_schema(fn, return_schema=None):
                return {'ser_fn': fn, 'return_schema': return_schema}

            @staticmethod
            def no_info_plain_validator_function(fn, serialization=None):
                return {'type': 'function-plain', 'fn': fn, 'serialization': serialization}

        class FakePCError(Exception):
            def __init__(self, title, errs):
                self.title = title
                self.errs = errs

        class FakeValidationErrorCls:
            @staticmethod
            def from_exception_data(title, line_errors):
                if line_errors and isinstance(line_errors[0]['type'], str) and line_errors[0]['type'] == 'trigger_fallback':
                    raise KeyError('unknown error code')
                return FakePCError(title, line_errors)

        class FakePydanticCorePkg:
            core_schema = FakeCoreSchemaModule
            ValidationError = FakeValidationErrorCls
            PydanticCustomError = staticmethod(lambda tp, msg: (tp, msg))

        saved = sys.modules.get('pydantic_core')
        sys.modules['pydantic_core'] = FakePydanticCorePkg  # type: ignore[assignment]
        try:
            hook_schema = HookArgs.__get_pydantic_core_schema__(HookArgs, None)
            validated_via_hook = hook_schema['fn']({'limit': 50})
            self.assertEqual(validated_via_hook.limit, 50)
            self.assertEqual(hook_schema['serialization']['ser_fn'](validated_via_hook)['limit'], 50)
            with self.assertRaises(FakePCError):
                hook_schema['fn']({'limit': 0})

            from maat.adaptors.pydantic import _to_pydantic_core_error
            fb_err = _to_pydantic_core_error(FakePydanticCorePkg, 'Demo', [{'type': 'trigger_fallback', 'loc': ('x',), 'msg': 'custom'}])
            self.assertIsInstance(fb_err, FakePCError)
        finally:
            if saved is None:
                sys.modules.pop('pydantic_core', None)
            else:
                sys.modules['pydantic_core'] = saved

    def test_decimal_timedelta_nonetype_and_iso_edge_cases(self):
        self.assertEqual(TypeAdapter(decimal.Decimal).validate_python(decimal.Decimal('2.5')), decimal.Decimal('2.5'))
        self.assertEqual(TypeAdapter(decimal.Decimal).validate_python(3), decimal.Decimal(3))
        self.assertEqual(TypeAdapter(decimal.Decimal).validate_python(1.25), decimal.Decimal('1.25'))
        for bad_dec in (float('inf'), 'NaN', 'bad-dec', []):
            with self.assertRaises(ValidationError):
                TypeAdapter(decimal.Decimal).validate_python(bad_dec)

        td_ta = TypeAdapter(timedelta)
        self.assertEqual(td_ta.validate_python(timedelta(seconds=5)), timedelta(seconds=5))
        self.assertEqual(td_ta.validate_python('00:00:45'), timedelta(seconds=45))
        self.assertEqual(td_ta.validate_python('-P1DT2H3M4.5S'), timedelta(seconds=-(86400 + 7200 + 180 + 4.5)))
        self.assertEqual(td_ta.dump_python(timedelta(seconds=15), mode='json'), 'PT15S')
        for bad_td in ('45', 'P', 'not-a-td', []):
            with self.assertRaises(ValidationError):
                td_ta.validate_python(bad_td)

        class _SmallIntEnum(enum.IntEnum):
            ONE = 1

        with self.assertRaises(ValidationError):
            TypeAdapter(type(None)).validate_python(1)
        self.assertEqual(TypeAdapter(datetime).validate_python('2020-01-02'), datetime(2020, 1, 2))
        self.assertEqual(TypeAdapter(Dict[int, Any]).validate_python({'1': {'raw': 1}}), {1: {'raw': 1}})
        for tp, bad_val in (
            (datetime, '2020-02-30T00:00:00'),
            (time, 90000),
            (time, '12:00:00+29:00'),
            (_SmallIntEnum, '99'),
            (Union[list, int], 'neither'),
        ):
            with self.assertRaises(ValidationError):
                TypeAdapter(tp).validate_python(bad_val)

        if sys.version_info >= (3, 9):
            from typing import Annotated
            ta_u = TypeAdapter(Union[Annotated[int, Field(gt=10)], float])
            self.assertEqual(ta_u.validate_python(5), 5.0)

    def test_generics_validators_error_json_and_field_info_helpers(self):
        U = TypeVar('U')

        class Box(BaseModel, Generic[U]):
            items: List[U]
            opt: Optional[U] = None
            fixed: int = 1

        BoxInt1 = Box[int]
        BoxInt2 = Box[int]
        self.assertIs(BoxInt1, BoxInt2)
        b = BoxInt1(items=['1', '2'], opt='3')
        self.assertEqual((b.items, b.opt, b.fixed), ([1, 2], 3, 1))
        if sys.version_info >= (3, 9):
            class Py39Gen(BaseModel, Generic[U]):
                xs: list[U]

            self.assertEqual(Py39Gen[int](xs=['4']).xs, [4])

        class HookFailures(BaseModel):
            model_config = ConfigDict(from_attributes=True)
            x: int = Field(default=1, ge=0)
            y: int = Field(default_factory=lambda: 2)

            @field_validator('x', mode='wrap')
            @classmethod
            def bad_field_wrap(cls, v, handler):
                if v == -999:
                    raise ValueError('bad wrap value')
                if v == -888:
                    return handler('not_int')
                return handler(v)

            @model_validator(mode='wrap')
            @classmethod
            def bad_model_wrap(cls, data, handler):
                if isinstance(data, dict) and data.get('boom'):
                    raise ValueError('model wrap boom')
                return handler(data)

        self.assertEqual(HookFailures.model_validate_strings({'x': '7'}).x, 7)
        self.assertEqual(TypeAdapter(int).validate_strings('8'), 8)
        for bad_kw in ({'x': -999}, {'x': -888}, {'boom': True, 'x': 1}):
            with self.assertRaises(ValidationError):
                HookFailures(**bad_kw)
        with self.assertRaises(ValidationError) as ctx_attr:
            HookFailures.model_validate([1, 2, 3])
        self.assertEqual(ctx_attr.exception.errors()[0]['type'], 'model_attributes_type')

        class TwoFieldAttr(BaseModel):
            model_config = ConfigDict(from_attributes=True)
            a: int
            b: int

        class BadObj:
            a = 'bad'
            b = 'bad'

        with self.assertRaises(ValidationError) as ctx_attr_err:
            TwoFieldAttr.model_validate(BadObj())
        self.assertEqual(len(ctx_attr_err.exception.errors()), 2)
        with self.assertRaises(ValidationError) as ctx_not_obj:
            TwoFieldAttr.model_validate([1, 2])
        self.assertEqual(ctx_not_obj.exception.errors()[0]['type'], 'model_attributes_type')

        with self.assertRaises(ValidationError) as ctx_jtype:
            HookFailures.model_validate_json(123)  # type: ignore[arg-type]
        self.assertEqual(ctx_jtype.exception.errors()[0]['type'], 'json_type')

        ve = ValidationError('msg', [{'type': 't', 'loc': ('x',), 'msg': 'm', 'input': {'inf': float('inf'), 'obj': object()}}])
        self.assertIn('"inf"', ve.json())

        fi_x = HookFailures.model_fields['x']
        fi_y = HookFailures.model_fields['y']
        self.assertIsNone(fi_x.default_factory)
        self.assertTrue(callable(fi_y.default_factory))
        self.assertEqual(fi_x.get_default(), 1)
        self.assertEqual(fi_y.get_default(call_default_factory=True), 2)
        self.assertEqual(fi_y.metadata, [])
        self.assertEqual(len(fi_x.metadata), 1)

        class PlainConstruct(BaseModel):
            a: int = 1

        pc = PlainConstruct.model_construct(extra_raw=9)
        self.assertEqual(pc.__dict__['extra_raw'], 9)
        raw_untracked = object.__new__(PlainConstruct)
        raw_untracked.__dict__['a'] = 5
        self.assertEqual(raw_untracked.model_fields_set, {'a'})

    def test_simulated_pydantic_import_bridge_and_wrap_core_schema(self):
        saved_pyd = sys.modules.get('pydantic')
        saved_pc = sys.modules.get('pydantic_core')
        saved_installed = _pb._BRIDGE_STATE['installed']

        class FakeModelMeta(type):
            __subclasscheck__ = type.__subclasscheck__
            __instancecheck__ = type.__instancecheck__

        class FakePydBaseModel(metaclass=FakeModelMeta):
            pass

        fake_pyd = _py_types.ModuleType('pydantic')
        fake_pyd.BaseModel = FakePydBaseModel  # type: ignore[attr-defined]
        fake_pyd.Field = lambda **kw: ('pyd_field', kw)  # type: ignore[attr-defined]

        class FakeWrapCS:
            @staticmethod
            def dict_schema():
                return {'type': 'dict'}

            @staticmethod
            def model_fields_schema(fields, model_name='', from_attributes=False):
                return {'type': 'model-fields', 'from_attributes': from_attributes}

            @staticmethod
            def plain_serializer_function_ser_schema(fn, return_schema=None, info_arg=False):
                return {'ser': fn, 'info_arg': info_arg}

            @staticmethod
            def with_info_wrap_validator_function(fn, inner, ref=None, serialization=None):
                return {'fn': fn, 'inner': inner, 'ref': ref, 'serialization': serialization}

        fake_pc = _py_types.ModuleType('pydantic_core')
        fake_pc.PydanticUndefined = '<undef>'  # type: ignore[attr-defined]
        fake_pc.core_schema = FakeWrapCS  # type: ignore[attr-defined]

        class FakeLoader:
            def exec_module(self, mod):
                mod.BaseModel = FakePydBaseModel
                mod.Field = fake_pyd.Field

        class FakeFinder:
            def find_spec(self, fullname, path, target=None):
                if fullname == 'pydantic':
                    return importlib.machinery.ModuleSpec('pydantic', FakeLoader())
                return None

        finder = FakeFinder()
        hook = _pb._PydanticImportHook(BaseModel)
        sys.meta_path.insert(0, finder)
        try:
            _pb._BRIDGE_STATE['installed'] = False
            spec = hook.find_spec('pydantic', None)
            self.assertIsNotNone(spec)
            mod = _py_types.ModuleType('pydantic')
            spec.loader.exec_module(mod)  # type: ignore[union-attr]
            self.assertTrue(issubclass(BaseModel, FakePydBaseModel))

            sys.modules['pydantic'] = fake_pyd
            sys.modules['pydantic_core'] = fake_pc

            class BridgedModel(BaseModel):
                a: int = Field(ge=1)
                b: str

            self.assertTrue(isinstance(BridgedModel(a=1, b='ok'), FakePydBaseModel))
            self.assertEqual(BridgedModel.model_fields['b'].get_default(), '<undef>')
            self.assertEqual(BridgedModel.model_fields['a'].metadata, [('pyd_field', {'ge': 1})])

            cs_dict = BridgedModel.__get_pydantic_core_schema__(BridgedModel, None)

            class SrcObj:
                a = 3
                b = 'hi'

            res = cs_dict['fn'](SrcObj(), lambda v: v, None)
            self.assertEqual((res.a, res.b), (3, 'hi'))
        finally:
            sys.meta_path.remove(finder)
            _pb._BRIDGE_STATE['installed'] = saved_installed
            if saved_pyd is None:
                sys.modules.pop('pydantic', None)
            else:
                sys.modules['pydantic'] = saved_pyd
            if saved_pc is None:
                sys.modules.pop('pydantic_core', None)
            else:
                sys.modules['pydantic_core'] = saved_pc

    def test_maat_handle_all_errors_and_collect_all_errors(self):
        schema = {
            'id': {'type': 'int', 'min_amount': 1},
            'name': {'type': 'str', 'min_length': 2},
            'opt': {'type': 'str', 'optional': True},
            'def_v': {'type': 'int', 'default': 10},
            'null_v': {'type': 'str', 'nullable': True},
            'tags': {'type': 'list', 'nested': {'type': 'int'}},
            'skipped_tags': {'type': 'list', 'skip_failed': True, 'nested': {'type': 'int'}},
            'addr': {'type': 'dict', 'nested': {'city': {'type': 'str', 'min_length': 2}}},
            'items': {'type': 'list_dicts', 'nested': {'qty': {'type': 'int', 'min_amount': 1}}},
            'by_key': {'type': 'aso_array', 'nested': {'score': {'type': 'int'}}},
        }
        valid_payload = {
            'id': 1,
            'name': 'ab',
            'null_v': None,
            'tags': [1, 2],
            'skipped_tags': [1, 'ignored'],
            'addr': {'city': 'NY'},
            'items': [{'qty': 3}],
            'by_key': {'k1': {'score': 5}},
        }
        self.assertEqual(validate(valid_payload, schema, handle_all_errors=True)['id'], 1)
        self.assertEqual(scale(valid_payload, schema, handle_all_errors=True)['def_v'], 10)

        with self.assertRaises(Invalid) as ctx_early:
            validate({'id': -1, 'extra_x': 1}, schema)
        self.assertIsNone(ctx_early.exception.errors)

        bad_payload = {
            'id': -1,
            'null_v': None,
            'tags': [1, 'bad_tag', 'bad_tag_2'],
            'skipped_tags': ['skipped_ok'],
            'addr': {'city': 'X', 'extra_nested': 9},
            'items': [{'qty': 0}, 'not_a_dict'],
            'by_key': {'k1': {'score': 'nan'}},
            'unexpected_top': True,
        }
        with self.assertRaises(Invalid) as ctx_all:
            validate(bad_payload, schema, handle_all_errors=True)
        locs = [e['loc'] for e in ctx_all.exception.errors]
        self.assertEqual(locs, [
            ('id',),
            ('name',),
            ('tags', 1),
            ('tags', 2),
            ('addr', 'city'),
            ('addr', 'extra_nested'),
            ('items', 0, 'qty'),
            ('items', 1),
            ('by_key', 'k1', 'score'),
            ('unexpected_top',),
        ])

        with self.assertRaises(Invalid) as ctx_nondict:
            validate('not_a_dict', {'a': {'type': 'int'}}, handle_all_errors=True)
        self.assertEqual(ctx_nondict.exception.errors[0]['loc'], ())

        edge_schema = {
            'bad_type': {'type': 'no_such_type'},
            'bad_list_elem_type': {'type': 'list', 'nested': {'type': 'no_such_elem'}},
            'bad_nested_kind': {'type': 'int', 'nested': {'type': 'int'}},
            'bad_container_val': {'type': 'list', 'nested': {'type': 'int'}},
            'bad_tx': {'type': 'str', 'pre_transform': 'missing_tx'},
        }
        edge_in = {
            'bad_type': 1,
            'bad_list_elem_type': [1],
            'bad_nested_kind': 1,
            'bad_container_val': 'not_a_list',
            'bad_tx': 'hi',
        }
        with self.assertRaises(Invalid) as ctx_scale:
            scale(edge_in, edge_schema, handle_all_errors=True)
        self.assertEqual(
            [e['loc'] for e in ctx_scale.exception.errors],
            [('bad_type',), ('bad_list_elem_type',), ('bad_nested_kind',), ('bad_container_val',), ('bad_tx',)],
        )
        self.assertEqual(len(collect_all_errors(edge_in, edge_schema, use_transforms=True)), 5)

        registered_transformation['strip_s'] = lambda s: s.strip()
        registered_transformation['reject_row'] = lambda _d: (_ for _ in ()).throw(Invalid('bad row'))
        try:
            ld_schema = {'rows': {'type': 'list_dicts', 'transform': 'reject_row', 'nested': {'v': {'type': 'int'}}}}
            with self.assertRaises(Invalid) as ctx_ld:
                scale({'rows': [{'v': 1}]}, ld_schema, handle_all_errors=True)
            self.assertEqual([e['loc'] for e in ctx_ld.exception.errors], [('rows', 0)])

            class MultiContainerDump(BaseModel):
                xs: List[int]
                mp: Dict[str, int]

            mcd = MultiContainerDump(xs=[10, 20], mp={'keep': 1, 'drop': 2})
            self.assertEqual(mcd.model_dump(include={'xs': {0}, 'mp': {'keep'}}), {'xs': [10], 'mp': {'keep': 1}})

            class UserRow:
                age: int = {'min_amount': 1}
                label: str = {'min_length': 2, 'pre_transform': 'strip_s'}

            with self.assertRaises(Invalid) as ctx_vc:
                validate_class({'age': 0, 'label': 'a'}, UserRow, handle_all_errors=True)
            self.assertEqual([e['loc'] for e in ctx_vc.exception.errors], [('age',), ('label',)])

            with self.assertRaises(Invalid) as ctx_sc:
                scale_class({'age': 0, 'label': ' a '}, UserRow, handle_all_errors=True)
            self.assertEqual([e['loc'] for e in ctx_sc.exception.errors], [('age',), ('label',)])

            with self.assertRaises(Invalid) as ctx_ti:
                to_instance({'age': 0, 'label': 'a'}, UserRow, handle_all_errors=True)
            self.assertEqual([e['loc'] for e in ctx_ti.exception.errors], [('age',), ('label',)])
        finally:
            registered_transformation.pop('strip_s', None)
            registered_transformation.pop('reject_row', None)

    def test_lazy_adaptor_imports_clean_types_and_opt_in_meta_path(self):
        import os
        import subprocess

        repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        env = dict(os.environ, PYTHONPATH=repo_root)

        # 1. Core `from maat import validate, types` must NOT load adaptors or install sys.meta_path hooks
        probe_core = (
            "import json, sys; from maat import validate, types, EmailStr, AnyUrl; "
            "assert validate({'x': 1}, {'x': {'type': 'int'}}) == {'x': 1}; "
            "print(json.dumps({"
            "'adaptors_loaded': 'maat.adaptors' in sys.modules, "
            "'classes_loaded': 'maat.adaptors.classes' in sys.modules, "
            "'pydantic_loaded': 'maat.adaptors.pydantic' in sys.modules, "
            "'pyd_keys': [k for k in types if str(k).startswith('__pyd_')], "
            "'hooks': [type(f).__name__ for f in sys.meta_path if 'Pydantic' in type(f).__name__], "
            "'aliases_ok': issubclass(EmailStr, str) and issubclass(AnyUrl, str)"
            "}))"
        )
        res_core = json.loads(subprocess.check_output([sys.executable, '-c', probe_core], env=env, text=True))
        self.assertFalse(res_core['adaptors_loaded'])
        self.assertFalse(res_core['classes_loaded'])
        self.assertFalse(res_core['pydantic_loaded'])
        self.assertEqual(res_core['pyd_keys'], [])
        self.assertEqual(res_core['hooks'], [])
        self.assertTrue(res_core['aliases_ok'])

        # 2. `from maat import ClassAdaptor` loads classes adaptor only, NOT pydantic adaptor
        probe_cls = (
            "import json, sys; from maat import ClassAdaptor, types; "
            "print(json.dumps({"
            "'classes_loaded': 'maat.adaptors.classes' in sys.modules, "
            "'pydantic_loaded': 'maat.adaptors.pydantic' in sys.modules, "
            "'pyd_keys': [k for k in types if str(k).startswith('__pyd_')]"
            "}))"
        )
        res_cls = json.loads(subprocess.check_output([sys.executable, '-c', probe_cls], env=env, text=True))
        self.assertTrue(res_cls['classes_loaded'])
        self.assertFalse(res_cls['pydantic_loaded'])
        self.assertEqual(res_cls['pyd_keys'], [])

        # 3. Even after `from maat import BaseModel` + model validation, maat.types has 0 __pyd_*__ keys
        probe_pyd = (
            "import json\nfrom maat import BaseModel, types\n"
            "class M(BaseModel):\n    x: int\n"
            "assert M(x='7').x == 7\n"
            "print(json.dumps({"
            "'pyd_keys': [k for k in types if str(k).startswith('__pyd_')]"
            "}))"
        )
        res_pyd = json.loads(subprocess.check_output([sys.executable, '-c', probe_pyd], env=env, text=True))
        self.assertEqual(res_pyd['pyd_keys'], [])

        # 4. PEP 562 __dir__ and AttributeError on both `maat` and `maat.adaptors`
        import maat as maat_mod
        import maat.adaptors as adaptors_mod
        self.assertIn('BaseModel', dir(maat_mod))
        self.assertIn('ClassAdaptor', dir(maat_mod))
        self.assertIn('install_pydantic_bridge', dir(maat_mod))
        self.assertIn('BaseModel', dir(adaptors_mod))
        self.assertIn('ClassAdaptor', dir(adaptors_mod))
        with self.assertRaises(AttributeError):
            _ = maat_mod.__getattr__('no_such_export_xyz')
        with self.assertRaises(AttributeError):
            _ = adaptors_mod.__getattr__('no_such_export_xyz')

        # 5. Strict override on already-typed temporal/UUID instances exercises slow-path identity guards
        class TemporalStrictModel(BaseModel):
            dt: datetime
            d: date
            t: time
            td: timedelta
            u: UUID

        u_val = UUID('12345678-1234-5678-1234-567812345678')
        tsm = TemporalStrictModel.model_validate(
            {'dt': datetime(2026, 1, 2, 3, 4), 'd': date(2026, 1, 2), 't': time(3, 4), 'td': timedelta(seconds=5), 'u': u_val},
            strict=True,
        )
        self.assertEqual(tsm.u, u_val)

    def test_error_collection_module_lazy_extraction(self):
        import os
        import subprocess
        import maat.maat as maat_core
        from maat.error_collection import collect_all_errors as ec_collect, scale_all_errors, validate_all_errors

        self.assertFalse(hasattr(maat_core, '_run_all_dict'))
        self.assertFalse(hasattr(maat_core, '_eval_all_list'))
        self.assertIs(collect_all_errors, ec_collect)
        self.assertEqual(validate_all_errors({'x': 1}, {'x': {'type': 'int'}}), {'x': 1})
        self.assertEqual(scale_all_errors({'x': 1}, {'x': {'type': 'int'}}), {'x': 1})

        repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        env = dict(os.environ, PYTHONPATH=repo_root)
        probe = (
            "import json, sys; from maat import validate, scale; "
            "assert validate({'x': 1}, {'x': {'type': 'int'}}) == {'x': 1}; "
            "assert scale({'x': 1}, {'x': {'type': 'int'}}) == {'x': 1}; "
            "loaded_before = 'maat.error_collection' in sys.modules; "
            "from maat import collect_all_errors as cae; "
            "loaded_after = 'maat.error_collection' in sys.modules; "
            "assert cae({'x': 'bad'}, {'x': {'type': 'int'}})[0]['loc'] == ('x',); "
            "print(json.dumps({'before': loaded_before, 'after': loaded_after}))"
        )
        res = json.loads(subprocess.check_output([sys.executable, '-c', probe], env=env, text=True))
        self.assertFalse(res['before'])
        self.assertTrue(res['after'])


if __name__ == '__main__':
    unittest.main()
