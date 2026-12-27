"""Regression tests for type-coercion defects found reviewing PR #33.

PR #33 adds a pydantic-v2-compatible adapter (maat/adaptors/pydantic.py and
maat/adaptors/_pydantic_types.py). Every test here asserts what real
pydantic v2 does for one input; each one pins a reviewed defect, so it is
expected to fail against the adapter until that defect is fixed.

Run against the Maat adapter (default):

    python -m unittest tests.test_pydantic_parity_types

Run the same assertions against real pydantic, to check the expectations:

    MAAT_TEST_WITH_REAL_PYDANTIC=1 python -m unittest \
        tests.test_pydantic_parity_types
"""

import collections
import datetime as dt
import decimal
import enum
import os
import sys
from typing import (
    Any,
    Dict,
    FrozenSet,
    List,
    Mapping,
    Optional,
    Sequence,
    Set,
    Tuple,
    Union,
)
import unittest
import uuid

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../')))

os.environ.setdefault('PYDANTIC_ERRORS_INCLUDE_URL', '0')

USING_REAL_PYDANTIC = os.environ.get('MAAT_TEST_WITH_REAL_PYDANTIC') == '1'

if USING_REAL_PYDANTIC:  # pragma: no cover
    from pydantic import (  # type: ignore[no-redef]
        BaseModel,
        ConfigDict,
        TypeAdapter,
        ValidationError,
    )
else:
    from maat.adaptors.pydantic import (
        BaseModel,
        ConfigDict,
        TypeAdapter,
        ValidationError,
    )

try:
    from typing import Literal
except ImportError:  # pragma: no cover
    Literal = None  # type: ignore[assignment]

UTC = dt.timezone.utc
HUGE_INT = 10 ** 400
HUGE_JSON = '1' + '0' * 400
UUID5_TEXT = '00000000-0000-0000-0000-000000000005'
UUID5 = uuid.UUID(UUID5_TEXT)
INF = float('inf')

OLD_FROMISOFORMAT = sys.version_info < (3, 11)
OLD_REASON = (
    'datetime.fromisoformat only rejects this string before Python 3.11, '
    'so the defect is only observable on Python 3.8-3.10'
)
NEW_FROMISOFORMAT = sys.version_info >= (3, 11)
NEW_REASON = (
    'fromisoformat only accepts this string from Python 3.11, '
    'so the defect is only observable on Python 3.11+'
)


class Role(enum.IntEnum):
    ADMIN = 1


class Colour(enum.Enum):
    RED = 'r'


class MyInt(int):
    pass


class MyFloat(float):
    pass


def py(tp, value, **kwargs):
    return TypeAdapter(tp).validate_python(value, **kwargs)


def js(tp, text, **kwargs):
    return TypeAdapter(tp).validate_json(text, **kwargs)


class ParityCase(unittest.TestCase):

    def assertErrors(self, expected, func, *args, **kwargs):
        """func must raise ValidationError with these (type, loc) pairs."""
        with self.assertRaises(ValidationError) as ctx:
            func(*args, **kwargs)
        got = [(e['type'], tuple(e['loc'])) for e in ctx.exception.errors()]
        self.assertEqual(got, expected)

    def assertExact(self, result, expected):
        """Equal value and exactly the same type (no subclass, no int/float mix)."""
        self.assertEqual(result, expected)
        self.assertIs(type(result), type(expected))


class TestHugeIntOverflow(ParityCase):

    def test_float_json_huge_int_is_inf(self):
        """OverflowError for a 400-digit JSON int on float (_pydantic_types.py:201)."""
        self.assertExact(js(float, HUGE_JSON), INF)

    def test_float_python_huge_int_is_validation_error(self):
        """OverflowError for a huge python int on float (_pydantic_types.py:201)."""
        self.assertErrors([('float_type', ())], py, float, HUGE_INT)

    def test_list_of_float_json_huge_int(self):
        """OverflowError escapes List[float] from JSON (_pydantic_types.py:201)."""
        self.assertEqual(js(List[float], '[' + HUGE_JSON + ']'), [INF])

    def test_union_with_float_huge_int(self):
        """OverflowError escapes Union[float, str] (_pydantic_types.py:201)."""
        with self.assertRaises(ValidationError):
            py(Union[float, str], HUGE_INT)

    def test_model_float_field_json_huge_int(self):
        """OverflowError from model_validate_json on a float field (_pydantic_types.py:201)."""
        class Mdl(BaseModel):
            x: float

        self.assertExact(Mdl.model_validate_json('{"x":' + HUGE_JSON + '}').x, INF)

    def test_datetime_python_huge_int(self):
        """OverflowError for a huge int timestamp on datetime (_pydantic_types.py:274)."""
        self.assertErrors([('datetime_type', ())], py, dt.datetime, HUGE_INT)

    def test_datetime_json_huge_int(self):
        """OverflowError for a huge JSON timestamp on datetime (_pydantic_types.py:274)."""
        self.assertErrors([('datetime_type', ())], js, dt.datetime, HUGE_JSON)

    def test_date_python_huge_int(self):
        """OverflowError for a huge int timestamp on date (_pydantic_types.py:274)."""
        self.assertErrors([('date_type', ())], py, dt.date, HUGE_INT)

    def test_date_json_huge_int(self):
        """OverflowError for a huge JSON timestamp on date (_pydantic_types.py:274)."""
        self.assertErrors([('date_type', ())], js, dt.date, HUGE_JSON)


