import os
import sys
import unittest
from datetime import datetime
from typing import Any, Dict, List, Optional, Union
from uuid import UUID

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../')))

from maat import ClassAdaptor, Invalid, compile_class, registered_transformation, types, validate
from maat.adaptors import ClassAdaptor as SubpkgClassAdaptor, compile_class as subpkg_compile_class
import maat as _top_maat


class Address:
    city: str = {'min_length': 1, 'max_length': 64}
    house_number: int = {'min_amount': 1}


class User:
    id: int = {'min_amount': 1}
    uid: UUID
    name: str = {'min_length': 1, 'max_length': 35, 'regex': r'(\w+ )(\w+)'}
    role: str = 'member'
    nickname: Optional[str] = None
    tags: List[str] = {'optional': True}
    address: Address
    previous_addresses: List[Address] = {'optional': True}


class TestClassAdaptor(unittest.TestCase):

    def setUp(self):
        self.valid_uid = 'c9bf9e57-1685-4c89-bafb-ff5af830be8a'
        self.raw = {
            'id': 23,
            'uid': self.valid_uid,
            'name': 'John Doe',
            'address': {'city': 'Amsterdam', 'house_number': 42},
        }
        self.adaptor = ClassAdaptor(User)

    def test_public_exports_match(self):
        self.assertIs(ClassAdaptor, SubpkgClassAdaptor)
        self.assertIs(compile_class, subpkg_compile_class)

    def test_compile_class_exact_counter_dict_and_idempotency(self):
        expected = {
            'id': {'type': 'int', 'min_amount': 1},
            'uid': {'type': 'uuid'},
            'name': {'type': 'str', 'min_length': 1, 'max_length': 35, 'regex': r'(\w+ )(\w+)'},
            'role': {'type': 'str', 'default': 'member'},
            'nickname': {'type': 'str', 'nullable': True, 'default': None},
            'tags': {'type': 'list', 'optional': True, 'nested': {'type': 'str'}},
            'address': {
                'type': 'dict',
                'nested': {
                    'city': {'type': 'str', 'min_length': 1, 'max_length': 64},
                    'house_number': {'type': 'int', 'min_amount': 1},
                },
            },
            'previous_addresses': {
                'type': 'list_dicts',
                'optional': True,
                'nested': {
                    'city': {'type': 'str', 'min_length': 1, 'max_length': 64},
                    'house_number': {'type': 'int', 'min_amount': 1},
                },
            },
        }
        self.assertEqual(self.adaptor.counter_dict, expected)
        self.assertEqual(compile_class(User), expected)
        self.assertEqual(ClassAdaptor(User).counter_dict, expected)

    def test_validate_dict_fast_path_matches_raw_maat(self):
        result = self.adaptor.validate(self.raw)
        expected = validate(self.raw, self.adaptor.counter_dict)
        self.assertEqual(result, expected)
        self.assertIs(type(result), dict)
        self.assertIs(type(result['address']), dict)
        self.assertEqual(result['role'], 'member')
        self.assertIsNone(result['nickname'])
        self.assertNotIn('tags', result)

    def test_to_instance_hydrates_plain_classes_via_dict(self):
        payload = {
            **self.raw,
            'tags': ['admin', 'core'],
            'previous_addresses': [{'city': 'Rotterdam', 'house_number': 10}],
        }
        user = self.adaptor.to_instance(payload)
        self.assertIs(type(user), User)
        self.assertEqual(user.id, 23)
        self.assertEqual(user.uid, self.valid_uid)
        self.assertEqual(user.name, 'John Doe')
        self.assertEqual(user.role, 'member')
        self.assertIsNone(user.nickname)
        self.assertEqual(user.tags, ['admin', 'core'])
        self.assertIs(type(user.address), Address)
        self.assertEqual(user.address.city, 'Amsterdam')
        self.assertEqual(user.address.house_number, 42)
        self.assertEqual(len(user.previous_addresses), 1)
        self.assertIs(type(user.previous_addresses[0]), Address)
        self.assertEqual(user.previous_addresses[0].city, 'Rotterdam')

        user2 = self.adaptor(payload)
        self.assertIs(type(user2), User)
        self.assertEqual(self.adaptor.to_dict(user), self.adaptor.to_dict(user2))

    def test_omitted_optional_field_does_not_leak_constraint_dict(self):
        user = self.adaptor.to_instance(self.raw)
        self.assertNotIn('tags', user.__dict__)
        self.assertNotIn('previous_addresses', user.__dict__)
        with self.assertRaises(AttributeError):
            _ = user.tags
        with self.assertRaises(AttributeError):
            _ = user.previous_addresses

    def test_to_dict_roundtrip_and_object_input_validation(self):
        payload = {
            **self.raw,
            'previous_addresses': [{'city': 'Utrecht', 'house_number': 7}],
        }
        user = self.adaptor.to_instance(payload)
        unwrapped = self.adaptor.to_dict(user)
        self.assertIs(type(unwrapped), dict)
        self.assertIs(type(unwrapped['address']), dict)
        self.assertIs(type(unwrapped['previous_addresses'][0]), dict)
        self.assertEqual(unwrapped['address'], {'city': 'Amsterdam', 'house_number': 42})

        revalidated = self.adaptor.validate(user)
        self.assertEqual(revalidated, unwrapped)

        class ForeignDTO:
            def __init__(self, d):
                self.__dict__ = dict(d)

        dto = ForeignDTO(self.raw)
        self.assertEqual(self.adaptor.validate(dto), self.adaptor.validate(self.raw))
        hydrated_from_dto = self.adaptor.to_instance(dto)
        self.assertIs(type(hydrated_from_dto), User)
        self.assertEqual(hydrated_from_dto.address.city, 'Amsterdam')

    def test_invalid_inputs_raise_exact_maat_invalid(self):
        with self.assertRaisesRegex(Invalid, 'key: "id" contains invalid item "-1": integer is less then 1'):
            self.adaptor.validate({**self.raw, 'id': -1})

        with self.assertRaisesRegex(Invalid, 'key: "id" contains invalid item "-1": integer is less then 1'):
            self.adaptor.to_instance({**self.raw, 'id': -1})

        with self.assertRaisesRegex(Invalid, 'invalid keys: extra_field'):
            self.adaptor.validate({**self.raw, 'extra_field': 123})

        for bad_non_dict in ([1, 2, 4], None, 42):
            with self.assertRaisesRegex(Invalid, 'not a dictionary but is of type'):
                self.adaptor.validate(bad_non_dict)
            with self.assertRaisesRegex(Invalid, 'not a dictionary but is of type'):
                self.adaptor.to_instance(bad_non_dict)

    def test_optional_variants_and_version_gated_syntax(self):
        class OptVariants:
            req_nullable: Optional[int]
            opt_nullable: Optional[str] = {'optional': True, 'max_length': 10}
            def_nullable: Optional[int] = None

        ad = ClassAdaptor(OptVariants)
        self.assertEqual(
            ad.counter_dict,
            {
                'req_nullable': {'type': 'int', 'nullable': True},
                'opt_nullable': {'type': 'str', 'nullable': True, 'optional': True, 'max_length': 10},
                'def_nullable': {'type': 'int', 'nullable': True, 'default': None},
            },
        )
        with self.assertRaisesRegex(Invalid, 'key:"req_nullable" is not set'):
            ad.validate({})
        self.assertEqual(ad.validate({'req_nullable': None}), {'req_nullable': None, 'def_nullable': None})

        if sys.version_info >= (3, 9):
            ns = {}
            exec("class BuiltinGen:\n    xs: list[int]\n    d: dict[str, Address]\n", globals(), ns)
            bg = ClassAdaptor(ns['BuiltinGen'])
            self.assertEqual(bg.counter_dict['xs'], {'type': 'list', 'nested': {'type': 'int'}})
            self.assertEqual(bg.counter_dict['d']['type'], 'aso_array')

        if sys.version_info >= (3, 10):
            ns = {}
            exec("class Pep604:\n    x: int | None = None\n", globals(), ns)
            p604 = ClassAdaptor(ns['Pep604'])
            self.assertEqual(p604.counter_dict, {'x': {'type': 'int', 'nullable': True, 'default': None}})

    def test_plain_class_inheritance_and_mro_overrides(self):
        class BaseEntity:
            id: int = {'min_amount': 5}
            role: str = 'guest'
            status: str = {'choices': ['open', 'closed']}
            cleared: int = 99
            meta: dict = {'default': {'v': 1}}

        class ChildEntity(BaseEntity):
            # Override parent's constraint dict with a concrete default value:
            id: int = 10
            # Override parent's default value with a constraint dict:
            role: str = {'min_length': 3}
            # Override parent's constraint dict with a new constraint dict:
            status: str = {'choices': ['active']}
            # Override parent's default value with a bare required annotation:
            cleared: int
            members: Dict[str, Address]
            scores: List[float] = {'min_amount': 1}

        ad = ClassAdaptor(ChildEntity)
        self.assertEqual(ad.counter_dict['id'], {'type': 'int', 'default': 10})
        self.assertEqual(ad.counter_dict['role'], {'type': 'str', 'min_length': 3})
        self.assertEqual(ad.counter_dict['status'], {'type': 'str', 'choices': ['active']})
        self.assertEqual(ad.counter_dict['cleared'], {'type': 'int'})
        self.assertEqual(ad.counter_dict['meta'], {'type': 'dict', 'default': {'v': 1}})
        self.assertEqual(ad.counter_dict['members']['type'], 'aso_array')
        self.assertEqual(ad.counter_dict['scores'], {'type': 'list', 'min_amount': 1, 'nested': {'type': 'float'}})

        child = ad.to_instance({
            'role': 'admin',
            'status': 'active',
            'cleared': 42,
            'members': {'hq': {'city': 'Delft', 'house_number': 3}},
            'scores': [9.5],
        })
        self.assertIs(type(child), ChildEntity)
        self.assertEqual(child.id, 10)
        self.assertEqual(child.cleared, 42)
        self.assertIs(type(child.members['hq']), Address)
        self.assertEqual(child.members['hq'].city, 'Delft')
        self.assertEqual(child.meta, {'v': 1})

    def test_scale_transformations_and_custom_registered_types(self):
        def parse_iso_dt(val, key=None, fmt='%Y-%m-%dT%H:%M:%S', *args, **kwargs):
            if isinstance(val, datetime):
                return val
            try:
                return datetime.strptime(val, fmt)
            except Exception:
                raise Invalid(f'key: "{key}" invalid datetime')

        orig_dt = types['datetime']
        types['datetime'] = parse_iso_dt
        types['custom_tag'] = lambda val, key=None, prefix='', **kw: f'{prefix}{val}'
        registered_transformation['strip_str'] = lambda s: s.strip()
        try:
            class Event:
                title: str = {'pre_transform': 'strip_str', 'min_length': 1}
                created_at: datetime = {'fmt': '%Y-%m-%d'}
                tag: 'custom_tag' = {'default': 'general', 'prefix': '#'}

            ad = ClassAdaptor(Event)
            raw_event = {'title': '  Launch  ', 'created_at': '2026-12-20', 'tag': 'news'}
            scaled = ad.scale(raw_event)
            self.assertEqual(scaled['title'], 'Launch')
            self.assertEqual(scaled['created_at'], datetime(2026, 12, 20))
            self.assertEqual(scaled['tag'], '#news')

            ev = ad.to_instance(raw_event)
            self.assertEqual(ev.title, 'Launch')
            self.assertEqual(ev.created_at, datetime(2026, 12, 20))
        finally:
            types['datetime'] = orig_dt
            types.pop('custom_tag', None)
            registered_transformation.pop('strip_str', None)

    def test_pep563_stringified_annotations_and_unknown_string_types(self):
        class LocalNested:
            code: int = {'min_amount': 1}

        class Pep563Model:
            __annotations__ = {
                'count': 'int',
                'label': 'Optional[str]',
                'items': 'List[int]',
                'addr': 'Address',
                'addrs': 'List[Address]',
                'local_item': 'LocalNested',
                'local_map': 'Dict[str, LocalNested]',
            }
            label = None

        ad = ClassAdaptor(Pep563Model)
        self.assertEqual(ad.counter_dict['count'], {'type': 'int'})
        self.assertEqual(ad.counter_dict['label'], {'type': 'str', 'nullable': True, 'default': None})
        self.assertEqual(ad.counter_dict['items'], {'type': 'list', 'nested': {'type': 'int'}})
        self.assertEqual(ad.counter_dict['addr']['type'], 'dict')
        self.assertEqual(ad.counter_dict['addrs']['type'], 'list_dicts')
        self.assertEqual(ad.counter_dict['local_item'], {'type': 'dict', 'nested': {'code': {'type': 'int', 'min_amount': 1}}})
        self.assertEqual(ad.counter_dict['local_map'], {'type': 'aso_array', 'nested': {'code': {'type': 'int', 'min_amount': 1}}})
        self.assertEqual(compile_class(Pep563Model), ad.counter_dict)

        with self.assertRaises(TypeError):
            class UnknownStringType:
                x: 'completely_unregistered_type'

            ClassAdaptor(UnknownStringType)

    def test_reject_silent_validation_bypasses_in_list_and_dict(self):
        # 1. Nested list[list[int]], list[dict], list[Optional[int]] must raise TypeError at startup
        for bad_list_tp in (List[List[int]], List[dict], List[Dict[str, Any]], List[Optional[int]]):
            with self.subTest(bad_list_tp=bad_list_tp):
                with self.assertRaises(TypeError):
                    class BadListModel:
                        xs: bad_list_tp

                    ClassAdaptor(BadListModel)

        # 2. Dict[int, Address] / Dict[int, Any] / Dict[str, Optional[Address]] must raise TypeError, while Dict[str, int] scalar maps are supported
        for bad_dict_tp in (Dict[int, Address], Dict[int, Any], Dict[str, Optional[Address]]):
            with self.subTest(bad_dict_tp=bad_dict_tp):
                with self.assertRaises(TypeError):
                    class BadDictModel:
                        d: bad_dict_tp

                    ClassAdaptor(BadDictModel)

        class ScalarMapModel:
            scores: Dict[str, int]

        self.assertEqual(ClassAdaptor(ScalarMapModel).validate({'scores': {'alice': 10}}), {'scores': {'alice': 10}})
        with self.assertRaises(Invalid):
            ClassAdaptor(ScalarMapModel).validate({'scores': {'alice': 'bad'}})

        # Valid bare dict / Dict / Dict[str, Any] are accepted
        class ValidBareDicts:
            a: dict
            b: Dict
            c: Dict[str, Any] = {'optional': True}
            raw_list: List = {'optional': True}

        valid_ad = ClassAdaptor(ValidBareDicts)
        self.assertEqual(valid_ad.counter_dict['a'], {'type': 'dict'})
        self.assertEqual(valid_ad.counter_dict['b'], {'type': 'dict'})
        self.assertEqual(valid_ad.counter_dict['c'], {'type': 'dict', 'optional': True})
        self.assertEqual(valid_ad.counter_dict['raw_list'], {'type': 'list', 'optional': True})

        # 3. aso_array (Dict[str, NestedClass]) supports nested classes with transforms in scale_class / to_instance
        registered_transformation['upper_city'] = lambda s: s.upper()
        try:
            class TransformedCity:
                city: str = {'transform': 'upper_city'}

            class AsoTransformBox:
                by_code: Dict[str, TransformedCity]

            inst_aso = ClassAdaptor(AsoTransformBox).to_instance({'by_code': {'nl': {'city': 'amsterdam'}}})
            self.assertEqual(inst_aso.by_code['nl'].city, 'AMSTERDAM')
        finally:
            registered_transformation.pop('upper_city', None)

    def test_reject_unknown_constraint_keys_and_slotted_classes(self):
        # Accidental dict literal default (e.g. meta: dict = {'a': 1}) or typo in constraint key raises ValueError/TypeError at startup
        with self.assertRaises(ValueError):
            class AccidentalDictDefault:
                meta: dict = {'a': 1}

            ClassAdaptor(AccidentalDictDefault)

        with self.assertRaises(ValueError):
            class TypoConstraint:
                age: int = {'min_ammount': 1}

            ClassAdaptor(TypoConstraint)

        # Slotted class without '__dict__' raises TypeError at startup
        with self.assertRaises(TypeError):
            class SlottedNoDict:
                __slots__ = ('x',)
                x: int

            ClassAdaptor(SlottedNoDict)

        # Slotted class explicitly including '__dict__' works cleanly
        class SlottedWithDict:
            __slots__ = ('__dict__',)
            x: int = {'min_amount': 1}

        ad = ClassAdaptor(SlottedWithDict)
        inst = ad.to_instance({'x': 5})
        self.assertEqual(inst.x, 5)

    def test_unsupported_annotations_and_nested_transforms_unwrapping(self):
        class ScalarUnionModel:
            x: Union[int, str]

        self.assertEqual(ClassAdaptor(ScalarUnionModel).validate({'x': 7}), {'x': 7})
        self.assertEqual(ClassAdaptor(ScalarUnionModel).validate({'x': 'ok'}), {'x': 'ok'})
        with self.assertRaises(Invalid):
            ClassAdaptor(ScalarUnionModel).validate({'x': 1.5})

        with self.assertRaises(TypeError):
            class BadNestedUnion:
                x: Union[Address, int]

            ClassAdaptor(BadNestedUnion)

        with self.assertRaises(TypeError):
            class BadComplex:
                flag: complex

            ClassAdaptor(BadComplex)

        registered_transformation['upper_city'] = lambda s: s.upper()
        try:
            class TransformedCity:
                __ignored__: int = 0
                city: str = {'transform': 'upper_city'}

            class Wrapper:
                hq: TransformedCity
                branches: List[TransformedCity] = {'optional': True}
                by_code: Dict[str, Address] = {'optional': True}

            ad = ClassAdaptor(Wrapper)
            self.assertNotIn('__ignored__', ad.counter_dict)
            self.assertTrue(ad._has_transforms)

            inst = ad.to_instance({
                'hq': {'city': 'amsterdam'},
                'branches': [{'city': 'delft'}],
                'by_code': {'nl': {'city': 'Utrecht', 'house_number': 7}},
            })
            self.assertEqual(inst.hq.city, 'AMSTERDAM')
            self.assertEqual(inst.branches[0].city, 'DELFT')
            self.assertIs(type(inst.by_code['nl']), Address)
            self.assertEqual(inst.by_code['nl'].city, 'Utrecht')

            expected_dict = {
                'hq': {'city': 'AMSTERDAM'},
                'branches': [{'city': 'DELFT'}],
                'by_code': {'nl': {'city': 'Utrecht', 'house_number': 7}},
            }
            self.assertEqual(ad.validate(inst), expected_dict)
            self.assertEqual(ad.scale(inst), expected_dict)

            city_ad = ClassAdaptor(TransformedCity)
            self.assertEqual(city_ad.validate(inst.hq), {'city': 'AMSTERDAM'})
        finally:
            registered_transformation.pop('upper_city', None)

    def test_atomic_startup_failure_leaves_class_untouched_and_rejects_empty_dict(self):
        # 1. Empty constraint dict {} is rejected as ambiguous (e.g. meta: dict = {})
        with self.assertRaises(ValueError):
            class AmbiguousEmptyDict:
                meta: dict = {}

            ClassAdaptor(AmbiguousEmptyDict)
        self.assertEqual(AmbiguousEmptyDict.__dict__.get('meta'), {})
        self.assertNotIn('__maat_constraints__', AmbiguousEmptyDict.__dict__)

        # 2. If field #2 fails compilation, field #1's constraint dict MUST still exist on cls (no half-mutated class)
        class HalfBroken:
            good_field: int = {'min_amount': 1}
            bad_field: List[List[int]]

        with self.assertRaises(TypeError):
            ClassAdaptor(HalfBroken)
        self.assertEqual(HalfBroken.__dict__.get('good_field'), {'min_amount': 1})
        self.assertNotIn('__maat_constraints__', HalfBroken.__dict__)

        # 3. Cyclic class reference fails cleanly with TypeError instead of RecursionError
        class CyclicNode:
            val: int

        CyclicNode.__annotations__['next_node'] = CyclicNode
        with self.assertRaises(TypeError):
            ClassAdaptor(CyclicNode)

    def test_400_and_800_deep_class_compilation_hydration_and_unwrapping(self):
        # 1. 800-deep class compilation + hydration + to_dict (within Python's default recursion limit;
        #    bypassing maat.validate here only for 800-deep hydration since maat.validate recurses 1 frame/level
        #    and runs at ~800 frames from top-level; we test full maat.validate + hydration at 500-deep below).
        depth_compile = 800
        cur_cls = type('Leaf800', (), {'__annotations__': {'last': int}, 'last': {'min_amount': 1}})
        for i in range(depth_compile):
            cur_cls = type(f'Node800_{i}', (), {'__annotations__': {'nested_dic': cur_cls}})
        ad800 = ClassAdaptor(cur_cls)

        raw800 = cur = {}
        for _ in range(depth_compile):
            cur['nested_dic'] = {}
            cur = cur['nested_dic']
        cur['last'] = 7

        hydrated800 = ad800._hydrate(_deep_copy_dict(raw800))
        unwrapped800 = ad800.to_dict(hydrated800)
        _assert_deep_equal(self, unwrapped800, raw800)

        # 2. Full end-to-end 600-deep ClassAdaptor.to_instance (maat.validate + _hydrate + to_dict)
        depth_e2e = 600
        cur_e2e = type('Leaf600', (), {'__annotations__': {'last': int}, 'last': {'min_amount': 1}})
        for i in range(depth_e2e):
            cur_e2e = type(f'Node600_{i}', (), {'__annotations__': {'nested_dic': cur_e2e}})
        ad600 = ClassAdaptor(cur_e2e)
        raw600 = c6 = {}
        for _ in range(depth_e2e):
            c6['nested_dic'] = {}
            c6 = c6['nested_dic']
        c6['last'] = 9
        inst600 = ad600.to_instance(raw600)
        _assert_deep_equal(self, ad600.to_dict(inst600), raw600)

        # 3. Multi-level list_dicts (List[Company] where Company itself embeds Address)
        class Company:
            name: str
            hq: Address

        class Portfolio:
            companies: List[Company]

        port_ad = ClassAdaptor(Portfolio)
        port_raw = {'companies': [{'name': 'Acme', 'hq': {'city': 'Delft', 'house_number': 1}}]}
        port_inst = port_ad.to_instance(port_raw)
        self.assertIs(type(port_inst.companies[0]), Company)
        self.assertIs(type(port_inst.companies[0].hq), Address)
        self.assertEqual(port_ad.to_dict(port_inst), port_raw)

    def test_reject_non_plain_object_inputs_at_runtime(self):
        class AllDefaultsConfig:
            port: int = 8080
            host: str = 'localhost'

        ad = ClassAdaptor(AllDefaultsConfig)

        def sample_fn():
            return 1

        class SampleClass:
            pass

        non_dict_inputs = [
            lambda: None,
            sample_fn,
            len,
            self.setUp,
            SampleClass,
            AllDefaultsConfig,
            int,
            sys,
            ValueError('boom'),
            (1, 2),
            {1, 2},
            'not_a_dict',
        ]
        for bad_input in non_dict_inputs:
            with self.subTest(bad_input=repr(bad_input)):
                with self.assertRaises(Invalid):
                    ad.validate(bad_input)
                with self.assertRaises(Invalid):
                    ad.scale(bad_input)
                with self.assertRaises(Invalid):
                    ad.to_instance(bad_input)

    def test_malformed_nested_attributes_on_object_inputs_raise_maat_invalid(self):
        class Org:
            hq: Address
            branches: List[Address] = {'optional': True}
            by_code: Dict[str, Address] = {'optional': True}

        ad = ClassAdaptor(Org)
        valid_hq = {'city': 'Amsterdam', 'house_number': 1}

        bad_payloads = [
            {'hq': 123},
            {'hq': 'not_a_dict'},
            {'hq': [1, 2]},
            # Tuple/set/str/int in list_dicts must NOT bypass list_validation or leak TypeError/AttributeError
            {'hq': valid_hq, 'branches': (valid_hq,)},
            {'hq': valid_hq, 'branches': 123},
            {'hq': valid_hq, 'branches': 'abc'},
            {'hq': valid_hq, 'branches': [123]},
            # Non-dict or bad value in aso_array must raise Invalid, not AttributeError
            {'hq': valid_hq, 'by_code': [valid_hq]},
            {'hq': valid_hq, 'by_code': 123},
            {'hq': valid_hq, 'by_code': {'nl': 123}},
        ]
        for payload in bad_payloads:
            with self.subTest(payload=payload):
                obj = object.__new__(Org)
                obj.__dict__ = dict(payload)
                with self.assertRaises(Invalid):
                    ad.validate(obj)
                with self.assertRaises(Invalid):
                    ad.scale(obj)
                with self.assertRaises(Invalid):
                    ad.to_instance(obj)

    def test_mutable_defaults_and_nested_class_defaults_never_corrupt_schema(self):
        class Country:
            code: str
            tags: List[str] = ['eu']

        class RichAddress:
            city: str
            country: Country

        class Profile:
            name: str
            tags: List[str] = ['user']
            meta: dict = {'default': {'v': 1, 'items': [10]}}
            addr: RichAddress = {'default': {'city': 'Amsterdam', 'country': {'code': 'NL'}}}
            opt_country: Optional[Country] = None
            countries: List[Country] = {'optional': True}
            country_map: Dict[str, Country] = {'optional': True}
            history: List[Address] = {'default': [{'city': 'Delft', 'house_number': 1}]}
            offices: Dict[str, Address] = {'default': {'hq': {'city': 'Utrecht', 'house_number': 7}}}

        ad = ClassAdaptor(Profile)
        # Re-compiling class with _MutableDefaultDescriptor is idempotent, and subclassing it inherits clean copy
        self.assertEqual(compile_class(Country), {'code': {'type': 'str'}, 'tags': {'type': 'list', 'default': ['eu'], 'nested': {'type': 'str'}}})

        class SubCountry(Country):
            region: str = 'EU'

        self.assertEqual(compile_class(SubCountry)['tags'], {'type': 'list', 'default': ['eu'], 'nested': {'type': 'str'}})

        # Call 1: hydrate with all defaults and mutate every nested default aggressively
        p1 = ad.to_instance({'name': 'Alice'})
        self.assertIs(type(p1.addr), RichAddress)
        self.assertIs(type(p1.addr.country), Country)
        self.assertEqual(p1.addr.country.code, 'NL')
        self.assertEqual(p1.addr.country.tags, ['eu'])
        self.assertIs(type(p1.history[0]), Address)
        self.assertIs(type(p1.offices['hq']), Address)

        p1.tags.append('mutated')
        p1.meta['v'] = 999
        p1.addr.city = 'Rotterdam'
        p1.addr.country.code = 'BE'
        p1.addr.country.tags.append('changed')
        p1.history[0].city = 'Hague'
        p1.history.append(None)
        p1.offices['hq'].city = 'Leiden'

        # Call 2: defaults must remain completely pristine across to_instance, validate, and scale
        p2 = ad.to_instance({'name': 'Bob'})
        self.assertEqual(p2.tags, ['user'])
        self.assertEqual(p2.meta, {'v': 1, 'items': [10]})
        self.assertIs(type(p2.addr), RichAddress)
        self.assertEqual(p2.addr.city, 'Amsterdam')
        self.assertIs(type(p2.addr.country), Country)
        self.assertEqual(p2.addr.country.code, 'NL')
        self.assertEqual(p2.addr.country.tags, ['eu'])
        self.assertEqual(len(p2.history), 1)
        self.assertEqual(p2.history[0].city, 'Delft')
        self.assertEqual(p2.offices['hq'].city, 'Utrecht')

        d1 = ad.validate({'name': 'Charlie'})
        d1['tags'].append('dirty')
        d1['meta']['v'] = -1
        d1['addr']['city'] = 'Dirty'
        d2 = ad.scale({'name': 'Dana'})
        self.assertEqual(d2['tags'], ['user'])
        self.assertEqual(d2['meta'], {'v': 1, 'items': [10]})
        self.assertEqual(d2['addr'], {'city': 'Amsterdam', 'country': {'code': 'NL'}})

        # Also verify nested default detachment across single, list, and aso_array nested classes
        p3 = ad.to_instance({
            'name': 'Eve',
            'addr': {'city': 'Gouda', 'country': {'code': 'NL'}},
            'countries': [{'code': 'DE'}],
            'country_map': {'fr': {'code': 'FR'}},
        })
        p3.addr.country.tags.append('extra1')
        p3.countries[0].tags.append('extra2')
        p3.country_map['fr'].tags.append('extra3')
        p4 = ad.to_instance({
            'name': 'Frank',
            'addr': {'city': 'Gouda', 'country': {'code': 'NL'}},
            'countries': [{'code': 'DE'}],
            'country_map': {'fr': {'code': 'FR'}},
        })
        self.assertEqual(p4.addr.country.tags, ['eu'])
        self.assertEqual(p4.countries[0].tags, ['eu'])
        self.assertEqual(p4.country_map['fr'].tags, ['eu'])

        # Falsy scalar and container defaults
        class FalsyDefaults:
            zero: int = 0
            fzero: float = 0.0
            empty_s: str = ''
            empty_l: List[int] = []
            empty_d: dict = {'default': {}}
            null_addr: Optional[Address] = None

        fd_ad = ClassAdaptor(FalsyDefaults)
        fd = fd_ad.to_instance({})
        self.assertEqual(fd.zero, 0)
        self.assertEqual(fd.fzero, 0.0)
        self.assertEqual(fd.empty_s, '')
        self.assertEqual(fd.empty_l, [])
        self.assertEqual(fd.empty_d, {})
        self.assertIsNone(fd.null_addr)
        self.assertEqual(fd_ad.to_dict(fd), {
            'zero': 0, 'fzero': 0.0, 'empty_s': '', 'empty_l': [], 'empty_d': {}, 'null_addr': None,
        })

    def test_mro_unannotated_overrides_default_shadowing_and_diamond_inheritance(self):
        # 1. Subclass overrides default or constraint WITHOUT repeating type annotation,
        #    and overrides parent concrete default with optional constraint without leaking parent default.
        class BaseAccount:
            role: str = 'guest'
            tier: str = 'free'
            age: int = {'min_amount': 0}

            def summary(self):
                return f'{self.tier}'

            @classmethod
            def kind(cls):
                return cls.__name__

            @staticmethod
            def ping():
                return 'pong'

        class AdminAccount(BaseAccount):
            tier = 'enterprise'
            age = {'min_amount': 21, 'optional': True}
            role: str = {'optional': True}

        admin_ad = ClassAdaptor(AdminAccount)
        # Re-compiling must be idempotent
        self.assertEqual(compile_class(AdminAccount), admin_ad.counter_dict)
        self.assertEqual(admin_ad.counter_dict, {
            'role': {'type': 'str', 'optional': True},
            'tier': {'type': 'str', 'default': 'enterprise'},
            'age': {'type': 'int', 'min_amount': 21, 'optional': True},
        })

        # Omitting optional 'role' and 'age' on AdminAccount must NOT leak 'guest' or constraint dict
        adm = admin_ad.to_instance({})
        self.assertEqual(adm.tier, 'enterprise')
        self.assertEqual(adm.summary(), 'enterprise')
        self.assertEqual(adm.kind(), 'AdminAccount')
        self.assertEqual(adm.ping(), 'pong')
        with self.assertRaises(AttributeError):
            _ = adm.role
        with self.assertRaises(AttributeError):
            _ = adm.age
        self.assertFalse(hasattr(AdminAccount, 'role'))
        self.assertFalse(hasattr(AdminAccount, 'age'))

        # Providing 'role' and 'age' works normally
        adm_full = admin_ad.to_instance({'role': 'superadmin', 'age': 30})
        self.assertEqual(adm_full.role, 'superadmin')
        self.assertEqual(adm_full.age, 30)
        with self.assertRaises(Invalid):
            admin_ad.validate({'age': 18})

        # BaseAccount itself MUST still preserve its own default 'guest'
        base_ad = ClassAdaptor(BaseAccount)
        base_inst = base_ad.to_instance({'age': 5})
        self.assertEqual(base_inst.role, 'guest')
        self.assertEqual(base_inst.tier, 'free')

        # 2. Diamond multiple inheritance: class D(B, C) where B(A) and C(A)
        class A:
            x: int = 1
            y: int = 1
            z: int = 1

        class B(A):
            x: int = 2

        class C(A):
            x: int = {'min_amount': 100}
            y: int = {'optional': True}
            z = 3

        class D(B, C):
            pass

        d_ad = ClassAdaptor(D)
        self.assertEqual(d_ad.counter_dict, {
            'x': {'type': 'int', 'default': 2},
            'y': {'type': 'int', 'optional': True},
            'z': {'type': 'int', 'default': 3},
        })
        d_inst = d_ad.to_instance({})
        self.assertEqual(d_inst.x, 2)
        self.assertEqual(d_inst.z, 3)
        with self.assertRaises(AttributeError):
            _ = d_inst.y

        # 3. Ancestor with invalid constraint overridden by child must not leave ancestor half-mutated
        class BrokenAncestor:
            bad: int = {'not_a_maat_key': 1}

        class OverridingChild(BrokenAncestor):
            bad: int = {'min_amount': 1}

        with self.assertRaises(ValueError):
            ClassAdaptor(OverridingChild)
        self.assertEqual(BrokenAncestor.__dict__.get('bad'), {'not_a_maat_key': 1})
        self.assertNotIn('__maat_constraints__', BrokenAncestor.__dict__)

    def test_reject_non_classes_builtins_special_types_and_shadowing_descriptors(self):
        import decimal
        import enum
        import pathlib
        from typing import NamedTuple, Protocol, TypedDict

        class Color(enum.Enum):
            RED = 1

        class PointNT(NamedTuple):
            x: int

        class UserTD(TypedDict):
            x: int

        class RenderProto(Protocol):
            x: int

        # Non-classes and non-plain-class types rejected at root
        bad_roots = [
            123, None, {}, 'str', object(), object.__new__(User), Any,
            int, str, float, bool, bytes, list, dict, tuple, set,
            type, object, Exception, ValueError, datetime, decimal.Decimal,
            pathlib.Path, Color, PointNT, UserTD, RenderProto,
        ]
        for bad_root in bad_roots:
            with self.subTest(bad_root=repr(bad_root)):
                with self.assertRaises(TypeError):
                    ClassAdaptor(bad_root)

        # Same non-plain unsupported types rejected as nested annotations
        for bad_ann in (Any, type, object, Exception, complex, PointNT, UserTD, RenderProto):
            with self.subTest(bad_ann=repr(bad_ann)):
                with self.assertRaises(TypeError):
                    class BadNestedAnn:
                        field: bad_ann

                    ClassAdaptor(BadNestedAnn)

        # Partially slotted class where slot descriptor shadows __dict__['x'] must fail at startup
        with self.assertRaises(TypeError):
            class PartialSlots:
                __slots__ = ('x', '__dict__')
                x: int
                y: str

            ClassAdaptor(PartialSlots)

        # @property shadowing an annotated schema field (same class or inherited) must fail at startup
        with self.assertRaises(TypeError):
            class PropertyShadowsField:
                x: int

                @property
                def x(self):
                    return 999

            ClassAdaptor(PropertyShadowsField)

        with self.assertRaises(TypeError):
            class BaseWithField:
                x: int

            class ChildPropertyShadowsInheritedField(BaseWithField):
                @property
                def x(self):
                    return 999

            ClassAdaptor(ChildPropertyShadowsInheritedField)

        # @property on a NON-field computed attribute works cleanly on hydrated instances
        class WithComputedProperty:
            first: str
            last: str

            @property
            def full_name(self):
                return f'{self.first} {self.last}'

        cp_ad = ClassAdaptor(WithComputedProperty)
        cp = cp_ad.to_instance({'first': 'Ada', 'last': 'Lovelace'})
        self.assertEqual(cp.full_name, 'Ada Lovelace')

        # Empty plain Python class works both at root and nested
        class EmptyPayload:
            pass

        class Envelope:
            id: int
            empty: EmptyPayload

        self.assertEqual(compile_class(EmptyPayload), {})
        env_ad = ClassAdaptor(Envelope)
        self.assertEqual(env_ad.counter_dict, {'id': {'type': 'int'}, 'empty': {'type': 'dict', 'nested': {}}})
        env = env_ad.to_instance({'id': 1, 'empty': {}})
        self.assertIs(type(env.empty), EmptyPayload)
        self.assertEqual(env_ad.to_dict(env), {'id': 1, 'empty': {}})
        with self.assertRaises(Invalid):
            env_ad.validate({'id': 1, 'empty': {'unexpected': 1}})

    def test_classvar_custom_bool_callable_partial_validators_and_constraint_guards(self):
        import functools
        from typing import ClassVar

        # 1. ClassVar (concrete, bare, and PEP 563 stringified) skipped as class constant
        class WithClassVars:
            MAX_ITEMS: ClassVar[int] = 50
            META_CFG: ClassVar[dict] = {'raw_class_dict': True}
            BARE_CV: ClassVar = 'v1'
            __annotations__['STR_CV'] = 'ClassVar[str]'
            STR_CV = 'hello'
            count: int = {'min_amount': 1}

        cv_ad = ClassAdaptor(WithClassVars)
        self.assertEqual(cv_ad.counter_dict, {'count': {'type': 'int', 'min_amount': 1}})
        self.assertEqual(WithClassVars.MAX_ITEMS, 50)
        self.assertEqual(WithClassVars.META_CFG, {'raw_class_dict': True})
        cv_inst = cv_ad.to_instance({'count': 3})
        self.assertEqual(cv_inst.count, 3)
        self.assertEqual(cv_inst.MAX_ITEMS, 50)
        self.assertEqual(cv_inst.META_CFG, {'raw_class_dict': True})

        # 2. Extending Maat with custom 'bool', callable validator instance, and functools.partial
        class RoundingValidator:
            def __call__(self, val, key=None, places=2, **kwargs):
                if not isinstance(val, (int, float)) or isinstance(val, bool):
                    raise Invalid(f'key: "{key}" invalid number')
                return round(float(val), places)

        def mult_validator(strict, val, key=None, factor=1, **kwargs):
            if strict and not isinstance(val, int):
                raise Invalid(f'key: "{key}" not int')
            return val * factor

        def strict_bool(val, key=None, **kwargs):
            if not isinstance(val, bool):
                raise Invalid(f'key: "{key}" not bool')
            return val

        orig_bool = types['bool']
        types['bool'] = strict_bool
        types['rounded'] = RoundingValidator()
        types['multiplied'] = functools.partial(mult_validator, True)
        try:
            class ExtendedModel:
                active: bool = True
                flags: List[bool] = {'optional': True}
                price: 'rounded' = {'places': 3}
                score: 'multiplied' = {'factor': 10}

            ext_ad = ClassAdaptor(ExtendedModel)
            res = ext_ad.to_instance({'flags': [True, False], 'price': 1.23456, 'score': 4})
            self.assertIs(res.active, True)
            self.assertEqual(res.flags, [True, False])
            self.assertEqual(res.price, 1.235)
            self.assertEqual(res.score, 40)
            with self.assertRaises(Invalid):
                ext_ad.validate({'active': 1, 'price': 1.0, 'score': 1})
        finally:
            types['bool'] = orig_bool
            types.pop('rounded', None)
            types.pop('multiplied', None)

        # Unregistered non-schema builtin type (complex) is still rejected
        with self.assertRaises(TypeError):
            class UnsupportedComplexField:
                active: complex

            ClassAdaptor(UnsupportedComplexField)

        # 3. Forbidden constraint keys ('type', 'val', 'key', 'self', 'dict', 'list', 'aso_array', and 'nested' on non-scalar-list)
        for bad_cdict in (
            {'type': 'click'},
            {'val': 123},
            {'key': 'abc'},
            {'dict': {'a': 1}},
            {'list': [1]},
            {'aso_array': {}},
            {'nested': {'x': {'type': 'int'}}},
        ):
            with self.subTest(bad_cdict=bad_cdict):
                with self.assertRaises(ValueError):
                    class BadDictConstraint:
                        payload: dict = bad_cdict

                    ClassAdaptor(BadDictConstraint)

        with self.assertRaises(ValueError):
            class BadNestedOverrideOnClass:
                addr: Address = {'nested': {}}

            ClassAdaptor(BadNestedOverrideOnClass)

        # 3b. PEP 563 (from __future__ import annotations) quoted custom string types ("'custom_type'", "Optional['custom_type']", "List['custom_type']")
        types['pep563_custom'] = lambda val, key=None, **kw: str(val)
        try:
            ns_563 = {}
            exec(
                "from __future__ import annotations\n"
                "from typing import List, Optional\n"
                "class Pep563Custom:\n"
                "    a: 'pep563_custom'\n"
                "    b: Optional['pep563_custom'] = None\n"
                "    c: List['pep563_custom'] = {'optional': True}\n",
                globals(),
                ns_563,
            )
            ad_563 = ClassAdaptor(ns_563['Pep563Custom'])
            self.assertEqual(ad_563.counter_dict, {
                'a': {'type': 'pep563_custom'},
                'b': {'type': 'pep563_custom', 'nullable': True, 'default': None},
                'c': {'type': 'list', 'optional': True, 'nested': {'type': 'pep563_custom'}},
            })
        finally:
            types.pop('pep563_custom', None)

        # 4. Valid 'nested' element constraints on List[Scalar] merge with element 'type'
        class TaggedPost:
            tags: List[str] = {'min_amount': 1, 'nested': {'min_length': 3, 'choices': ['news', 'tech']}}
            raw_meta: Dict[Any, Any] = {'optional': True}

        tp_ad = ClassAdaptor(TaggedPost)
        self.assertEqual(tp_ad.counter_dict['tags'], {
            'type': 'list',
            'min_amount': 1,
            'nested': {'type': 'str', 'min_length': 3, 'choices': ['news', 'tech']},
        })
        self.assertEqual(tp_ad.counter_dict['raw_meta'], {'type': 'dict', 'optional': True})
        self.assertEqual(tp_ad.validate({'tags': ['news']}), {'tags': ['news']})
        with self.assertRaises(Invalid):
            tp_ad.validate({'tags': ['no']})

        # Invalid inner 'nested' constraint key or mismatched inner 'type' on List[str] raises ValueError
        for bad_inner in ({'bogus': 1}, {'type': 'int'}, {}, 'not_a_dict'):
            with self.subTest(bad_inner=bad_inner):
                with self.assertRaises((ValueError, TypeError)):
                    class BadListNested:
                        tags: List[str] = {'nested': bad_inner}

                    ClassAdaptor(BadListNested)

    def test_forward_ref_resolution_module_precedence_and_decorator_wrappers(self):
        # 1. Caller local variable with same name as module global must NOT shadow module global
        def caller_with_local_shadow():
            Address = 'shadowed_local_string'  # noqa: F841

            class UsesGlobalAddress:
                __module__ = __name__
                addr: 'Address'

            return ClassAdaptor(UsesGlobalAddress), compile_class(UsesGlobalAddress)

        ad_glob, cd_glob = caller_with_local_shadow()
        self.assertEqual(cd_glob, {'addr': compile_class(Address) and {'type': 'dict', 'nested': compile_class(Address)}})
        inst = ad_glob.to_instance({'addr': {'city': 'Delft', 'house_number': 2}})
        self.assertIs(type(inst.addr), Address)

        # 2. Multi-frame helper / decorator resolving local classes 2+ stack frames up
        def schema_decorator(cls):
            return ClassAdaptor(cls)

        def compile_helper(cls):
            return compile_class(cls)

        def outer_scope():
            class LocalLeaf:
                code: int = {'min_amount': 1}

            class LocalContainer:
                single: Optional['LocalLeaf'] = None
                items: List['LocalLeaf'] = {'optional': True}
                mapping: Dict[str, 'LocalLeaf'] = {'optional': True}

            return schema_decorator(LocalContainer), compile_helper(LocalContainer), LocalLeaf

        local_ad, local_cd, leaf_cls = outer_scope()
        self.assertEqual(local_ad.counter_dict, local_cd)
        hydrated = local_ad.to_instance({
            'single': {'code': 1},
            'items': [{'code': 2}],
            'mapping': {'k': {'code': 3}},
        })
        self.assertIs(type(hydrated.single), leaf_cls)
        self.assertIs(type(hydrated.items[0]), leaf_cls)
        self.assertIs(type(hydrated.mapping['k']), leaf_cls)

        # 3. Indirect cycle A -> B -> A raises TypeError atomically leaving both classes untouched
        def build_indirect_cycle():
            class NodeA:
                val: int = {'min_amount': 1}
                bs: List['NodeB']

            class NodeB:
                label: str = {'min_length': 1}
                back: Dict[str, NodeA]

            with self.assertRaises(TypeError):
                ClassAdaptor(NodeA)
            self.assertEqual(NodeA.__dict__.get('val'), {'min_amount': 1})
            self.assertEqual(NodeB.__dict__.get('label'), {'min_length': 1})
            self.assertNotIn('__maat_constraints__', NodeA.__dict__)
            self.assertNotIn('__maat_constraints__', NodeB.__dict__)

        build_indirect_cycle()

    def test_post_transforms_skip_failed_empty_list_protected_and_field_name_collisions(self):
        from maat import protected

        # 1. Post-transform turning nested class dict into JSON string + empty_list + skip_failed
        class ItemBox:
            sub: Address = {'transform': 'json'}
            subs: List[Address] = {'skip_failed': True}
            tags: List[str] = {'empty_list': None, 'optional': True}
            uids: List[UUID] = {'optional': True}

        box_ad = ClassAdaptor(ItemBox)
        raw_box = {
            'sub': {'city': 'Delft', 'house_number': 5},
            'subs': [
                {'city': 'Bad', 'house_number': -10},
                {'city': 'Good', 'house_number': 3},
            ],
            'tags': [],
            'uids': [self.valid_uid],
        }
        box = box_ad.to_instance(raw_box)
        self.assertIsInstance(box.sub, str)
        self.assertEqual(len(box.subs), 1)
        self.assertIs(type(box.subs[0]), Address)
        self.assertEqual(box.subs[0].city, 'Good')
        self.assertIsNone(box.tags)
        self.assertEqual(box.uids, [self.valid_uid])

        # 2. Diamond shared nested class counter_dict independence
        class Order:
            billing: Address
            shipping: Address

        order_cd = compile_class(Order)
        self.assertIsNot(order_cd['billing']['nested'], order_cd['shipping']['nested'])
        order_cd['billing']['nested']['city']['min_length'] = 99
        self.assertEqual(order_cd['shipping']['nested']['city']['min_length'], 1)

        # 3. Field names colliding with validator/model methods work cleanly on zero-inheritance plain instances
        class MethodNameFields:
            validate: str
            scale: int
            to_dict: str = 'raw'
            to_instance: str = 'inst'
            counter_dict: str = 'cd'
            type: str = 'item'
            default: str = 'd'
            _private: int = {'min_amount': 1}

        mn_ad = ClassAdaptor(MethodNameFields)
        mn = mn_ad.to_instance({'validate': 'ok', 'scale': 7, '_private': 3})
        self.assertEqual(mn.validate, 'ok')
        self.assertEqual(mn.scale, 7)
        self.assertEqual(mn.to_dict, 'raw')
        self.assertEqual(mn.to_instance, 'inst')
        self.assertEqual(mn.counter_dict, 'cd')
        self.assertEqual(mn.type, 'item')
        self.assertEqual(mn.default, 'd')
        self.assertEqual(mn._private, 3)
        self.assertEqual(mn_ad.validate(mn), mn_ad.to_dict(mn))

        # 4. Nullable + optional nested list: omitted vs explicit None roundtrip
        class NullableOptionalNested:
            addrs: Optional[List[Address]] = {'optional': True}
            single: Optional[Address] = {'optional': True}

        no_ad = ClassAdaptor(NullableOptionalNested)
        omitted = no_ad.to_instance({})
        with self.assertRaises(AttributeError):
            _ = omitted.addrs
        self.assertEqual(no_ad.to_dict(omitted), {})

        explicit_none = no_ad.to_instance({'addrs': None, 'single': None})
        self.assertIsNone(explicit_none.addrs)
        self.assertIsNone(explicit_none.single)
        self.assertEqual(no_ad.to_dict(explicit_none), {'addrs': None, 'single': None})
        self.assertEqual(no_ad.validate(explicit_none), {'addrs': None, 'single': None})

        # 5. @protected(compile_class(...)) integration
        class CreateUserArgs:
            name: str = {'min_length': 2}
            age: int = {'cast': True, 'min_amount': 18}
            role: str = 'member'

        @protected(compile_class(CreateUserArgs))
        def create_user(name, age, role='member'):
            return f'{name}:{age}:{role}'

        self.assertEqual(create_user('Alice', '25'), 'Alice:25:member')
        with self.assertRaises(Invalid):
            create_user('Alice', '12')

        # 6. Dict subclass and direct to_dict(dict) handling
        class CustomDict(dict):
            pass

        cd_in = CustomDict(self.raw)
        self.assertEqual(self.adaptor.validate(cd_in), self.adaptor.validate(self.raw))
        self.assertEqual(self.adaptor.to_dict(self.raw), self.raw)

    def test_weakref_cache_top_level_functions_and_compile_class_copy_safety(self):
        import gc
        import weakref

        ClassAdapter = getattr(_top_maat, 'ClassAdapter')
        validate_class = getattr(_top_maat, 'validate_class')
        scale_class = getattr(_top_maat, 'scale_class')
        to_instance_fn = getattr(_top_maat, 'to_instance')
        to_dict_fn = getattr(_top_maat, 'to_dict')

        self.assertIs(ClassAdapter, ClassAdaptor)

        # 1. ClassAdaptor / ClassAdapter hits WeakKeyDictionary cache (same instance, O(1) lookup)
        ad1 = ClassAdaptor(User)
        ad2 = ClassAdapter(User)
        self.assertIs(ad1, ad2)

        # 2. compile_class returns a defensive deep copy so caller mutations never corrupt cached adaptor
        cd_copy = compile_class(User)
        cd_copy['id']['min_amount'] = 999999
        cd_copy['address']['nested']['house_number']['min_amount'] = 999999
        self.assertEqual(ClassAdaptor(User).counter_dict['id']['min_amount'], 1)
        self.assertEqual(ClassAdaptor(User).counter_dict['address']['nested']['house_number']['min_amount'], 1)

        # 3. Zero-setup top-level functions matching Maat's (data, cls) signature
        validated = validate_class(self.raw, User)
        self.assertEqual(validated, self.adaptor.validate(self.raw))

        user = to_instance_fn(self.raw, User)
        self.assertIs(type(user), User)
        self.assertEqual(user.address.city, 'Amsterdam')

        # to_dict infers type(user) automatically when cls is omitted, and accepts explicit cls for foreign DTOs
        self.assertEqual(to_dict_fn(user), validated)
        self.assertEqual(to_dict_fn(user, User), validated)
        self.assertEqual(to_dict_fn(validated), validated)

        class ForeignUserDTO:
            pass

        dto = ForeignUserDTO()
        dto.__dict__ = dict(self.raw)
        self.assertEqual(to_dict_fn(dto, User), self.raw)
        self.assertEqual(validate_class(dto, User), validated)
        with self.assertRaises(TypeError):
            to_dict_fn(123)

        # scale_class runs transformations
        registered_transformation['upper_tag'] = lambda s: s.upper()
        try:
            class ScaledNote:
                label: str = {'transform': 'upper_tag'}

            self.assertEqual(scale_class({'label': 'hi'}, ScaledNote), {'label': 'HI'})
            self.assertEqual(to_instance_fn({'label': 'hi'}, ScaledNote).label, 'HI')
        finally:
            registered_transformation.pop('upper_tag', None)

        # 4. Dynamically created classes are garbage-collected (no memory leak in _CACHE)
        def make_ephemeral():
            class EphemeralSchema:
                x: int = {'min_amount': 1}

            self.assertEqual(validate_class({'x': 5}, EphemeralSchema), {'x': 5})
            return weakref.ref(EphemeralSchema)

        ref = make_ephemeral()
        gc.collect()
        self.assertIsNone(ref())

    def test_annotated_constraints_and_field_default_factory_on_plain_classes(self):
        from dataclasses import field
        try:
            from typing import Annotated
        except ImportError:
            self.skipTest('typing.Annotated requires Python 3.9+')

        validate_class = getattr(_top_maat, 'validate_class')
        to_instance_fn = getattr(_top_maat, 'to_instance')
        to_dict_fn = getattr(_top_maat, 'to_dict')

        calls = []

        def next_seq():
            calls.append(1)
            return len(calls)

        # Mix Annotated[T, {...}], legacy '= {...}', concrete defaults, and field(default_factory=...) in one plain class
        class MixedPlainModel:
            # Annotated with non-dict doc metadata + Maat constraint dict
            id: Annotated[int, 'primary key', {'min_amount': 1}]
            # Annotated + concrete default value
            role: Annotated[str, {'choices': ['member', 'admin']}] = 'member'
            # Annotated Optional with None default
            nickname: Annotated[Optional[str], {'max_length': 20}] = None
            # Nested Annotated scalar list elements + outer list constraint
            tags: Annotated[List[Annotated[str, {'min_length': 2}]], {'min_amount': 1}] = field(
                default_factory=lambda: ['core']
            )
            # Legacy Maat constraint dict syntax coexisting in same class
            legacy_score: int = {'min_amount': 0, 'max_amount': 100}
            # field(default_factory=dict) on a plain non-dataclass (no {'default': {}} needed!)
            meta: dict = field(default_factory=dict)
            # Dynamic factory should NOT be called at startup compilation time
            seq: int = field(default_factory=next_seq)
            # field(metadata=...) on plain class
            code: int = field(default=7, metadata={'min_amount': 1})

        # Compiling MixedPlainModel must not invoke dynamic default_factory at startup
        ad = ClassAdaptor(MixedPlainModel)
        self.assertEqual(len(calls), 0)
        # Pure Annotated fields leave zero dict attributes needing cleanup, and field() descriptor is cleanly stripped
        self.assertFalse(hasattr(MixedPlainModel, 'meta'))

        m1 = to_instance_fn({'id': 10, 'legacy_score': 50}, MixedPlainModel)
        m1.meta['k'] = 'mutated'
        m1.tags.append('extra')
        m2 = to_instance_fn({'id': 11, 'legacy_score': 60}, MixedPlainModel)

        self.assertEqual(m1.role, 'member')
        self.assertIsNone(m1.nickname)
        self.assertEqual(m1.code, 7)
        self.assertEqual(m1.seq, 1)
        self.assertEqual(m2.seq, 2)
        self.assertEqual(m2.meta, {})
        self.assertEqual(m2.tags, ['core'])
        self.assertEqual(to_dict_fn(m2)['seq'], 2)

        # compile_class materializes factory defaults cleanly for raw maat.validate
        raw_cd = compile_class(MixedPlainModel)
        self.assertEqual(raw_cd['meta'], {'type': 'dict', 'default': {}})
        self.assertEqual(raw_cd['tags'], {
            'type': 'list',
            'min_amount': 1,
            'default': ['core'],
            'nested': {'type': 'str', 'min_length': 2},
        })

        # Constraint failures on Annotated fields raise exact maat.Invalid
        with self.assertRaises(Invalid):
            validate_class({'id': 0, 'legacy_score': 50}, MixedPlainModel)
        with self.assertRaises(Invalid):
            validate_class({'id': 1, 'legacy_score': 50, 'tags': ['x']}, MixedPlainModel)
        with self.assertRaises(Invalid):
            validate_class({'id': 1, 'legacy_score': 50, 'role': 'guest'}, MixedPlainModel)

        # Invalid constraint key inside Annotated or metadata on List[Annotated[NestedClass, ...]] raises ValueError/TypeError
        with self.assertRaises(ValueError):
            class BadAnnotatedKey:
                x: Annotated[int, {'not_a_valid_key': 1}]

            ClassAdaptor(BadAnnotatedKey)

        with self.assertRaises(TypeError):
            class BadAnnotatedNestedClassList:
                addrs: List[Annotated[Address, {'min_amount': 1}]]

            ClassAdaptor(BadAnnotatedNestedClassList)

        # PEP 563 (from __future__ import annotations) with Annotated
        ns_563 = {}
        exec(
            "from __future__ import annotations\n"
            "from typing import Annotated, Optional\n"
            "class Pep563Annotated:\n"
            "    x: Annotated[int, {'min_amount': 1}] = 5\n"
            "    y: Annotated[Optional[str], {'max_length': 8}] = None\n",
            globals(),
            ns_563,
        )
        self.assertEqual(validate_class({}, ns_563['Pep563Annotated']), {'x': 5, 'y': None})

    def test_any_dataclass_variant_standard_frozen_slots_inheritance_and_metadata(self):
        from dataclasses import FrozenInstanceError, InitVar, dataclass, field
        from typing import ClassVar
        try:
            from typing import Annotated
        except ImportError:
            Annotated = None

        validate_class = getattr(_top_maat, 'validate_class')
        to_instance_fn = getattr(_top_maat, 'to_instance')
        to_dict_fn = getattr(_top_maat, 'to_dict')

        # 1. Standard @dataclass with field(default_factory=...), field(metadata=...), InitVar, ClassVar
        @dataclass
        class GeoPoint:
            lat: float = field(metadata={'min_amount': -90.0, 'max_amount': 90.0})
            lng: float = field(metadata={'maat': {'min_amount': -180.0, 'max_amount': 180.0}, 'doc': 'longitude'})

        @dataclass
        class BaseRecord:
            VERSION: ClassVar[int] = 1
            debug_token: InitVar[str] = ''
            id: int = field(default=1, metadata={'min_amount': 1})
            meta: dict = field(default_factory=dict)
            tags: List[str] = field(default_factory=list)

        @dataclass
        class WarehouseDC(BaseRecord):
            name: str = field(default='HQ', metadata={'min_length': 2})
            point: Optional[GeoPoint] = None
            plain_addr: Optional[Address] = None

        raw_wh = {
            'id': 7,
            'name': 'Amsterdam Hub',
            'point': {'lat': 52.37, 'lng': 4.89},
            'plain_addr': {'city': 'Amsterdam', 'house_number': 42},
        }
        wh1 = to_instance_fn(raw_wh, WarehouseDC)
        wh2 = to_instance_fn(raw_wh, WarehouseDC)
        self.assertIs(type(wh1), WarehouseDC)
        self.assertIs(type(wh1.point), GeoPoint)
        self.assertIs(type(wh1.plain_addr), Address)
        self.assertEqual(wh1.point, GeoPoint(52.37, 4.89))
        self.assertEqual(wh1.meta, {})
        self.assertEqual(wh1.tags, [])
        self.assertIn('WarehouseDC(', repr(wh1))

        # Roundtrip dataclass instance -> dict and object validation
        expected_wh_dict = validate_class(raw_wh, WarehouseDC)
        self.assertEqual(to_dict_fn(wh1), expected_wh_dict)
        self.assertEqual(validate_class(wh1, WarehouseDC), expected_wh_dict)

        # Normal Python instantiation of @dataclass still works cleanly (class not corrupted!)
        direct_pt = GeoPoint(10.0, 20.0)
        self.assertEqual(validate_class(direct_pt, GeoPoint), {'lat': 10.0, 'lng': 20.0})
        with self.assertRaises(Invalid):
            validate_class({'lat': 120.0, 'lng': 0.0}, GeoPoint)

        # 2. Frozen @dataclass(frozen=True) — hydrated via object.__setattr__, remains immutable & hashable
        @dataclass(frozen=True)
        class FrozenCoord:
            x: int = field(metadata={'min_amount': 0})
            y: int = 0

        fc = to_instance_fn({'x': 5, 'y': 9}, FrozenCoord)
        self.assertEqual(fc, FrozenCoord(5, 9))
        self.assertEqual(hash(fc), hash(FrozenCoord(5, 9)))
        self.assertEqual(to_dict_fn(fc), {'x': 5, 'y': 9})
        with self.assertRaises(FrozenInstanceError):
            fc.x = 99

        # 3. Python 3.10+ @dataclass(slots=True), @dataclass(frozen=True, slots=True), and @dataclass(kw_only=True)
        if sys.version_info >= (3, 10) and Annotated is not None:
            ns_dc = {'Annotated': Annotated, 'Address': Address}
            exec(
                "from dataclasses import KW_ONLY, dataclass, field\n"
                "@dataclass(slots=True)\n"
                "class SlottedItem:\n"
                "    sku: Annotated[str, {'min_length': 2}]\n"
                "    qty: Annotated[int, {'min_amount': 1}] = 1\n"
                "    note: Annotated[str, {'optional': True}] = field(init=False)\n"
                "    meta: dict = field(default_factory=dict)\n"
                "\n"
                "@dataclass(frozen=True, slots=True, kw_only=True)\n"
                "class FrozenSlottedOrder:\n"
                "    _: KW_ONLY\n"
                "    order_id: Annotated[int, {'min_amount': 1}]\n"
                "    items: list[SlottedItem]\n"
                "    shipping: Address\n",
                ns_dc,
            )
            SlottedItem = ns_dc['SlottedItem']
            FrozenSlottedOrder = ns_dc['FrozenSlottedOrder']

            si = to_instance_fn({'sku': 'KB'}, SlottedItem)
            self.assertEqual(si.sku, 'KB')
            self.assertEqual(si.qty, 1)
            self.assertEqual(si.meta, {})
            with self.assertRaises(AttributeError):
                _ = si.note
            self.assertEqual(to_dict_fn(si), {'sku': 'KB', 'qty': 1, 'meta': {}})

            order_raw = {
                'order_id': 42,
                'items': [{'sku': 'KB', 'qty': 2, 'note': 'gift'}],
                'shipping': {'city': 'Delft', 'house_number': 3},
            }
            fso = to_instance_fn(order_raw, FrozenSlottedOrder)
            self.assertIs(type(fso), FrozenSlottedOrder)
            self.assertIs(type(fso.items[0]), SlottedItem)
            self.assertEqual(fso.items[0].note, 'gift')
            self.assertIs(type(fso.shipping), Address)
            self.assertEqual(to_dict_fn(fso), validate_class(order_raw, FrozenSlottedOrder))
            self.assertEqual(validate_class(fso, FrozenSlottedOrder), to_dict_fn(fso))
            with self.assertRaises((FrozenInstanceError, TypeError, AttributeError)):
                fso.order_id = 99

    def test_protected_accepts_class_adaptor_and_annotated_functions_directly(self):
        from dataclasses import dataclass, field
        from maat import protected

        # 1. @protected(PlainClass) and @protected(Dataclass) and @protected(ClassAdaptor(Cls))
        class AccountSpec:
            username: str = {'min_length': 3}
            age: int = {'cast': True, 'min_amount': 18}
            role: str = 'member'

        @dataclass
        class AccountDCSpec:
            username: str = field(metadata={'min_length': 3})
            age: int = field(metadata={'cast': True, 'min_amount': 18})
            role: str = 'member'

        @protected(AccountSpec)
        def create_from_plain(username, age, role='member'):
            """Docstring preserved."""
            return (username, age, role)

        @protected(AccountDCSpec, fail_is_none=True)
        def create_from_dc(username, age, role='member'):
            return (username, age, role)

        @protected(ClassAdaptor(AccountSpec), custom_exception=ValueError('bad account'))
        def create_from_adaptor(username, age, role='member'):
            return (username, age, role)

        self.assertEqual(create_from_plain.__name__, 'create_from_plain')
        self.assertEqual(create_from_plain.__doc__, 'Docstring preserved.')
        self.assertEqual(create_from_plain('alice', '22'), ('alice', 22, 'member'))
        with self.assertRaises(Invalid):
            create_from_plain('al', '22')

        self.assertEqual(create_from_dc('bob', '30', 'admin'), ('bob', 30, 'admin'))
        self.assertIsNone(create_from_dc('bob', '12'))

        self.assertEqual(create_from_adaptor('carol', 25), ('carol', 25, 'member'))
        with self.assertRaisesRegex(ValueError, 'bad account'):
            create_from_adaptor('carol', 10)

        # 2. Bare @protected and @protected(fail_is_none=True) directly on an annotated function!
        try:
            from typing import Annotated
        except ImportError:
            Annotated = None

        if Annotated is not None:
            @protected
            def register_user(
                username: Annotated[str, {'min_length': 3}],
                age: Annotated[int, {'cast': True, 'min_amount': 18}],
                role: str = 'member',
            ) -> dict:
                return {'username': username, 'age': age, 'role': role}

            @protected(fail_is_none=True)
            def try_register_user(
                username: Annotated[str, {'min_length': 3}],
                age: int = 21,
            ):
                return (username, age)

            self.assertEqual(register_user.__name__, 'register_user')
            self.assertEqual(register_user('dave', '28'), {'username': 'dave', 'age': 28, 'role': 'member'})
            with self.assertRaises(Invalid):
                register_user('dave', '14')

            self.assertEqual(try_register_user('erin'), ('erin', 21))
            self.assertIsNone(try_register_user('e'))

        # Unannotated parameter or *args/**kwargs on bare @protected raises TypeError at decoration time
        with self.assertRaises(TypeError):
            @protected
            def missing_ann(x):
                return x

        with self.assertRaises(TypeError):
            @protected
            def has_varargs(x: int, *args: int):
                return x


