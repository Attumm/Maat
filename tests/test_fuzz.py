from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
import enum
import json
import math
import os
from typing import Any, Dict, FrozenSet, List, Literal, Optional, Set, Tuple, Union
import unittest
from uuid import UUID

from hypothesis import HealthCheck, given, settings, strategies as st

import maat

try:
    import pydantic as real_pydantic
    HAS_PYDANTIC = True
except ImportError:
    real_pydantic = None  # type: ignore[assignment]
    HAS_PYDANTIC = False

_REF_MOD: Any = real_pydantic if (HAS_PYDANTIC and os.getenv('MAAT_TEST_WITH_REAL_PYDANTIC') == '1') else maat
_MAX_EXAMPLES = int(os.environ.get('HYPOTHESIS_MAX_EXAMPLES', '150'))
_FUZZ_SETTINGS = settings(
    max_examples=_MAX_EXAMPLES,
    deadline=None,
    derandomize=(os.environ.get('HYPOTHESIS_DERANDOMIZE', '1') == '1'),
    suppress_health_check=[HealthCheck.too_slow],
)


class Colour(enum.Enum):
    RED = 'red'
    GREEN = 'green'
    BLUE = 'blue'


class Priority(enum.IntEnum):
    LOW = 1
    MEDIUM = 2
    HIGH = 3


def build_struct(mod: Any, strict: bool = False) -> Tuple[Any, Any]:
    class SubStruct(mod.BaseModel):
        model_config = mod.ConfigDict(strict=strict, extra='forbid')
        code: int
        label: str

    class AllTypesStruct(mod.BaseModel):
        model_config = mod.ConfigDict(strict=strict, extra='forbid')
        int_val: int
        float_val: float
        bool_val: bool
        str_val: str
        bytes_val: bytes
        decimal_val: Decimal
        uuid_val: UUID
        date_val: date
        datetime_val: datetime
        time_val: time
        timedelta_val: timedelta
        none_val: None
        literal_val: Literal['alpha', 'beta', 7]
        enum_val: Colour
        int_enum_val: Priority
        optional_int_val: Optional[int]
        union_val: Union[int, float, str, bool]
        bounded_int_val: int = mod.Field(gt=0, le=1000, multiple_of=2)
        bounded_float_val: float = mod.Field(ge=-100.0, lt=100.0, allow_inf_nan=False)
        bounded_str_val: str = mod.Field(min_length=2, max_length=16, pattern=r'^[a-z0-9_]+$')
        list_val: List[int]
        set_val: Set[str]
        frozenset_val: FrozenSet[int]
        var_tuple_val: Tuple[int, ...]
        pos_tuple_val: Tuple[int, str]
        dict_val: Dict[str, int]
        sub_val: SubStruct
        sub_list_val: List[SubStruct]

    return SubStruct, AllTypesStruct


_, MAAT_STRUCT = build_struct(maat, strict=False)
_, MAAT_STRUCT_STRICT = build_struct(maat, strict=True)

if HAS_PYDANTIC:
    _, PYDANTIC_STRUCT = build_struct(real_pydantic, strict=False)
    _, PYDANTIC_STRUCT_STRICT = build_struct(real_pydantic, strict=True)
else:
    PYDANTIC_STRUCT = PYDANTIC_STRUCT_STRICT = None


_SAFE_TEXT = st.text(alphabet=st.characters(blacklist_categories=('Cs',)), max_size=24)
_TOKEN_TEXT = st.from_regex(r'^[a-z0-9_]{2,16}\Z', fullmatch=True)