class TestSetUnhashableItems(ParityCase):

    def test_set_any_json_list_item(self):
        """TypeError for Set[Any] holding a JSON array (_pydantic_types.py:448)."""
        self.assertErrors([('set_item_not_hashable', (0,))], js, Set[Any], '[[1]]')

    def test_bare_set_python_dict_item(self):
        """TypeError for bare set holding a dict (_pydantic_types.py:448)."""
        self.assertErrors([('set_item_not_hashable', (0,))], py, set, [{'a': 1}])

    def test_set_of_list_items(self):
        """TypeError for Set[List[int]], whose items are never hashable (_pydantic_types.py:448)."""
        self.assertErrors(
            [('set_item_not_hashable', (0,))], py, Set[List[int]], [[1]])

    def test_nested_set_in_dict(self):
        """TypeError for an unhashable item in Dict[str, Set[Any]] (_pydantic_types.py:448)."""
        self.assertErrors(
            [('set_item_not_hashable', ('k', 0))],
            py, Dict[str, Set[Any]], {'k': [[1]]})


class TestIntFloatSubclasses(ParityCase):

    def test_int_accepts_intenum_member(self):
        """int rejects an IntEnum member with int_type (_pydantic_types.py:158)."""
        self.assertExact(py(int, Role.ADMIN), 1)

    def test_int_accepts_int_subclass(self):
        """int rejects a user int subclass with int_type (_pydantic_types.py:158)."""
        self.assertExact(py(int, MyInt(3)), 3)

    def test_int_strict_accepts_int_subclass(self):
        """strict int rejects a user int subclass (_pydantic_types.py:158)."""
        self.assertExact(py(int, MyInt(3), strict=True), 3)

    def test_optional_int_strict_accepts_intenum(self):
        """strict Optional[int] rejects an IntEnum member (_pydantic_types.py:158)."""
        self.assertExact(py(Optional[int], Role.ADMIN, strict=True), 1)

    def test_union_int_str_accepts_intenum(self):
        """Union[int, str] rejects an IntEnum member (_pydantic_types.py:158)."""
        self.assertExact(py(Union[int, str], Role.ADMIN), 1)

    def test_model_int_field_accepts_intenum(self):
        """Model int field rejects an IntEnum member (_pydantic_types.py:158)."""
        class Mdl(BaseModel):
            x: int

        self.assertExact(Mdl(x=Role.ADMIN).x, 1)

    def test_float_accepts_intenum_member(self):
        """float rejects an IntEnum member with float_type (_pydantic_types.py:200)."""
        self.assertExact(py(float, Role.ADMIN), 1.0)

    def test_float_accepts_int_subclass(self):
        """float rejects a user int subclass with float_type (_pydantic_types.py:200)."""
        self.assertExact(py(float, MyInt(3)), 3.0)

    def test_float_accepts_float_subclass(self):
        """float rejects a user float subclass with float_type (_pydantic_types.py:198)."""
        self.assertExact(py(float, MyFloat(1.5)), 1.5)

    def test_bool_accepts_int_subclass(self):
        """bool rejects an int subclass equal to 1 (_pydantic_types.py:158 exact-type check)."""
        self.assertIs(py(bool, MyInt(1)), True)

    def test_datetime_accepts_int_subclass_timestamp(self):
        """datetime rejects an int-subclass timestamp (_pydantic_types.py:158 exact-type check)."""
        self.assertEqual(
            py(dt.datetime, MyInt(0)), dt.datetime(1970, 1, 1, tzinfo=UTC))

    def test_datetime_accepts_float_subclass_timestamp(self):
        """datetime rejects a float-subclass timestamp (_pydantic_types.py:198 exact-type check)."""
        self.assertEqual(
            py(dt.datetime, MyFloat(0.0)), dt.datetime(1970, 1, 1, tzinfo=UTC))