# ---------------------------------------------------------------------------
# Full-Suite Reuse Harness: counter_dict -> plain Python class -> ClassAdaptor
# Re-runs Maat's entire existing test suite through ClassAdaptor without
# modifying a single line of any existing test file.
# ---------------------------------------------------------------------------
import maat as _maat_pkg  # noqa: E402
import maat.extras as _maat_extras  # noqa: E402
from tests import (  # noqa: E402
    test_corner_case as _mod_corner,
    test_extend_types as _mod_extend,
    test_new_syntax as _mod_new_syntax,
    test_validation_edge_case as _mod_edge_case,
    test_validation_for_documentation as _mod_docs,
    test_validation_on_encrypted_values as _mod_encrypt,
    tests as _mod_tests,
    tests_serializer as _mod_serializer,
)

_SCALAR_ANNOTATION_MAP = {
    'int': int,
    'str': str,
    'float': float,
    'uuid': UUID,
}


def counter_dict_to_class(root_counter_dict):
    """Iteratively compile any Maat counter_dict into a hierarchy of plain Python classes."""
    built = {}
    stack = [(root_counter_dict, False)]
    cls_seq = 0

    while stack:
        cdict, ready = stack.pop()
        cid = id(cdict)
        if cid in built:
            continue
        if not ready:
            stack.append((cdict, True))
            for spec in cdict.values():
                if 'nested' in spec and spec.get('type') in ('dict', 'list_dicts', 'aso_array'):
                    ncid = id(spec['nested'])
                    if ncid not in built:
                        stack.append((spec['nested'], False))
            continue

        annotations = {}
        attrs = {}
        for field_name, spec in cdict.items():
            tp_name = spec.get('type')
            rem = {k: v for k, v in spec.items() if k != 'type'}
            is_nullable = rem.get('nullable') is True
            if is_nullable:
                rem.pop('nullable')

            if tp_name == 'dict':
                if 'nested' in rem:
                    ann = built[id(rem.pop('nested'))]
                else:
                    ann = dict
            elif tp_name == 'list_dicts' and 'nested' in rem:
                ann = List[built[id(rem.pop('nested'))]]
            elif tp_name == 'aso_array' and 'nested' in rem:
                ann = Dict[str, built[id(rem.pop('nested'))]]
            elif tp_name == 'list':
                if 'nested' in rem and set(rem['nested'].keys()) == {'type'}:
                    inner_type_str = rem.pop('nested')['type']
                    inner_ann = _SCALAR_ANNOTATION_MAP.get(inner_type_str, inner_type_str)
                    ann = List[inner_ann]
                else:
                    ann = List
            else:
                ann = _SCALAR_ANNOTATION_MAP.get(tp_name, tp_name)

            if is_nullable:
                ann = Optional[ann]
            annotations[field_name] = ann

            if set(rem.keys()) == {'default'} and not isinstance(rem['default'], dict):
                attrs[field_name] = rem['default']
            elif rem:
                attrs[field_name] = rem

        cls_seq += 1
        ns = {'__annotations__': annotations}
        ns.update(attrs)
        built[cid] = type(f'GeneratedPlainClass_{cls_seq}', (), ns)

    return built[id(root_counter_dict)]