_INT_FUZZ = st.one_of(
    st.integers(-10**12, 10**12),
    st.booleans(),
    st.integers(-10**6, 10**6).map(str),
    st.integers(-10**5, 10**5).map(lambda n: f'{n}.0'),
    st.integers(-10**5, 10**5).map(float),
)
_FLOAT_FUZZ = st.one_of(
    st.floats(allow_nan=True, allow_infinity=True),
    st.integers(-10**12, 10**12),
    st.booleans(),
    st.floats(-1e6, 1e6, allow_nan=False, allow_infinity=False).map(str),
)
_BOOL_FUZZ = st.one_of(
    st.booleans(),
    st.sampled_from([0, 1, 0.0, 1.0, 'true', 'false', '1', '0', 'yes', 'no', 'on', 'off']),
)
_STR_FUZZ = st.one_of(_SAFE_TEXT, _SAFE_TEXT.map(lambda s: s.encode('utf-8')))
_BYTES_FUZZ = st.one_of(st.binary(max_size=24), st.binary(max_size=24).map(bytearray), _SAFE_TEXT)
_DECIMAL_FUZZ = st.one_of(
    st.decimals(allow_nan=False, allow_infinity=False, min_value=-10**9, max_value=10**9),
    st.integers(-10**9, 10**9),
    st.sampled_from(['0', '-0.00', '12.345', '-99.95']),
)
_UUID_FUZZ = st.one_of(
    st.uuids(),
    st.uuids().map(str),
    st.uuids().map(lambda u: u.hex),
    st.uuids().map(lambda u: u.bytes),
)
_DATE_FUZZ = st.one_of(
    st.dates(date(1970, 1, 1), date(2100, 12, 31)),
    st.dates(date(1970, 1, 1), date(2100, 12, 31)).map(lambda d: d.isoformat()),
    st.dates(date(1970, 1, 1), date(2100, 12, 31)).map(lambda d: datetime(d.year, d.month, d.day)),
)
_DATETIME_FUZZ = st.one_of(
    st.datetimes(datetime(1970, 1, 1), datetime(2100, 12, 31)),
    st.datetimes(
        datetime(1970, 1, 1),
        datetime(2100, 12, 31),
        timezones=st.sampled_from([timezone.utc, timezone(timedelta(hours=2)), timezone(timedelta(hours=-5))]),
    ),
    st.datetimes(datetime(1970, 1, 1), datetime(2100, 12, 31)).map(lambda dt: dt.isoformat()),
    st.integers(0, 2_000_000_000),
)
_TIME_FUZZ = st.one_of(
    st.times(),
    st.times().map(lambda t: t.isoformat()),
    st.sampled_from(['00:00:00Z', '12:30:45+02:00', '23:59:59.123456', 0, 3661]),
)
_TIMEDELTA_FUZZ = st.one_of(
    st.timedeltas(timedelta(days=-3650), timedelta(days=3650)),
    st.integers(-86400 * 30, 86400 * 30),
    st.sampled_from(['PT0S', 'P2DT3H4M5S', '-PT45S', '02:03:04', '1 day, 02:03:04.5']),
)
_SUB_DICT_FUZZ = st.fixed_dictionaries({
    'code': st.one_of(st.integers(-1000, 1000), st.sampled_from(['10', '0', '-5'])),
    'label': _SAFE_TEXT,
})

VALID_STRUCT_DICT_ST = st.fixed_dictionaries({
    'int_val': _INT_FUZZ,
    'float_val': _FLOAT_FUZZ,
    'bool_val': _BOOL_FUZZ,
    'str_val': _STR_FUZZ,
    'bytes_val': _BYTES_FUZZ,
    'decimal_val': _DECIMAL_FUZZ,
    'uuid_val': _UUID_FUZZ,
    'date_val': _DATE_FUZZ,
    'datetime_val': _DATETIME_FUZZ,
    'time_val': _TIME_FUZZ,
    'timedelta_val': _TIMEDELTA_FUZZ,
    'none_val': st.none(),
    'literal_val': st.sampled_from(['alpha', 'beta', 7]),
    'enum_val': st.sampled_from([Colour.RED, Colour.GREEN, Colour.BLUE, 'red', 'green', 'blue']),
    'int_enum_val': st.sampled_from([Priority.LOW, Priority.MEDIUM, Priority.HIGH, 1, 2, 3, '1', '2']),
    'optional_int_val': st.one_of(st.none(), _INT_FUZZ),
    'union_val': st.one_of(st.integers(-100, 100), st.floats(-100, 100, allow_nan=False), _SAFE_TEXT, st.booleans()),
    'bounded_int_val': st.integers(1, 500).map(lambda n: n * 2),
    'bounded_float_val': st.floats(-100.0, 99.999, allow_nan=False, allow_infinity=False),
    'bounded_str_val': _TOKEN_TEXT,
    'list_val': st.one_of(st.lists(_INT_FUZZ, max_size=4), st.lists(st.integers(-50, 50), max_size=4).map(tuple)),
    'set_val': st.one_of(st.sets(_SAFE_TEXT, max_size=4), st.lists(_SAFE_TEXT, max_size=4)),
    'frozenset_val': st.one_of(st.frozensets(st.integers(-50, 50), max_size=4), st.lists(st.integers(-50, 50), max_size=4)),
    'var_tuple_val': st.one_of(st.lists(_INT_FUZZ, max_size=4).map(tuple), st.lists(st.integers(-50, 50), max_size=4)),
    'pos_tuple_val': st.one_of(st.tuples(_INT_FUZZ, _STR_FUZZ), st.tuples(st.integers(-50, 50), _SAFE_TEXT).map(list)),
    'dict_val': st.dictionaries(_SAFE_TEXT, _INT_FUZZ, max_size=4),
    'sub_val': _SUB_DICT_FUZZ,
    'sub_list_val': st.lists(_SUB_DICT_FUZZ, max_size=3),
})