class TestIsoParsingOldInterpreters(ParityCase):
    """Strings pydantic accepts that fromisoformat rejects before 3.11."""

    @unittest.skipUnless(OLD_FROMISOFORMAT, OLD_REASON)
    def test_datetime_one_digit_fraction(self):
        """datetime rejects a 1-digit fraction on Python < 3.11 (_pydantic_types.py:284)."""
        self.assertEqual(
            py(dt.datetime, '2020-01-02T03:04:05.1Z'),
            dt.datetime(2020, 1, 2, 3, 4, 5, 100000, tzinfo=UTC))

    @unittest.skipUnless(OLD_FROMISOFORMAT, OLD_REASON)
    def test_datetime_five_digit_fraction(self):
        """datetime rejects a 5-digit fraction on Python < 3.11 (_pydantic_types.py:284)."""
        self.assertEqual(
            py(dt.datetime, '2020-01-02T03:04:05.12345Z'),
            dt.datetime(2020, 1, 2, 3, 4, 5, 123450, tzinfo=UTC))

    @unittest.skipUnless(OLD_FROMISOFORMAT, OLD_REASON)
    def test_datetime_seven_digit_fraction(self):
        """datetime rejects a 7-digit fraction on Python < 3.11 (_pydantic_types.py:284)."""
        self.assertEqual(
            py(dt.datetime, '2020-01-02T03:04:05.1234567Z'),
            dt.datetime(2020, 1, 2, 3, 4, 5, 123456, tzinfo=UTC))

    @unittest.skipUnless(OLD_FROMISOFORMAT, OLD_REASON)
    def test_datetime_offset_without_colon(self):
        """datetime rejects a +0100 offset on Python < 3.11 (_pydantic_types.py:284)."""
        tz = dt.timezone(dt.timedelta(hours=1))
        self.assertEqual(
            py(dt.datetime, '2020-01-02T03:04:05+0100'),
            dt.datetime(2020, 1, 2, 3, 4, 5, tzinfo=tz))

    @unittest.skipUnless(OLD_FROMISOFORMAT, OLD_REASON)
    def test_time_one_digit_fraction(self):
        """time rejects a 1-digit fraction on Python < 3.11 (_pydantic_types.py:333)."""
        self.assertEqual(py(dt.time, '03:04:05.5'), dt.time(3, 4, 5, 500000))


class TestIsoParsingTooLenient(ParityCase):
    """Strings pydantic rejects (or reads differently) that fromisoformat accepts.

    Hour-only times and arbitrary date/time separators are accepted by
    fromisoformat on every supported interpreter; the rest only from 3.11.
    """

    @unittest.skipUnless(NEW_FROMISOFORMAT, NEW_REASON)
    def test_datetime_rejects_iso_week_date(self):
        """datetime accepts ISO week date '2020-W01-1' (_pydantic_types.py:284)."""
        self.assertErrors(
            [('datetime_from_date_parsing', ())], py, dt.datetime, '2020-W01-1')

    @unittest.skipUnless(NEW_FROMISOFORMAT, NEW_REASON)
    def test_datetime_compact_digits_are_a_timestamp(self):
        """datetime reads '20200102' as a basic-format date, not a unix timestamp (_pydantic_types.py:284)."""
        self.assertEqual(
            py(dt.datetime, '20200102'),
            dt.datetime(1970, 8, 22, 19, 8, 22, tzinfo=UTC))

    def test_datetime_rejects_hour_only_time_part(self):
        """datetime accepts hour-only '2020-01-02T03' (_pydantic_types.py:284)."""
        self.assertErrors(
            [('datetime_from_date_parsing', ())], py, dt.datetime, '2020-01-02T03')

    def test_datetime_rejects_arbitrary_separator(self):
        """datetime accepts any separator char, e.g. 'x' (_pydantic_types.py:284)."""
        self.assertErrors(
            [('datetime_from_date_parsing', ())],
            py, dt.datetime, '2020-01-02x00:00:00')

    @unittest.skipUnless(NEW_FROMISOFORMAT, NEW_REASON)
    def test_date_rejects_iso_week_date(self):
        """date accepts ISO week date '2020-W01-1' (_pydantic_types.py:322)."""
        self.assertErrors(
            [('date_from_datetime_parsing', ())], py, dt.date, '2020-W01-1')

    @unittest.skipUnless(NEW_FROMISOFORMAT, NEW_REASON)
    def test_date_rejects_compact_digits(self):
        """date reads '20200102' as a basic-format date, not a timestamp (_pydantic_types.py:322)."""
        self.assertErrors(
            [('date_from_datetime_inexact', ())], py, dt.date, '20200102')

    @unittest.skipUnless(NEW_FROMISOFORMAT, NEW_REASON)
    def test_time_rejects_compact_digits(self):
        """time accepts basic-format '0304' (_pydantic_types.py:333)."""
        self.assertErrors([('time_parsing', ())], py, dt.time, '0304')

    @unittest.skipUnless(NEW_FROMISOFORMAT, NEW_REASON)
    def test_time_rejects_leading_t(self):
        """time accepts 'T03:04' with a leading T (_pydantic_types.py:333)."""
        self.assertErrors([('time_parsing', ())], py, dt.time, 'T03:04')

    def test_time_rejects_hour_only(self):
        """time accepts hour-only '03' (_pydantic_types.py:333)."""
        self.assertErrors([('time_parsing', ())], py, dt.time, '03')