def _deep_copy_dict(root):
    out_root = {}
    stack = [(root, out_root)]
    while stack:
        src, dst = stack.pop()
        for k, v in src.items():
            if type(v) is dict:
                child = {}
                dst[k] = child
                stack.append((v, child))
            elif type(v) is list:
                dst[k] = [dict(x) if type(x) is dict else x for x in v]
            else:
                dst[k] = v
    return out_root


def _assert_deep_equal(test_case, left, right):
    """Iterative deep-dict equality assertion safe for 800+ nested dicts (where CPython dict.__eq__ hits C recursion limit)."""
    stack = [(left, right)]
    while stack:
        a, b = stack.pop()
        if type(a) is dict and type(b) is dict:
            test_case.assertEqual(set(a.keys()), set(b.keys()))
            for k in a:
                stack.append((a[k], b[k]))
        elif type(a) is list and type(b) is list:
            test_case.assertEqual(len(a), len(b))
            for x, y in zip(a, b):
                stack.append((x, y))
        else:
            test_case.assertEqual(a, b)


class _AdaptorHarnessMixin:
    _patch_targets = ()

    def _run_via_adaptor(self, mode, input_dict, counter_dict):
        cls = counter_dict_to_class(counter_dict)
        ad = ClassAdaptor(cls)
        _assert_deep_equal(self, ad.counter_dict, counter_dict)
        out_dict = ad.validate(input_dict) if mode == 'validate' else ad.scale(input_dict)
        inst = ad.to_instance(input_dict)
        self.assertIs(type(inst), cls)
        _assert_deep_equal(self, ad.to_dict(inst), out_dict)
        return out_dict

    def setUp(self):
        v_fn = lambda data, schema: self._run_via_adaptor('validate', data, schema)  # noqa: E731
        s_fn = lambda data, schema: self._run_via_adaptor('scale', data, schema)  # noqa: E731
        patches = [
            (_maat_pkg, 'validate', v_fn),
            (_maat_pkg, 'scale', s_fn),
            (_maat_extras, 'scale', s_fn),
        ]
        for mod in self._patch_targets:
            if hasattr(mod, 'validate'):
                patches.append((mod, 'validate', v_fn))
            if hasattr(mod, 'scale'):
                patches.append((mod, 'scale', s_fn))
        for obj, attr, replacement in patches:
            orig = getattr(obj, attr)
            setattr(obj, attr, replacement)
            self.addCleanup(setattr, obj, attr, orig)
        super().setUp()