ALL_FIELDS = tuple([
    'int_val', 'float_val', 'bool_val', 'str_val', 'bytes_val', 'decimal_val',
    'uuid_val', 'date_val', 'datetime_val', 'time_val', 'timedelta_val', 'none_val',
    'literal_val', 'enum_val', 'int_enum_val', 'optional_int_val', 'union_val',
    'bounded_int_val', 'bounded_float_val', 'bounded_str_val', 'list_val', 'set_val',
    'frozenset_val', 'var_tuple_val', 'pos_tuple_val', 'dict_val', 'sub_val', 'sub_list_val',
])

ANY_FUZZ_ATOM = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(-10**25, 10**25),
    st.sampled_from([2**63, -2**63, 10**400, -10**400, 86400000000000.0]),
    st.floats(allow_nan=True, allow_infinity=True),
    _SAFE_TEXT,
    st.sampled_from([
        '', '  42  ', '1.0', '1.5', 'nan', 'inf', 'true', 'yes', '\ud800',
        '2024-02-30', '2024-01-01T00:00:00+25:00', '25:00:00', 'P', '120',
        'zzzzzzzz-1234-5678-1234-567812345678', 'BAD-PATTERN!',
    ]),
    st.sampled_from([b'', b'42', b'\x80', b'\xff\xfe', b'x' * 16, bytearray(b'1'), bytearray(16)]),
    st.decimals(allow_nan=True, allow_infinity=True).filter(lambda d: not d.is_snan()),
    st.uuids(),
    st.dates(),
    st.datetimes(),
    st.times(),
    st.timedeltas(),
    st.sampled_from([Priority.HIGH, object()]),
)

ANY_FUZZ_VALUE = st.one_of(
    ANY_FUZZ_ATOM,
    st.lists(ANY_FUZZ_ATOM, max_size=4),
    st.tuples(ANY_FUZZ_ATOM),
    st.tuples(ANY_FUZZ_ATOM, ANY_FUZZ_ATOM),
    st.tuples(ANY_FUZZ_ATOM, ANY_FUZZ_ATOM, ANY_FUZZ_ATOM),
    st.sets(st.sampled_from(['a', 'b', 1, 2, None]), max_size=3),
    st.dictionaries(st.sampled_from(['code', 'label', 'a', 'extra']), ANY_FUZZ_ATOM, max_size=3),
)


@st.composite
def fuzzed_struct_dict_st(draw: st.DrawFn) -> Dict[str, Any]:
    d = dict(draw(VALID_STRUCT_DICT_ST))
    if draw(st.integers(0, 4)) == 0:
        return d
    to_fuzz = draw(st.lists(st.sampled_from(ALL_FIELDS), min_size=1, max_size=8, unique=True))
    for key in to_fuzz:
        if draw(st.integers(0, 5)) == 0:
            d.pop(key, None)
        else:
            d[key] = draw(ANY_FUZZ_VALUE)
    if draw(st.booleans()):
        d['extra_unexpected_key'] = draw(ANY_FUZZ_ATOM)
    return d