class TestStrictJsonMode(ParityCase):
    """strict=True must stay input-mode aware for JSON (_pydantic_types.py:435)."""

    def test_strict_config_model_loads_from_json(self):
        """strict model cannot load date/UUID/tuple/set fields from JSON (_pydantic_types.py:435)."""
        class Mdl(BaseModel):
            model_config = ConfigDict(strict=True)
            d: dt.date
            u: uuid.UUID
            t: Tuple[int, ...]
            s: Set[int]

        m = Mdl.model_validate_json(
            '{"d":"2020-01-02","u":"%s","t":[1],"s":[1]}' % UUID5_TEXT)
        self.assertEqual(
            (m.d, m.u, m.t, m.s), (dt.date(2020, 1, 2), UUID5, (1,), {1}))

    def test_strict_per_call_model_loads_from_json(self):
        """model_validate_json(strict=True) rejects date/UUID/tuple JSON values (_pydantic_types.py:435)."""
        class Mdl(BaseModel):
            d: dt.date
            u: uuid.UUID
            t: Tuple[int, ...]

        m = Mdl.model_validate_json(
            '{"d":"2020-01-02","u":"%s","t":[1]}' % UUID5_TEXT, strict=True)
        self.assertEqual((m.d, m.u, m.t), (dt.date(2020, 1, 2), UUID5, (1,)))

    def test_strict_json_date_from_string(self):
        """strict JSON rejects a date string with date_type (_pydantic_types.py:435 single strict flag)."""
        self.assertEqual(
            js(dt.date, '"2020-01-02"', strict=True), dt.date(2020, 1, 2))

    def test_strict_json_datetime_from_string(self):
        """strict JSON rejects a datetime string with datetime_type (_pydantic_types.py:435 single strict flag)."""
        self.assertEqual(
            js(dt.datetime, '"2020-01-02T00:00:00"', strict=True),
            dt.datetime(2020, 1, 2))

    def test_strict_json_time_from_string(self):
        """strict JSON rejects a time string with time_type (_pydantic_types.py:435 single strict flag)."""
        self.assertEqual(js(dt.time, '"03:04:05"', strict=True), dt.time(3, 4, 5))

    def test_strict_json_uuid_from_string(self):
        """strict JSON rejects a UUID string with uuid_type (_pydantic_types.py:435 single strict flag)."""
        self.assertEqual(js(uuid.UUID, '"%s"' % UUID5_TEXT, strict=True), UUID5)

    def test_strict_json_variadic_tuple_from_array(self):
        """strict JSON rejects an array for Tuple[int, ...] (_pydantic_types.py:435)."""
        self.assertExact(js(Tuple[int, ...], '[1]', strict=True), (1,))

    def test_strict_json_positional_tuple_from_array(self):
        """strict JSON rejects an array for Tuple[int, str] (_pydantic_types.py:435)."""
        self.assertExact(js(Tuple[int, str], '[1,"a"]', strict=True), (1, 'a'))

    def test_strict_json_set_from_array(self):
        """strict JSON rejects an array for Set[int] with set_type (_pydantic_types.py:435)."""
        self.assertExact(js(Set[int], '[1]', strict=True), {1})

    def test_strict_json_enum_from_value(self):
        """strict JSON rejects an Enum value string (_pydantic_types.py:435 single strict flag)."""
        self.assertIs(js(Colour, '"r"', strict=True), Colour.RED)

    def test_strict_json_intenum_from_value(self):
        """strict JSON rejects an IntEnum value number (_pydantic_types.py:435 single strict flag)."""
        self.assertIs(js(Role, '1', strict=True), Role.ADMIN)

    def test_strict_json_bytes_from_string(self):
        """strict JSON rejects a string for bytes with bytes_type (_pydantic_types.py:435 single strict flag)."""
        self.assertExact(js(bytes, '"ab"', strict=True), b'ab')

    def test_strict_json_int_dict_keys(self):
        """strict JSON rejects string keys for Dict[int, int] (_pydantic_types.py:435 single strict flag)."""
        self.assertEqual(js(Dict[int, int], '{"1":2}', strict=True), {1: 2})