class TestSuiteValidateViaClassAdaptor(_AdaptorHarnessMixin, _mod_tests.TestValidation):
    _patch_targets = (_mod_tests,)


class TestSuiteWrongInputValidateViaClassAdaptor(_AdaptorHarnessMixin, _mod_tests.ValidatorWrongInputTests):
    _patch_targets = (_mod_tests,)

    def test_not_set_type(self):
        cls = counter_dict_to_class({'id': {'type': 'integer'}})
        with self.assertRaises(TypeError):
            ClassAdaptor(cls)

    def test_validate_custom_validation_context_list_type_is_not_set(self):
        cls = counter_dict_to_class({
            'id': {'type': 'int', 'min_amount': 1},
            'addresses': {'type': 'list', 'nested': {'type': 'not_registered'}},
        })
        with self.assertRaises(TypeError):
            ClassAdaptor(cls)


class TestSuiteDecoratorValidateViaClassAdaptor(_AdaptorHarnessMixin, _mod_tests.TestValidationDecorator):
    _patch_targets = (_mod_tests,)


class TestSuiteScaleViaClassAdaptor(_AdaptorHarnessMixin, _mod_serializer.TestValidation):
    _patch_targets = (_mod_serializer,)


class TestSuiteWrongInputScaleViaClassAdaptor(_AdaptorHarnessMixin, _mod_serializer.ValidatorWrongInputTests):
    _patch_targets = (_mod_serializer,)

    def test_not_set_type(self):
        cls = counter_dict_to_class({'id': {'type': 'integer'}})
        with self.assertRaises(TypeError):
            ClassAdaptor(cls)

    def test_validate_custom_validation_context_list_type_is_not_set(self):
        cls = counter_dict_to_class({
            'id': {'type': 'int', 'min_amount': 1},
            'addresses': {'type': 'list', 'nested': {'type': 'not_registered'}},
        })
        with self.assertRaises(TypeError):
            ClassAdaptor(cls)