def _assert_dumped_equal(tc: unittest.TestCase, p_val: Any, m_val: Any, path: str = 'root') -> None:
    if isinstance(p_val, dict) and isinstance(m_val, dict):
        tc.assertEqual(set(p_val.keys()), set(m_val.keys()), f'keys differ at {path}')
        for k in p_val:
            _assert_dumped_equal(tc, p_val[k], m_val[k], f'{path}.{k}')
        return
    tc.assertIs(type(p_val), type(m_val), f'type mismatch at {path}: {type(p_val)} vs {type(m_val)}')
    if isinstance(p_val, (list, tuple)):
        tc.assertEqual(len(p_val), len(m_val), f'len mismatch at {path}')
        for idx, (pe, me) in enumerate(zip(p_val, m_val)):
            _assert_dumped_equal(tc, pe, me, f'{path}[{idx}]')
        return
    if isinstance(p_val, float) and math.isnan(p_val):
        tc.assertTrue(math.isnan(m_val), f'NaN mismatch at {path}')
        return
    tc.assertEqual(p_val, m_val, f'value mismatch at {path}: {p_val!r} vs {m_val!r}')


def _run_one(cls: Any, err_cls: Any, fuzzed_dict: Dict[str, Any]) -> Tuple[bool, Any, List[Tuple[Tuple[Any, ...], str]]]:
    try:
        obj = cls.model_validate(fuzzed_dict)
        return True, obj, []
    except err_cls as exc:
        return False, None, [(tuple(e['loc']), e['type']) for e in exc.errors()]


def _try_dump_json_str(obj: Any) -> Tuple[bool, Any]:
    try:
        return True, json.loads(obj.model_dump_json())
    except ValueError:
        return False, None


def compare_pydantic_vs_maat(tc: unittest.TestCase, pyd_cls: Any, maat_cls: Any, fuzzed_dict: Dict[str, Any]) -> None:
    p_ok, p_obj, p_errs = _run_one(pyd_cls, real_pydantic.ValidationError, fuzzed_dict)
    m_ok, m_obj, m_errs = _run_one(maat_cls, maat.ValidationError, fuzzed_dict)
    tc.assertEqual(
        p_ok,
        m_ok,
        f'Outcome mismatch!\n  pydantic ok={p_ok} errs={p_errs}\n  maat     ok={m_ok} errs={m_errs}',
    )
    if p_ok:
        _assert_dumped_equal(tc, p_obj.model_dump(), m_obj.model_dump())
        p_jok, p_jdump = _try_dump_json_str(p_obj)
        m_jok, m_jdump = _try_dump_json_str(m_obj)
        tc.assertEqual(p_jok, m_jok, 'JSON dump UTF-8 outcome mismatch')
        if p_jok:
            tc.assertEqual(p_jdump, m_jdump, 'JSON dump payload mismatch')
    else:
        tc.assertEqual(
            p_errs,
            m_errs,
            f'ValidationError mismatch!\n  pydantic={p_errs}\n  maat    ={m_errs}',
        )


@unittest.skipUnless(HAS_PYDANTIC, 'Requires real pydantic for differential struct fuzzing')
class FuzzedStructDifferentialTests(unittest.TestCase):
    @_FUZZ_SETTINGS
    @given(fuzzed_dict=VALID_STRUCT_DICT_ST)
    def test_fuzzed_valid_struct_pydantic_vs_maat(self, fuzzed_dict: Dict[str, Any]) -> None:
        compare_pydantic_vs_maat(self, PYDANTIC_STRUCT, MAAT_STRUCT, fuzzed_dict)

    @_FUZZ_SETTINGS
    @given(
        base=VALID_STRUCT_DICT_ST,
        field_name=st.sampled_from(ALL_FIELDS),
        fuzzed_value=ANY_FUZZ_VALUE,
    )
    def test_fuzzed_single_field_struct_pydantic_vs_maat(
        self,
        base: Dict[str, Any],
        field_name: str,
        fuzzed_value: Any,
    ) -> None:
        d = dict(base)
        d[field_name] = fuzzed_value
        compare_pydantic_vs_maat(self, PYDANTIC_STRUCT, MAAT_STRUCT, d)

    @_FUZZ_SETTINGS
    @given(fuzzed_dict=fuzzed_struct_dict_st())
    def test_fuzzed_mixed_struct_lax_pydantic_vs_maat(self, fuzzed_dict: Dict[str, Any]) -> None:
        compare_pydantic_vs_maat(self, PYDANTIC_STRUCT, MAAT_STRUCT, fuzzed_dict)

    @_FUZZ_SETTINGS
    @given(fuzzed_dict=fuzzed_struct_dict_st())
    def test_fuzzed_mixed_struct_strict_pydantic_vs_maat(self, fuzzed_dict: Dict[str, Any]) -> None:
        compare_pydantic_vs_maat(self, PYDANTIC_STRUCT_STRICT, MAAT_STRUCT_STRICT, fuzzed_dict)