class TestUnionSmartMode(ParityCase):

    def test_union_float_int_keeps_int(self):
        """Union[float, int] turns 1 into 1.0 (_pydantic_types.py:384)."""
        self.assertExact(py(Union[float, int], 1), 1)

    def test_union_float_int_keeps_big_int_precision(self):
        """Union[float, int] loses precision on 2**70 (_pydantic_types.py:384)."""
        self.assertExact(py(Union[float, int], 2 ** 70), 2 ** 70)

    def test_union_float_int_keeps_int_from_json(self):
        """Union[float, int] turns JSON 1 into 1.0 (_pydantic_types.py:384)."""
        self.assertExact(js(Union[float, int], '1'), 1)

    def test_union_float_int_inside_list(self):
        """List[Union[float, int]] turns int items into floats (_pydantic_types.py:384)."""
        result = py(List[Union[float, int]], [1, 2.5])
        self.assertEqual([type(x) for x in result], [int, float])

    def test_union_float_int_model_dump_json(self):
        """Union[float, int] field dumps 3 as 3.0 (_pydantic_types.py:384)."""
        class Mdl(BaseModel):
            x: Union[float, int]

        self.assertEqual(Mdl(x=3).model_dump_json(), '{"x":3}')

    def test_union_bool_int_lax_pass_padded_string(self):
        """Union[bool, int] gives True for ' 1 ' in the lax pass (_pydantic_types.py:384)."""
        self.assertExact(py(Union[bool, int], ' 1 '), 1)


class TestBytesLoneSurrogate(ParityCase):

    def test_bytes_json_lone_surrogate(self):
        """UnicodeEncodeError for a lone surrogate from JSON on bytes (_pydantic_types.py:147)."""
        with self.assertRaises(ValidationError):
            js(bytes, '"\\ud800"')

    def test_bytes_python_lone_surrogate(self):
        """UnicodeEncodeError for a lone-surrogate str on bytes (_pydantic_types.py:147)."""
        self.assertErrors([('string_unicode', ())], py, bytes, '\ud800')