class TestSuiteDecoratorScaleViaClassAdaptor(_AdaptorHarnessMixin, _mod_serializer.TestValidationDecorator):
    _patch_targets = (_mod_serializer,)


class TestSuiteCornerCasesViaClassAdaptor(_AdaptorHarnessMixin, _mod_corner.TestCornerCasesDict):
    _patch_targets = (_mod_corner,)


class TestSuiteExtendTypesViaClassAdaptor(_AdaptorHarnessMixin, _mod_extend.TestExtendMaat):
    _patch_targets = (_mod_extend,)


class TestSuiteNewSyntaxViaClassAdaptor(_AdaptorHarnessMixin, _mod_new_syntax.TestNewSyntaxValidation):
    _patch_targets = (_mod_new_syntax,)


class TestSuiteDocsViaClassAdaptor(_AdaptorHarnessMixin, _mod_docs.TestValidations):
    _patch_targets = (_mod_docs,)


class TestSuiteEncryptDecryptViaClassAdaptor(_AdaptorHarnessMixin, _mod_encrypt.TestEncryptDecrypt):
    _patch_targets = (_mod_encrypt,)

    def _run_via_adaptor(self, mode, input_dict, counter_dict):
        cls = counter_dict_to_class(counter_dict)
        ad = ClassAdaptor(cls)
        _assert_deep_equal(self, ad.counter_dict, counter_dict)
        out_dict = ad.validate(input_dict) if mode == 'validate' else ad.scale(input_dict)
        inst = ad.to_instance(input_dict)
        self.assertIs(type(inst), cls)
        inst_dict = ad.to_dict(inst)
        self.assertNotEqual(inst_dict, out_dict)
        _assert_deep_equal(
            self,
            {k: _mod_encrypt.decode(v) for k, v in inst_dict.items()},
            {k: _mod_encrypt.decode(v) for k, v in out_dict.items()},
        )
        return out_dict