class MaatStandaloneStructFuzzTests(unittest.TestCase):
    @_FUZZ_SETTINGS
    @given(fuzzed_dict=fuzzed_struct_dict_st())
    def test_maat_fuzzed_struct_lax_and_strict_invariants(self, fuzzed_dict: Dict[str, Any]) -> None:
        for model_cls in (MAAT_STRUCT, MAAT_STRUCT_STRICT):
            try:
                obj = model_cls.model_validate(fuzzed_dict)
            except maat.ValidationError as exc:
                self.assertGreaterEqual(len(exc.errors()), 1)
                self.assertEqual(len(json.loads(exc.json())), len(exc.errors()))
                continue
            dumped = obj.model_dump()
            re_obj = model_cls.model_validate(dumped)
            _assert_dumped_equal(self, dumped, re_obj.model_dump())
            _try_dump_json_str(obj)


class FuzzerDiscoveredParityRegressionTests(unittest.TestCase):
    def test_fuzzer_edge_cases_match_pydantic_contracts(self) -> None:
        ta = _REF_MOD.TypeAdapter
        ve = _REF_MOD.ValidationError
        self.assertEqual(ta(str).validate_python(Priority.HIGH), '3')
        self.assertEqual(ta(int).validate_python(Decimal('10')), 10)
        self.assertIs(ta(bool).validate_python(Decimal('1')), True)
        self.assertEqual(ta(timedelta).validate_python('P1Y2DT3H4M5.000006S'), timedelta(days=367, hours=3, minutes=4, seconds=5, microseconds=6))
        self.assertEqual(ta(timedelta).validate_python('1 day, 02:03:04.5'), timedelta(days=1, hours=2, minutes=3, seconds=4, microseconds=500000))
        self.assertEqual(ta(timedelta).dump_python(timedelta(days=366, hours=2, minutes=1, microseconds=1), mode='json'), 'P1Y1DT2H1M0.000001S')

        for tp, bad_val, strict_flag, exp_code in [
            (int, '\ud800', False, 'string_unicode'),
            (int, Decimal('NaN'), False, 'finite_number'),
            (int, Decimal('1.5'), False, 'int_from_float'),
            (bool, Decimal('1.5'), False, 'bool_type'),
            (bool, float('nan'), False, 'bool_type'),
            (bool, 2, False, 'bool_parsing'),
            (Decimal, b'42.5', False, 'decimal_type'),
            (Decimal, Decimal('NaN'), False, 'finite_number'),
            (Decimal, '0', True, 'is_instance_of'),
            (UUID, 'e3e70682-c209-4cac-629f-6fbed82c07cd', True, 'is_instance_of'),
            (Colour, 'red', True, 'is_instance_of'),
            (Priority, 2**63, False, 'int_parsing_size'),
            (Literal['alpha', 7], Decimal('NaN'), False, 'literal_error'),
            (Literal['alpha', 7], 2**63, False, 'int_parsing_size'),
            (FrozenSet[int], None, False, 'frozen_set_type'),
            (timedelta, 86400000000000.0, False, 'time_delta_parsing'),
        ]:
            with self.assertRaises(ve) as ctx:
                ta(tp).validate_python(bad_val, strict=strict_flag)
            self.assertEqual(ctx.exception.errors()[0]['type'], exp_code)

        union_tp = Union[Decimal, UUID, Literal['a'], Colour, Priority, Tuple[int, str], None]
        with self.assertRaises(ve) as uctx:
            ta(union_tp).validate_python(object())
        locs = [tuple(e['loc']) for e in uctx.exception.errors()]
        self.assertEqual(locs, [('decimal',), ('uuid',), ("literal['a']",), ('enum[Colour]',), ('int-enum[Priority]',), ('tuple[int, str]',)])

        if _REF_MOD is maat:
            class _DecBox(maat.BaseModel):
                d: Decimal
            box = _DecBox.model_construct(d=Decimal('NaN'))
            self.assertEqual(box.model_dump(mode='json'), {'d': None})


if __name__ == '__main__':
    unittest.main()