class TestAllErrorsReported(ParityCase):

    def test_list_reports_every_bad_item(self):
        """List[int] reports only the first bad item (_pydantic_types.py:447)."""
        self.assertErrors(
            [('int_parsing', (0,)), ('int_parsing', (1,))],
            py, List[int], ['a', 'b'])

    def test_set_reports_every_bad_item(self):
        """Set[int] reports only the first bad item (_pydantic_types.py:447)."""
        self.assertErrors(
            [('int_parsing', (0,)), ('int_parsing', (1,))],
            py, Set[int], ['a', 'b'])

    def test_variadic_tuple_reports_every_bad_item(self):
        """Tuple[int, ...] reports only the first bad item (_pydantic_types.py:447)."""
        self.assertErrors(
            [('int_parsing', (0,)), ('int_parsing', (1,))],
            py, Tuple[int, ...], ['a', 'b'])

    def test_positional_tuple_reports_every_bad_item(self):
        """Tuple[int, int] reports only the first bad item (_pydantic_types.py:483)."""
        self.assertErrors(
            [('int_parsing', (0,)), ('int_parsing', (1,))],
            py, Tuple[int, int], ['a', 'b'])

    def test_dict_reports_every_bad_value(self):
        """Dict[str, int] reports only the first bad value (_pydantic_types.py:420)."""
        self.assertErrors(
            [('int_parsing', ('a',)), ('int_parsing', ('b',))],
            py, Dict[str, int], {'a': 'x', 'b': 'y'})

    def test_dict_reports_every_bad_key(self):
        """Dict[int, int] reports only the first bad key (_pydantic_types.py:420)."""
        self.assertErrors(
            [('int_parsing', ('a', '[key]')), ('int_parsing', ('b', '[key]'))],
            py, Dict[int, int], {'a': 1, 'b': 2})

    def test_model_list_field_reports_every_bad_item(self):
        """A List[int] model field reports only its first bad item (_pydantic_types.py:447)."""
        class Mdl(BaseModel):
            xs: List[int]

        self.assertErrors(
            [('int_parsing', ('xs', 0)), ('int_parsing', ('xs', 2))],
            Mdl.model_validate, {'xs': ['a', 1, 'b']})

    def test_union_reports_one_error_per_branch(self):
        """Union[int, str] keeps only the first branch error, without branch loc (_pydantic_types.py:381)."""
        self.assertErrors(
            [('int_from_float', ('int',)), ('string_type', ('str',))],
            py, Union[int, str], 1.5)

    def test_union_branch_loc_for_string_input(self):
        """Union[int, bool] drops the per-branch loc segment (_pydantic_types.py:381)."""
        self.assertErrors(
            [('int_parsing', ('int',)), ('bool_parsing', ('bool',))],
            py, Union[int, bool], 'x')


class TestStrictDoesNotLeakIntoNestedModels(ParityCase):

    def _validate(self, make_annotation, payload):
        class In(BaseModel):
            a: int

        class Out(BaseModel):
            model_config = ConfigDict(strict=True)
            xs: make_annotation(In)

        return Out.model_validate({'xs': payload}).xs

    def test_list_of_lax_models_in_strict_parent(self):
        """Strict parent forces strict on List[Child] items (_pydantic_types.py:442)."""
        xs = self._validate(lambda In: List[In], [{'a': '1'}])
        self.assertEqual([x.a for x in xs], [1])

    def test_dict_of_lax_models_in_strict_parent(self):
        """Strict parent forces strict on Dict[str, Child] values (_pydantic_types.py:442)."""
        xs = self._validate(lambda In: Dict[str, In], {'k': {'a': '1'}})
        self.assertEqual(xs['k'].a, 1)

    def test_variadic_tuple_of_lax_models_in_strict_parent(self):
        """Strict parent forces strict on Tuple[Child, ...] items (_pydantic_types.py:442)."""
        xs = self._validate(lambda In: Tuple[In, ...], ({'a': '1'},))
        self.assertEqual([x.a for x in xs], [1])

    def test_positional_tuple_of_lax_models_in_strict_parent(self):
        """Strict parent forces strict on Tuple[Child, Child] items (_pydantic_types.py:442)."""
        xs = self._validate(
            lambda In: Tuple[In, In], ({'a': '1'}, {'a': '2'}))
        self.assertEqual([x.a for x in xs], [1, 2])

    def test_list_of_optional_lax_models_in_strict_parent(self):
        """Strict parent forces strict on List[Optional[Child]] items (_pydantic_types.py:442)."""
        xs = self._validate(lambda In: List[Optional[In]], [{'a': '1'}])
        self.assertEqual([x.a for x in xs], [1])