class _SingleFieldValidatorMixin:
    """Routes single-field validator tests (ValidatorTests & Hypothesis property tests) through ClassAdaptor."""
    _target_mod = None

    def _wrap_validator(self, annotation_tp):
        def _wrapped(val, key=None, **kwargs):
            constraints = {k: v for k, v in kwargs.items() if v is not None}
            ns = {'__annotations__': {'field': annotation_tp}}
            if constraints:
                ns['field'] = constraints
            cls = type('SingleFieldPlainClass', (), ns)
            ad = ClassAdaptor(cls)
            field_key = 'field' if key is None else str(key)
            if field_key != 'field':
                ns = {'__annotations__': {field_key: annotation_tp}}
                if constraints:
                    ns[field_key] = constraints
                ad = ClassAdaptor(type('SingleFieldPlainClass', (), ns))
            res = ad.validate({field_key: val})
            inst = ad.to_instance({field_key: val})
            self.assertEqual(ad.to_dict(inst), res)
            return res[field_key]
        return _wrapped

    def setUp(self):
        mapping = [
            ('str_validation', str),
            ('int_validation', int),
            ('float_validation', float),
            ('list_validation', List),
            ('dict_validation', dict),
            ('uuid_validation', UUID),
        ]
        for attr, tp in mapping:
            if hasattr(self._target_mod, attr):
                orig = getattr(self._target_mod, attr)
                setattr(self._target_mod, attr, self._wrap_validator(tp))
                self.addCleanup(setattr, self._target_mod, attr, orig)
        super().setUp()


