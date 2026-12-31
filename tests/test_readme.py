import base64
from contextlib import contextmanager
from datetime import datetime
import json
import os
import re
import sys
from typing import ClassVar, Dict, List, Optional
import unittest
from uuid import UUID

from Crypto.Cipher import AES

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../')))

import maat  # noqa: E402
from maat import (  # noqa: E402
    ClassAdapter,
    ClassAdaptor,
    Invalid,
    compile_class,
    protected,
    registered_transformation,
    scale,
    scale_class,
    to_dict,
    to_instance,
    types,
    validate,
    validate_class,
)

README_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), '../README.md'))


@contextmanager
def _isolated_maat_state():
    """Snapshot and restore global Maat registries and os.environ['secret'] in-place."""
    saved_types = dict(types)
    saved_transforms = dict(registered_transformation)
    had_secret = 'secret' in os.environ
    saved_secret = os.environ.get('secret')
    try:
        yield
    finally:
        types.clear()
        types.update(saved_types)
        registered_transformation.clear()
        registered_transformation.update(saved_transforms)
        if had_secret:
            os.environ['secret'] = saved_secret
        else:
            os.environ.pop('secret', None)


class TestReadmeExamples(unittest.TestCase):

    def setUp(self):
        self._saved_types = dict(types)
        self._saved_transforms = dict(registered_transformation)
        self._had_secret = 'secret' in os.environ
        self._saved_secret = os.environ.get('secret')

    def tearDown(self):
        types.clear()
        types.update(self._saved_types)
        registered_transformation.clear()
        registered_transformation.update(self._saved_transforms)
        if self._had_secret:
            os.environ['secret'] = self._saved_secret
        else:
            os.environ.pop('secret', None)

    def test_readme_python_blocks_execute_cleanly(self):
        """Parse every ```python fenced code block out of README.md and execute it end-to-end."""
        with open(README_PATH, 'r', encoding='utf-8') as fh:
            readme_content = fh.read()

        blocks = re.findall(r'```python\n(.*?)```', readme_content, flags=re.DOTALL)
        self.assertGreaterEqual(len(blocks), 13, 'Expected at least 13 runnable Python blocks in README.md')

        for idx, code in enumerate(blocks, start=1):
            if sys.version_info < (3, 9) and ('Annotated' in code or 'list[' in code):
                continue
            if sys.version_info < (3, 10) and 'slots=True' in code:
                continue
            with self.subTest(block_index=idx):
                with _isolated_maat_state():
                    ns = {'__name__': f'__readme_block_{idx}__'}
                    compiled = compile(code, f'<readme_block_{idx}>', 'exec')
                    exec(compiled, ns)

    def test_top_choose_your_style_examples_and_clickable_anchors(self):
        """Verify top-of-README dictionary vs plain-class parity, clickable GFM anchors, and zero '&'."""
        with open(README_PATH, 'r', encoding='utf-8') as fh:
            readme_content = fh.read()

        self.assertNotIn('&', readme_content, "README.md must consistently use 'and' instead of '&'")

        # Extract all Markdown headings Outside fenced code blocks and compute exact GitHub GFM anchor slugs
        stripped_fences = re.sub(r'```.*?```', '', readme_content, flags=re.DOTALL)
        headings = re.findall(r'^#{1,6}\s+(.+)$', stripped_fences, flags=re.MULTILINE)
        gfm_anchors = set()
        for heading in headings:
            cleaned = re.sub(r'[^\w\s-]', '', heading).strip().lower()
            gfm_anchors.add('#' + re.sub(r'\s', '-', cleaned))

        internal_links = re.findall(r'\[[^\]]+\]\((#[^)]+)\)', stripped_fences)
        self.assertGreaterEqual(len(internal_links), 4, 'Expected clickable style-chooser anchor links at top of README')
        for anchor in internal_links:
            self.assertIn(anchor, gfm_anchors, f'Broken internal README anchor link: {anchor}')

        # Verify exact equivalence of the two top-of-README Address styles (including field(default_factory=dict))
        from dataclasses import field

        address_schema = {
            'number': {'type': 'int', 'min_amount': 1},
            'street': {'type': 'str', 'min_length': 5, 'max_length': 99},
            'meta': {'type': 'dict', 'default': {}},
        }

        class Address:
            number: int = {'min_amount': 1}
            street: str = {'min_length': 5, 'max_length': 99}
            meta: dict = field(default_factory=dict)

        self.assertEqual(compile_class(Address), address_schema)

        raw = {'number': 123, 'street': 'John Doe Street'}
        dict_out = validate(raw, address_schema)
        class_dict_out = validate_class(raw, Address)
        self.assertEqual(class_dict_out, dict_out)
        self.assertEqual(class_dict_out, {'number': 123, 'street': 'John Doe Street', 'meta': {}})

        address = to_instance(raw, Address)
        self.assertIs(type(address), Address)
        self.assertEqual(address.number, 123)
        self.assertEqual(address.street, 'John Doe Street')
        self.assertEqual(address.meta, {})
        self.assertEqual(to_dict(address), dict_out)
        self.assertIs(ClassAdapter(Address), ClassAdaptor(Address))

        for bad_raw in ({'number': 0, 'street': 'John Doe Street'}, {'number': 1, 'street': 'Shrt'}):
            with self.assertRaises(Invalid):
                validate(bad_raw, address_schema)
            with self.assertRaises(Invalid):
                validate_class(bad_raw, Address)
            with self.assertRaises(Invalid):
                to_instance(bad_raw, Address)

    def test_section_1_quickstart_validate_and_fail_fast_errors(self):
        user_schema = {
            'name': {'type': 'str', 'choices': ['John Doe', 'Jane Doe']},
            'street': {'type': 'str', 'min_length': 5, 'max_length': 99},
            'number': {'type': 'int', 'min_amount': 1},
        }

        payload = {'name': 'John Doe', 'street': 'John Doe Street', 'number': 123}
        validated = validate(payload, user_schema)
        self.assertEqual(validated, payload)
        self.assertIsNot(validated, payload)

        with self.assertRaisesRegex(
            Invalid,
            r'key: "name" contains invalid item "Peter Pan": not in valid choices',
        ):
            validate({'name': 'Peter Pan', 'street': 'Main Street', 'number': 1}, user_schema)

        with self.assertRaisesRegex(
            Invalid,
            r'key: "name" contains invalid item "42" with type "int": not of type string',
        ):
            validate({'name': 42, 'street': 'Main Street', 'number': 1}, user_schema)

        with self.assertRaisesRegex(
            Invalid,
            r'invalid keys: user :expected keys: name, street, number',
        ):
            validate({'user': 'John Doe'}, user_schema)

        with self.assertRaisesRegex(Invalid, r'key:"number" is not set'):
            validate({'name': 'Jane Doe', 'street': 'Main Street'}, user_schema)

        with self.assertRaisesRegex(Invalid, r'42 not a dictionary but is of type int'):
            validate(42, user_schema)

    def test_section_2_builtin_types_and_constraints_reference(self):
        starting_schema = {
            'name': {
                'type': 'str',
                'cast': True,
                'min_length': 1,
                'max_length': 12,
                'regex': r'(\w+ )(\w+)',
                'choices': ['John Doe', 'Jane Doe'],
            },
            'age': {'type': 'int', 'cast': True, 'min_amount': 1, 'max_amount': 150},
            'score': {'type': 'float', 'cast': True, 'min_amount': 1, 'max_amount': 150},
            'request_id': {'type': 'uuid'},
            'items': {'type': 'list', 'min_amount': 1, 'max_amount': 5},
            'metadata': {'type': 'dict', 'min_amount': 1, 'max_amount': 2, 'key_regex': r'^[a-z_]+$'},
            'members': {
                'type': 'list_dicts',
                'min_amount': 1,
                'nested': {
                    'handle': {'type': 'str', 'min_length': 2},
                    'points': {'type': 'int', 'min_amount': 0},
                },
            },
            'regions': {
                'type': 'aso_array',
                'key_regex': r'^[a-z]{2}$',
                'nested': {
                    'city': {'type': 'str', 'min_length': 2},
                },
            },
        }

        valid_uid = 'c9bf9e57-1685-4c89-bafb-ff5af830be8a'
        payload = {
            'name': 'John Doe',
            'age': '33',
            'score': '98.5',
            'request_id': valid_uid,
            'items': ['alpha', 'beta'],
            'metadata': {'env': 'prod', 'tier': 'core'},
            'members': [{'handle': 'jdoe', 'points': 42}],
            'regions': {'nl': {'city': 'Amsterdam'}},
        }

        result = validate(payload, starting_schema)
        self.assertEqual(result['age'], 33)
        self.assertEqual(result['score'], 98.5)
        self.assertEqual(result['request_id'], valid_uid)
        self.assertEqual(result['regions']['nl']['city'], 'Amsterdam')

        # Error contracts across built-in constraints
        with self.assertRaises(Invalid):
            validate({**payload, 'score': float('nan')}, starting_schema)
        with self.assertRaises(Invalid):
            validate({**payload, 'request_id': 'not-a-uuid'}, starting_schema)
        with self.assertRaises(Invalid):
            validate({**payload, 'metadata': {'BAD-KEY': 'x'}}, starting_schema)
        with self.assertRaises(Invalid):
            validate({**payload, 'items': []}, starting_schema)
        with self.assertRaises(Invalid):
            validate({**payload, 'regions': {'NLD': {'city': 'Amsterdam'}}}, starting_schema)

    def test_section_3_field_control_default_optional_nullable_skip_failed_empty_list(self):
        schema = {
            'retries': {'type': 'int', 'min_amount': 1, 'default': 3},
            'timeout': {'type': 'float', 'optional': True},
            'nickname': {'type': 'str', 'nullable': True},
            'note': {'type': 'str', 'optional': True, 'nullable': True},
            'valid_ports': {
                'type': 'list',
                'skip_failed': True,
                'nested': {'type': 'int', 'min_amount': 1, 'max_amount': 65535},
            },
            'tags': {
                'type': 'list',
                'empty_list': ['untagged'],
                'nested': {'type': 'str', 'min_length': 1},
            },
        }

        validated = validate(
            {
                'nickname': None,
                'valid_ports': [80, -5, 'bad', 443, 99999],
                'tags': [],
            },
            schema,
        )
        self.assertEqual(
            validated,
            {
                'retries': 3,
                'nickname': None,
                'valid_ports': [80, 443],
                'tags': ['untagged'],
            },
        )

        # Optional + nullable accepts explicit None as well as omission
        with_note = validate(
            {'nickname': 'JD', 'note': None, 'valid_ports': [22], 'tags': ['core']},
            schema,
        )
        self.assertIsNone(with_note['note'])
        self.assertEqual(with_note['tags'], ['core'])

        # Non-nullable field rejects explicit None even if optional/default is present
        with self.assertRaises(Invalid):
            validate(
                {'retries': None, 'nickname': None, 'valid_ports': [], 'tags': []},
                schema,
            )

        # Without skip_failed=True, bad list item raises Invalid
        strict_ports_schema = {
            'ports': {'type': 'list', 'nested': {'type': 'int', 'min_amount': 1}},
        }
        with self.assertRaises(Invalid):
            validate({'ports': [80, -1]}, strict_ports_schema)

    def test_section_4_nesting_and_collection_shapes(self):
        order_schema = {
            'shipping': {
                'type': 'dict',
                'key_regex': r'^\w+$',
                'nested': {
                    'street': {'type': 'str', 'min_length': 5, 'max_length': 99},
                    'number': {'type': 'int', 'min_amount': 1},
                },
            },
            'coupons': {
                'type': 'list',
                'nested': {'type': 'str', 'min_length': 3, 'max_length': 16},
            },
            'line_items': {
                'type': 'list_dicts',
                'min_amount': 1,
                'nested': {
                    'sku': {'type': 'str', 'min_length': 2},
                    'qty': {'type': 'int', 'min_amount': 1},
                },
            },
            'warehouses': {
                'type': 'aso_array',
                'key_regex': r'^[A-Z]{2}$',
                'nested': {
                    'city': {'type': 'str', 'min_length': 2},
                    'stock': {'type': 'int', 'min_amount': 0},
                },
            },
        }

        order_input = {
            'shipping': {'street': 'John Doe Street', 'number': 123},
            'coupons': ['WELCOME10', 'VIP2026'],
            'line_items': [
                {'sku': 'KB-01', 'qty': 2},
                {'sku': 'MS-09', 'qty': 1},
            ],
            'warehouses': {
                'NL': {'city': 'Amsterdam', 'stock': 50},
                'DE': {'city': 'Berlin', 'stock': 25},
            },
        }

        self.assertEqual(validate(order_input, order_schema), order_input)

        # Nested validation errors propagate cleanly from each container shape
        with self.assertRaises(Invalid):
            validate({**order_input, 'shipping': {'street': 'Shrt', 'number': 1}}, order_schema)
        with self.assertRaises(Invalid):
            validate({**order_input, 'coupons': ['OK1', 'X']}, order_schema)
        with self.assertRaises(Invalid):
            validate({**order_input, 'line_items': [{'sku': 'KB-01', 'qty': 0}]}, order_schema)
        with self.assertRaises(Invalid):
            validate({**order_input, 'warehouses': {'NL': {'city': 'Amsterdam', 'stock': -1}}}, order_schema)

    def test_section_5_transformations_and_serialization_scale_vs_validate(self):
        registered_transformation['normalize_email'] = lambda s: s.strip().lower()

        payload_schema = {
            'email': {
                'type': 'str',
                'pre_transform': 'normalize_email',
                'regex': r'^[^@\s]+@[^@\s]+\.[^@\s]+$',
            },
            'count': {
                'type': 'int',
                'pre_transform': 'int',
                'min_amount': 1,
                'transform': 'str',
            },
            'ratios': {
                'type': 'list',
                'pre_transform': 'float',
                'nested': {'type': 'float', 'min_amount': 0.0},
            },
            'letters': {
                'type': 'list',
                'pre_transform': 'list',
                'min_amount': 1,
            },
            'raw_payload': {
                'type': 'dict',
                'pre_transform': 'json_dict',
                'key_regex': r'^[a-z_]+$',
            },
            'config': {
                'type': 'dict',
                'transform': 'json',
                'nested': {
                    'mode': {'type': 'str', 'choices': ['fast', 'strict']},
                    'workers': {'type': 'int', 'min_amount': 1},
                },
            },
        }

        raw_input = {
            'email': '  Alice@Example.COM  ',
            'count': '7',
            'ratios': ['0.5', '1.25'],
            'letters': 'abc',
            'raw_payload': '{"source": "api"}',
            'config': {'mode': 'fast', 'workers': 4},
        }

        scaled = scale(raw_input, payload_schema)
        self.assertEqual(
            scaled,
            {
                'email': 'alice@example.com',
                'count': '7',
                'ratios': [0.5, 1.25],
                'letters': ['a', 'b', 'c'],
                'raw_payload': {'source': 'api'},
                'config': json.dumps({'mode': 'fast', 'workers': 4}),
            },
        )

        # Pure validate() skips transforms completely
        with self.assertRaises(Invalid):
            validate(raw_input, payload_schema)

        already_typed = {
            'email': 'alice@example.com',
            'count': 7,
            'ratios': [0.5, 1.25],
            'letters': ['a', 'b', 'c'],
            'raw_payload': {'source': 'api'},
            'config': {'mode': 'fast', 'workers': 4},
        }
        self.assertEqual(validate(already_typed, payload_schema), already_typed)

        # Unknown transformation name raises Invalid in scale()
        bad_transform_schema = {'x': {'type': 'int', 'transform': 'does_not_exist'}}
        with self.assertRaisesRegex(Invalid, 'does_not_exist is not registered as transformation'):
            scale({'x': 1}, bad_transform_schema)

    def test_section_6_protected_decorator_modes(self):
        create_user_schema = {
            'name': {'type': 'str', 'choices': ['John Doe', 'Jane Doe']},
            'age': {'type': 'int', 'pre_transform': 'int', 'min_amount': 18},
            'role': {'type': 'str', 'default': 'member'},
        }

        @protected(create_user_schema)
        def create_user(name, age, role='member'):
            return f'{name} ({age}) [{role}]'

        self.assertEqual(create_user('John Doe', '29'), 'John Doe (29) [member]')
        self.assertEqual(create_user(name='Jane Doe', age=34, role='admin'), 'Jane Doe (34) [admin]')

        with self.assertRaisesRegex(Invalid, 'not in valid choices'):
            create_user('Peter Pan', 25)

        @protected(create_user_schema, fail_is_none=True)
        def try_create_user(name, age, role='member'):
            return f'{name} ({age}) [{role}]'

        self.assertIsNone(try_create_user('Peter Pan', 25))
        self.assertEqual(try_create_user('John Doe', 21), 'John Doe (21) [member]')

        @protected(create_user_schema, custom_exception=ValueError('invalid user arguments'))
        def strict_create_user(name, age, role='member'):
            return f'{name} ({age}) [{role}]'

        with self.assertRaisesRegex(ValueError, 'invalid user arguments'):
            strict_create_user('John Doe', 12)

    def test_section_7_1_plain_classes_with_validate_class_to_instance_and_to_dict(self):
        from dataclasses import field

        class Address:
            city: str = {'min_length': 1, 'max_length': 64}
            house_number: int = {'min_amount': 1}

        class User:
            SCHEMA_VERSION: ClassVar[int] = 1

            id: int = {'min_amount': 1}
            uid: UUID
            name: str = {'min_length': 1, 'max_length': 35}
            role: str = 'member'
            nickname: Optional[str] = None
            tags: List[str] = ['user']
            labels: List[str] = {'optional': True, 'min_amount': 1, 'nested': {'min_length': 2}}
            notes: str = {'optional': True}
            meta: dict = field(default_factory=dict)
            address: Address
            offices: Dict[str, Address] = {'optional': True}

            @property
            def summary(self) -> str:
                return f'{self.name} @ {self.address.city}'

        raw = {
            'id': 23,
            'uid': 'c9bf9e57-1685-4c89-bafb-ff5af830be8a',
            'name': 'John Doe',
            'address': {'city': 'Amsterdam', 'house_number': 42},
            'offices': {'hq': {'city': 'Utrecht', 'house_number': 7}},
        }

        validated_dict = validate_class(raw, User)
        self.assertIs(type(validated_dict), dict)
        self.assertEqual(validated_dict['role'], 'member')
        self.assertEqual(validated_dict['meta'], {})
        self.assertNotIn('notes', validated_dict)

        user = to_instance(raw, User)
        user.tags.append('mutated')
        fresh_user = to_instance(raw, User)
        self.assertEqual(fresh_user.tags, ['user'])
        self.assertEqual(fresh_user.summary, 'John Doe @ Amsterdam')
        self.assertEqual(fresh_user.offices['hq'].city, 'Utrecht')
        self.assertEqual(to_dict(fresh_user), validated_dict)

        with self.assertRaises(AttributeError):
            _ = fresh_user.notes

        class ExternalUserDTO:
            def __init__(self, payload):
                self.__dict__ = dict(payload)

        dto = ExternalUserDTO(raw)
        self.assertEqual(validate_class(dto, User), validated_dict)
        self.assertEqual(to_instance(dto, User).address.city, 'Amsterdam')
        self.assertEqual(ClassAdapter(User).validate(raw), validated_dict)
        self.assertNotIn('SCHEMA_VERSION', compile_class(User))
        with self.assertRaises(Invalid):
            validate_class({**raw, 'labels': ['x']}, User)

    def test_section_7_2_any_dataclass_frozen_slots_with_annotated(self):
        if sys.version_info < (3, 10):
            self.skipTest('@dataclass(slots=True) with Annotated requires Python 3.10+')

        ns = {}
        exec(
            "from dataclasses import dataclass, field\n"
            "from typing import Annotated, List, Optional\n"
            "from maat import to_dict, to_instance, validate_class\n"
            "\n"
            "@dataclass(frozen=True)\n"
            "class GeoPoint:\n"
            "    lat: Annotated[float, {'min_amount': -90.0, 'max_amount': 90.0}]\n"
            "    lng: Annotated[float, {'min_amount': -180.0, 'max_amount': 180.0}]\n"
            "\n"
            "@dataclass(slots=True)\n"
            "class StoreLocation:\n"
            "    id: Annotated[int, {'min_amount': 1}]\n"
            "    name: Annotated[str, {'min_length': 2, 'max_length': 64}]\n"
            "    coords: GeoPoint\n"
            "    tags: Annotated[List[Annotated[str, {'min_length': 2}]], {'min_amount': 1}] = field(\n"
            "        default_factory=lambda: ['retail']\n"
            "    )\n"
            "    meta: dict = field(default_factory=dict)\n"
            "    notes: Annotated[Optional[str], {'max_length': 120}] = None\n",
            ns,
        )
        GeoPoint = ns['GeoPoint']
        StoreLocation = ns['StoreLocation']

        raw_store = {
            'id': 10,
            'name': 'Amsterdam Flagship',
            'coords': {'lat': 52.3676, 'lng': 4.9041},
        }
        store = to_instance(raw_store, StoreLocation)
        self.assertEqual(
            store,
            StoreLocation(
                id=10,
                name='Amsterdam Flagship',
                coords=GeoPoint(lat=52.3676, lng=4.9041),
                tags=['retail'],
                meta={},
                notes=None,
            ),
        )
        self.assertEqual(to_dict(store), validate_class(raw_store, StoreLocation))

    def test_section_7_3_mixing_styles_annotated_field_metadata_and_dict_constraints(self):
        if sys.version_info < (3, 9):
            self.skipTest('Annotated and list[T] require Python 3.9+')

        ns = {}
        exec(
            "from dataclasses import dataclass, field\n"
            "from typing import Annotated\n"
            "\n"
            "@dataclass\n"
            "class OrderItem:\n"
            "    sku: Annotated[str, {'min_length': 2}]\n"
            "    qty: int = field(default=1, metadata={'min_amount': 1})\n"
            "\n"
            "class Order:\n"
            "    order_id: Annotated[int, {'min_amount': 1}]\n"
            "    priority: int = {'min_amount': 1, 'max_amount': 5}\n"
            "    items: list[OrderItem]\n"
            "    context: dict = field(default_factory=dict)\n",
            ns,
        )
        OrderItem = ns['OrderItem']
        Order = ns['Order']

        order = to_instance(
            {'order_id': 42, 'priority': 2, 'items': [{'sku': 'KB-01'}]},
            Order,
        )
        self.assertEqual(order.items[0], OrderItem(sku='KB-01', qty=1))
        self.assertEqual(order.context, {})
        with self.assertRaises(Invalid):
            validate_class({'order_id': 42, 'priority': 9, 'items': [{'sku': 'KB-01'}]}, Order)

    def test_section_7_4_inheritance_transforms_and_protected_on_classes_and_functions(self):
        registered_transformation['strip_title'] = lambda s: s.strip()

        class BaseAccount:
            id: int = {'min_amount': 1}
            role: str = 'member'
            tier: str = 'free'

        class AdminAccount(BaseAccount):
            role: str = {'choices': ['admin', 'superadmin']}
            tier = 'enterprise'
            department: str = {'pre_transform': 'strip_title', 'min_length': 2}

        admin = to_instance(
            {'id': 1, 'role': 'superadmin', 'department': '  Security  '},
            AdminAccount,
        )
        self.assertIs(type(admin), AdminAccount)
        self.assertEqual(admin.tier, 'enterprise')
        self.assertEqual(admin.department, 'Security')
        self.assertEqual(
            scale_class({'id': 2, 'role': 'admin', 'department': '  Infra  '}, AdminAccount),
            {'id': 2, 'role': 'admin', 'tier': 'enterprise', 'department': 'Infra'},
        )

        # Option B: @protected(CreateAccountArgs) directly on a class
        class CreateAccountArgs:
            username: str = {'min_length': 3}
            age: int = {'cast': True, 'min_amount': 18}
            role: str = 'member'

        @protected(CreateAccountArgs)
        def create_account(username, age, role='member'):
            return {'username': username, 'age': age, 'role': role}

        self.assertEqual(
            create_account('alice', '24'),
            {'username': 'alice', 'age': 24, 'role': 'member'},
        )
        with self.assertRaisesRegex(Invalid, 'integer is less then 18'):
            create_account('alice', '15')

        # Option A: Bare @protected directly on a type-annotated function
        if sys.version_info >= (3, 9):
            from typing import Annotated

            @protected
            def open_store(
                name: Annotated[str, {'min_length': 2}],
                capacity: Annotated[int, {'cast': True, 'min_amount': 1}],
                country: str = 'NL',
            ):
                return {'name': name, 'capacity': capacity, 'country': country}

            self.assertEqual(
                open_store('Delft Hub', '150'),
                {'name': 'Delft Hub', 'capacity': 150, 'country': 'NL'},
            )
            with self.assertRaises(Invalid):
                open_store('X', '0')

    def test_section_8_extending_maat_custom_types_in_dict_and_class_adaptor(self):
        def datetime_parse(val, key=None, formats='%Y-%m-%dT%H:%M:%S.%f', *args, **kwargs):
            try:
                return datetime.strptime(val, formats)
            except Exception:
                raise Invalid(
                    f'key: "{key}" contains invalid item "{type(val).__name__}": unable to convert from type'
                )

        def strict_bool(val, key=None, *args, **kwargs):
            if not isinstance(val, bool):
                raise Invalid(f'key: "{key}" contains invalid item "{val}": not a bool')
            return val

        orig_dt = types['datetime']
        orig_bool = types['bool']
        types['custom_datetime'] = datetime_parse
        types['datetime'] = datetime_parse
        types['bool'] = strict_bool
        try:
            dict_schema = {
                'created': {'type': 'custom_datetime'},
                'release_date': {'type': 'custom_datetime', 'formats': '%Y-%m-%d'},
                'published': {'type': 'bool'},
            }

            validated = validate(
                {
                    'created': '2022-01-28T15:01:46.0000',
                    'release_date': '2026-12-25',
                    'published': True,
                },
                dict_schema,
            )
            self.assertEqual(
                validated,
                {
                    'created': datetime(2022, 1, 28, 15, 1, 46),
                    'release_date': datetime(2026, 12, 25, 0, 0),
                    'published': True,
                },
            )

            with self.assertRaisesRegex(Invalid, 'unable to convert from type'):
                validate(
                    {'created': 'not-a-date', 'release_date': '2026-12-25', 'published': True},
                    dict_schema,
                )

            with self.assertRaisesRegex(Invalid, 'not a bool'):
                validate(
                    {'created': '2022-01-28T15:01:46.0000', 'release_date': '2026-12-25', 'published': 1},
                    dict_schema,
                )

            class ReleaseEvent:
                title: str = {'min_length': 1}
                published: bool = True
                created: datetime
                release_date: 'custom_datetime' = {'formats': '%Y-%m-%d'}  # noqa: E0602,F821

            event_adaptor = ClassAdaptor(ReleaseEvent)
            event = event_adaptor.to_instance({
                'title': 'Maat 3',
                'created': '2022-01-28T15:01:46.0000',
                'release_date': '2026-12-25',
            })
            self.assertIs(event.published, True)
            self.assertEqual(event.created, datetime(2022, 1, 28, 15, 1, 46))
            self.assertEqual(event.release_date, datetime(2026, 12, 25, 0, 0))

            with self.assertRaisesRegex(Invalid, 'not a bool'):
                event_adaptor.validate({
                    'title': 'Maat 3',
                    'published': 1,
                    'created': '2022-01-28T15:01:46.0000',
                    'release_date': '2026-12-25',
                })
        finally:
            types['datetime'] = orig_dt
            types['bool'] = orig_bool
            types.pop('custom_datetime', None)

    def test_section_9_secure_validation_on_encrypted_data(self):
        with open(README_PATH, 'r', encoding='utf-8') as fh:
            readme_content = fh.read()
        self.assertNotIn('MODE_ECB', readme_content)
        self.assertNotIn('Security Note:', readme_content)

        def encode(msg_text):
            secret_key = base64.b64decode(os.environ['secret'])
            cipher = AES.new(secret_key, AES.MODE_GCM, nonce=os.urandom(12))
            ciphertext, tag = cipher.encrypt_and_digest(msg_text.encode('utf-8'))
            return base64.b64encode(cipher.nonce + tag + ciphertext).decode('utf-8')

        def decode(encoded):
            secret_key = base64.b64decode(os.environ['secret'])
            raw = base64.b64decode(encoded)
            cipher = AES.new(secret_key, AES.MODE_GCM, nonce=raw[:12])
            return cipher.decrypt_and_verify(raw[28:], raw[12:28]).decode('utf-8')

        os.environ['secret'] = base64.b64encode(os.urandom(32)).decode('utf-8')
        maat.registered_transformation['encode'] = encode
        maat.registered_transformation['decode'] = decode

        plaintext_record = {'name': 'John Doe', 'address': 'John Doe Street'}

        ingest_schema = {
            'name': {'type': 'str', 'regex': 'John Doe', 'transform': 'encode'},
            'address': {'type': 'str', 'regex': 'John Doe Street', 'transform': 'encode'},
        }
        encrypted_record = maat.scale(plaintext_record, ingest_schema)
        self.assertNotEqual(encrypted_record['name'], 'John Doe')
        self.assertNotEqual(encrypted_record['address'], 'John Doe Street')
        self.assertNotEqual(encrypted_record['name'][:20], encrypted_record['address'][:20])
        self.assertEqual({k: decode(v) for k, v in encrypted_record.items()}, plaintext_record)

        encrypted_validation_schema = {
            'name': {
                'type': 'str',
                'regex': 'John Doe',
                'pre_transform': 'decode',
                'transform': 'encode',
            },
            'address': {
                'type': 'str',
                'regex': 'John Doe Street',
                'pre_transform': 'decode',
                'transform': 'encode',
            },
        }
        revalidated_record = maat.scale(encrypted_record, encrypted_validation_schema)
        self.assertNotEqual(revalidated_record, encrypted_record)
        self.assertEqual({k: decode(v) for k, v in revalidated_record.items()}, plaintext_record)

        class EncryptedCustomer:
            name: str = {'regex': 'John Doe', 'pre_transform': 'decode', 'transform': 'encode'}
            address: str = {'regex': 'John Doe Street', 'pre_transform': 'decode', 'transform': 'encode'}

        customer_adaptor = ClassAdaptor(EncryptedCustomer)
        customer = customer_adaptor.to_instance(encrypted_record)
        self.assertNotEqual(customer.name, encrypted_record['name'])
        self.assertNotEqual(customer.address, encrypted_record['address'])
        self.assertEqual(decode(customer.name), 'John Doe')
        self.assertEqual(decode(customer.address), 'John Doe Street')
        self.assertEqual(
            {k: decode(v) for k, v in customer_adaptor.to_dict(customer).items()},
            plaintext_record,
        )

        strict_jane_schema = {
            **encrypted_validation_schema,
            'name': {
                'type': 'str',
                'regex': 'Jane',
                'pre_transform': 'decode',
                'transform': 'encode',
            },
        }
        with self.assertRaisesRegex(
            Invalid,
            'key: "name" contains invalid item "John Doe": does not adhere to regex rules Jane',
        ):
            maat.scale(encrypted_record, strict_jane_schema)

    def test_startup_cost_benchmark_tables_in_readme(self):
        with open(README_PATH, 'r', encoding='utf-8') as fh:
            readme_content = fh.read()
        self.assertIn('### Startup Cost and One-Shot Process Benchmark', readme_content)
        self.assertIn('benchmarks/startup_cost.py', readme_content)
        self.assertIn('Python 3.12', readme_content)
        self.assertIn('PyPy 3.11', readme_content)
        self.assertIn('maat_dict', readme_content)
        self.assertIn('maat_class', readme_content)
        self.assertIn('maat_pydantic', readme_content)
        self.assertIn('pydantic_v2', readme_content)


if __name__ == '__main__':
    unittest.main()