class TestAssortedScalars(ParityCase):

    @unittest.skipUnless(
        sys.version_info >= (3, 11),
        'typing.get_args(Tuple[()]) is ((),) before 3.11, which the adapter handles')
    def test_empty_tuple_rejects_extra_items(self):
        """(a) Tuple[()] accepts any length on Python >= 3.11 (_pydantic_types.py:620)."""
        self.assertErrors([('too_long', ())], py, Tuple[()], [1, 2])

    def test_int_accepts_integral_float_string(self):
        """(b) int rejects '1.0' (_pydantic_types.py:158 _coerce_int)."""
        self.assertExact(py(int, '1.0'), 1)

    def test_int_rejects_float_beyond_i64(self):
        """(b) int accepts 1e20, beyond i64 (_pydantic_types.py:158 _coerce_int)."""
        self.assertErrors([('int_parsing_size', ())], py, int, 1e20)

    def test_bool_rejects_padded_true(self):
        """(c) bool strips whitespace and accepts ' true ' (_pydantic_types.py bool coercion)."""
        self.assertErrors([('bool_parsing', ())], py, bool, ' true ')

    def test_bool_rejects_padded_one(self):
        """(c) bool strips whitespace and accepts '1 ' (_pydantic_types.py bool coercion)."""
        self.assertErrors([('bool_parsing', ())], py, bool, '1 ')

    def test_date_accepts_midnight_datetime_string(self):
        """(d) date rejects '2020-01-02T00:00:00' (_pydantic_types.py:322)."""
        self.assertEqual(
            py(dt.date, '2020-01-02T00:00:00'), dt.date(2020, 1, 2))

    def test_date_accepts_numeric_string_timestamp(self):
        """(d) date rejects the numeric string '86400' (_pydantic_types.py:322)."""
        self.assertEqual(py(dt.date, '86400'), dt.date(1970, 1, 2))

    def test_datetime_rejects_exponent_string(self):
        """(d) datetime accepts '1e3' as a timestamp via float() (_pydantic_types.py:274)."""
        self.assertErrors(
            [('datetime_from_date_parsing', ())], py, dt.datetime, '1e3')

    def test_datetime_rejects_padded_number_string(self):
        """(d) datetime accepts ' 1 ' as a timestamp via float() (_pydantic_types.py:274)."""
        self.assertErrors(
            [('datetime_from_date_parsing', ())], py, dt.datetime, ' 1 ')

    def test_datetime_rejects_underscore_number_string(self):
        """(d) datetime accepts '1_000' as a timestamp via float() (_pydantic_types.py:274)."""
        self.assertErrors(
            [('datetime_from_date_parsing', ())], py, dt.datetime, '1_000')

    def test_time_accepts_int_seconds(self):
        """(e) time rejects int seconds with time_type (_pydantic_types.py:333)."""
        self.assertEqual(py(dt.time, 3600), dt.time(1, 0, tzinfo=UTC))

    def test_time_accepts_float_seconds(self):
        """(e) time rejects float seconds with time_type (_pydantic_types.py:333)."""
        self.assertEqual(
            py(dt.time, 3600.5), dt.time(1, 0, 0, 500000, tzinfo=UTC))

    def test_uuid_accepts_16_raw_bytes(self):
        """(f) UUID rejects 16 raw bytes (_pydantic_types.py UUID coercion)."""
        self.assertEqual(py(uuid.UUID, b'\x00' * 15 + b'\x05'), UUID5)

    def test_uuid_rejects_0x_prefix(self):
        """(f) UUID accepts a '0x' prefixed string via uuid.UUID() (_pydantic_types.py UUID coercion)."""
        self.assertErrors(
            [('uuid_parsing', ())], py, uuid.UUID, '0x' + '0' * 29 + '5')

    def test_uuid_rejects_plus_prefix(self):
        """(f) UUID accepts a '+' prefixed string via uuid.UUID() (_pydantic_types.py UUID coercion)."""
        self.assertErrors(
            [('uuid_parsing', ())], py, uuid.UUID, '+' + '0' * 30 + '5')

    def test_uuid_rejects_misplaced_hyphens(self):
        """(f) UUID accepts arbitrarily placed hyphens (_pydantic_types.py UUID coercion)."""
        self.assertErrors(
            [('uuid_parsing', ())], py, uuid.UUID, '0-0' + '0' * 29 + '5')

    def test_uuid_rejects_non_ascii_digits(self):
        """(f) UUID accepts non-ASCII digits via int(..., 16) (_pydantic_types.py UUID coercion)."""
        self.assertErrors(
            [('uuid_parsing', ())], py, uuid.UUID, '\uff10' * 31 + '5')

    def test_intenum_accepts_numeric_string(self):
        """(g) IntEnum rejects the string '1' (_pydantic_types.py enum coercion)."""
        self.assertIs(py(Role, '1'), Role.ADMIN)

    @unittest.skipIf(Literal is None, 'typing.Literal is not available')
    def test_literal_one_accepts_true(self):
        """(g) Literal[1] rejects True (_pydantic_types.py literal check)."""
        self.assertExact(py(Literal[1], True), 1)