class TestSuiteValidatorTestsViaClassAdaptor(_SingleFieldValidatorMixin, _mod_tests.ValidatorTests):
    _target_mod = _mod_tests


class TestSuiteSerializerValidatorTestsViaClassAdaptor(_SingleFieldValidatorMixin, _mod_serializer.ValidatorTests):
    _target_mod = _mod_serializer


class TestSuiteStrCastEdgeCaseViaClassAdaptor(_SingleFieldValidatorMixin, _mod_edge_case.TestHandleStrCast):
    _target_mod = _mod_edge_case

    def _wrap_validator(self, annotation_tp):
        base_wrapped = super()._wrap_validator(annotation_tp)
        return lambda val, key=None, **kw: base_wrapped(val, key='None' if key is None else key, **kw)


# ---------------------------------------------------------------------------
# Property-Based Fuzzing (Hypothesis): Random Schemas & Arbitrary Payloads
# Verifies exact out -> inner -> out equivalence with core maat.validate
# ---------------------------------------------------------------------------
from hypothesis import example, given, settings  # noqa: E402
import hypothesis.strategies as st  # noqa: E402


@st.composite
def _leaf_spec_strategy(draw):
    tp = draw(st.sampled_from(['int', 'str', 'float']))
    spec = {'type': tp}
    if tp == 'int':
        if draw(st.booleans()):
            lo = draw(st.integers(-50, 50))
            spec['min_amount'] = lo
            if draw(st.booleans()):
                spec['max_amount'] = draw(st.integers(lo, lo + 100))
        if draw(st.booleans()):
            spec['cast'] = True
    elif tp == 'str':
        if draw(st.booleans()):
            lo = draw(st.integers(0, 5))
            spec['min_length'] = lo
            if draw(st.booleans()):
                spec['max_length'] = draw(st.integers(lo, lo + 20))
    else:
        if draw(st.booleans()):
            spec['min_amount'] = draw(st.integers(-20, 20))
    mode = draw(st.sampled_from(['required', 'optional', 'nullable', 'default']))
    if mode == 'optional':
        spec['optional'] = True
    elif mode == 'nullable':
        spec['nullable'] = True
    elif mode == 'default':
        spec['default'] = 1 if tp == 'int' else ('ok' if tp == 'str' else 1.5)
    return spec


