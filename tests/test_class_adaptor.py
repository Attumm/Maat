import os
import sys
import unittest
from datetime import datetime
from typing import Any, Dict, List, Optional, Union
from uuid import UUID

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../')))

from maat import ClassAdaptor, Invalid, compile_class, registered_transformation, types, validate
from maat.adaptors import ClassAdaptor as SubpkgClassAdaptor, compile_class as subpkg_compile_class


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
            types.pop('datetime', None)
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

        # 2. Dict[str, int] / Dict[int, Address] / Dict[int, Any] must raise TypeError (only dict / Dict / Dict[str, Any] / Dict[str, NestedClass] allowed)
        for bad_dict_tp in (Dict[str, int], Dict[int, Address], Dict[int, Any], Dict[str, Optional[Address]]):
            with self.subTest(bad_dict_tp=bad_dict_tp):
                with self.assertRaises(TypeError):
                    class BadDictModel:
                        d: bad_dict_tp

                    ClassAdaptor(BadDictModel)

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

        # 3. aso_array (Dict[str, NestedClass]) must reject nested classes with transforms (maat.scale calls validate on aso_array)
        registered_transformation['upper_city'] = lambda s: s.upper()
        try:
            class TransformedCity:
                city: str = {'transform': 'upper_city'}

            with self.assertRaises(TypeError):
                class BadAsoTransform:
                    by_code: Dict[str, TransformedCity]

                ClassAdaptor(BadAsoTransform)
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
        with self.assertRaises(TypeError):
            class BadUnion:
                x: Union[int, str]

            ClassAdaptor(BadUnion)

        with self.assertRaises(TypeError):
            class BadBool:
                flag: bool

            ClassAdaptor(BadBool)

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


if __name__ == '__main__':
    unittest.main()