class TestAssortedSequenceInputs(ParityCase):
    """(h) list/set/tuple reject deque, range and dict views (_pydantic_types.py:435)."""

    def test_list_accepts_deque(self):
        """(h) List[int] rejects a deque with list_type (_pydantic_types.py:435)."""
        self.assertExact(py(List[int], collections.deque([1, 2])), [1, 2])

    def test_list_accepts_range(self):
        """(h) List[int] rejects a range with list_type (_pydantic_types.py:435)."""
        self.assertExact(py(List[int], range(2)), [0, 1])

    def test_list_accepts_dict_keys(self):
        """(h) List[int] rejects dict_keys with list_type (_pydantic_types.py:435)."""
        self.assertExact(py(List[int], {1: 2}.keys()), [1])

    def test_list_accepts_dict_values(self):
        """(h) List[int] rejects dict_values with list_type (_pydantic_types.py:435)."""
        self.assertExact(py(List[int], {1: 2}.values()), [2])

    def test_set_accepts_deque(self):
        """(h) Set[int] rejects a deque with set_type (_pydantic_types.py:435)."""
        self.assertExact(py(Set[int], collections.deque([1, 2])), {1, 2})

    def test_set_accepts_range(self):
        """(h) Set[int] rejects a range with set_type (_pydantic_types.py:435)."""
        self.assertExact(py(Set[int], range(2)), {0, 1})

    def test_set_accepts_dict_keys(self):
        """(h) Set[int] rejects dict_keys with set_type (_pydantic_types.py:435)."""
        self.assertExact(py(Set[int], {1: 2}.keys()), {1})

    def test_set_accepts_dict_values(self):
        """(h) Set[int] rejects dict_values with set_type (_pydantic_types.py:435)."""
        self.assertExact(py(Set[int], {1: 2}.values()), {2})

    def test_tuple_accepts_deque(self):
        """(h) Tuple[int, ...] rejects a deque with tuple_type (_pydantic_types.py:435)."""
        self.assertExact(py(Tuple[int, ...], collections.deque([1, 2])), (1, 2))

    def test_tuple_accepts_range(self):
        """(h) Tuple[int, ...] rejects a range with tuple_type (_pydantic_types.py:435)."""
        self.assertExact(py(Tuple[int, ...], range(2)), (0, 1))

    def test_tuple_accepts_dict_keys(self):
        """(h) Tuple[int, ...] rejects dict_keys with tuple_type (_pydantic_types.py:435)."""
        self.assertExact(py(Tuple[int, ...], {1: 2}.keys()), (1,))

    def test_tuple_accepts_dict_values(self):
        """(h) Tuple[int, ...] rejects dict_values with tuple_type (_pydantic_types.py:435)."""
        self.assertExact(py(Tuple[int, ...], {1: 2}.values()), (2,))


class TestAssortedUnsupportedAnnotations(ParityCase):
    """(i) Standard annotations raising 'Unsupported field annotation'."""

    def test_frozenset_annotation(self):
        """(i) FrozenSet[int] raises TypeError when compiled (_pydantic_types.py annotation compiler)."""
        self.assertExact(py(FrozenSet[int], [1]), frozenset({1}))

    def test_frozenset_model_field(self):
        """(i) A FrozenSet[int] field raises TypeError at class definition (_pydantic_types.py annotation compiler)."""
        class Mdl(BaseModel):
            x: FrozenSet[int]

        self.assertExact(Mdl(x=[1]).x, frozenset({1}))

    def test_sequence_annotation(self):
        """(i) Sequence[int] raises TypeError when compiled (_pydantic_types.py annotation compiler)."""
        self.assertEqual(py(Sequence[int], [1, '2']), [1, 2])

    def test_mapping_annotation(self):
        """(i) Mapping[str, int] raises TypeError when compiled (_pydantic_types.py annotation compiler)."""
        self.assertEqual(py(Mapping[str, int], {'a': '1'}), {'a': 1})

    def test_decimal_annotation(self):
        """(i) Decimal raises TypeError when compiled (_pydantic_types.py annotation compiler)."""
        self.assertExact(py(decimal.Decimal, '1.5'), decimal.Decimal('1.5'))

    def test_timedelta_annotation(self):
        """(i) timedelta raises TypeError when compiled (_pydantic_types.py annotation compiler)."""
        self.assertEqual(py(dt.timedelta, 60), dt.timedelta(seconds=60))

    def test_nonetype_annotation(self):
        """(i) NoneType raises TypeError when compiled (_pydantic_types.py annotation compiler)."""
        self.assertIsNone(py(type(None), None))


if __name__ == '__main__':
    unittest.main()