@st.composite
def _schema_and_payload_strategy(draw):
    leaf_fields = draw(st.dictionaries(
        st.sampled_from(['a', 'b', 'c']),
        _leaf_spec_strategy(),
        min_size=1,
        max_size=3,
    ))
    sub_fields = draw(st.dictionaries(
        st.sampled_from(['x', 'y']),
        _leaf_spec_strategy(),
        min_size=1,
        max_size=2,
    ))
    schema = dict(leaf_fields)
    nest_kind = draw(st.sampled_from(['none', 'dict', 'list_dicts', 'aso_array', 'scalar_list']))
    if nest_kind == 'dict':
        schema['sub'] = {'type': 'dict', 'nested': sub_fields}
    elif nest_kind == 'list_dicts':
        schema['sub'] = {'type': 'list_dicts', 'nested': sub_fields}
    elif nest_kind == 'aso_array':
        schema['sub'] = {'type': 'aso_array', 'nested': sub_fields}
    elif nest_kind == 'scalar_list':
        schema['sub'] = {'type': 'list', 'nested': {'type': 'int'}}
    if 'sub' in schema and draw(st.booleans()):
        schema['sub']['optional'] = True

    any_val = st.one_of(
        st.none(),
        st.booleans(),
        st.integers(-100, 100),
        st.floats(allow_nan=True, allow_infinity=True),
        st.text(max_size=12),
        st.lists(st.integers(-10, 10), max_size=3),
        st.dictionaries(st.sampled_from(['x', 'y', 'extra']), st.one_of(st.integers(-20, 20), st.text(max_size=8), st.none()), max_size=3),
    )
    sub_dict_strat = st.dictionaries(
        st.sampled_from(['x', 'y', 'bad']),
        st.one_of(st.integers(-50, 50), st.floats(allow_nan=False), st.text(max_size=10), st.none()),
        max_size=3,
    )
    payload = draw(st.dictionaries(
        st.sampled_from(['a', 'b', 'c', 'sub', 'unknown']),
        st.one_of(
            any_val,
            sub_dict_strat,
            st.lists(sub_dict_strat, max_size=3),
            st.dictionaries(st.sampled_from(['k1', 'k2']), sub_dict_strat, max_size=2),
        ),
        max_size=5,
    ))
    return schema, payload


class TestClassAdaptorPropertyBased(unittest.TestCase):

    @settings(max_examples=150, deadline=None)
    @example(data=(
        {'c': {'type': 'str', 'nullable': True}, 'sub': {'type': 'aso_array', 'nested': {'x': {'type': 'str'}}}},
        {'c': None, 'sub': {'x': ''}},
    ))
    @given(data=_schema_and_payload_strategy())
    def test_fuzz_equivalence_with_raw_maat_on_dicts_and_objects(self, data):
        schema, payload = data
        cls = counter_dict_to_class(schema)
        ad = ClassAdaptor(cls)
        self.assertEqual(ad.counter_dict, schema)

        class ForeignObj:
            pass

        f_obj = ForeignObj()
        f_obj.__dict__ = dict(payload)

        try:
            raw_expected = validate(payload, schema)
        except (Invalid, TypeError) as exc:
            exc_tp = type(exc)
            with self.assertRaises(exc_tp) as ctx_dict:
                ad.validate(payload)
            self.assertEqual(str(ctx_dict.exception), str(exc))
            with self.assertRaises(exc_tp):
                ad.to_instance(payload)
            with self.assertRaises(exc_tp):
                ad.validate(f_obj)
            with self.assertRaises(exc_tp):
                ad.to_instance(f_obj)
        else:
            self.assertEqual(ad.validate(payload), raw_expected)
            self.assertEqual(ad.scale(payload), raw_expected)
            self.assertEqual(ad.validate(f_obj), raw_expected)

            inst = ad.to_instance(payload)
            self.assertIs(type(inst), cls)
            unwrapped = ad.to_dict(inst)
            self.assertEqual(unwrapped, raw_expected)

            inst_from_obj = ad.to_instance(f_obj)
            self.assertEqual(ad.to_dict(inst_from_obj), raw_expected)


if __name__ == '__main__':
    unittest.main()
