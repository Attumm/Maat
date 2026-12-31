import dataclasses
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
import enum
from ipaddress import IPv4Address, IPv6Address
from pathlib import Path, PurePosixPath
import sys
import typing
from typing import FrozenSet, Literal, Optional, Set, Tuple
import unittest
import uuid

from maat import (
    AnyUrl,
    BaseModel,
    ConfigDict,
    Email,
    EmailStr,
    Field,
    HttpUrl,
    Invalid,
    TypeAdapter,
    Url,
    ValidationError,
    bool_validation,
    bytes_validation,
    date_validation,
    datetime_validation,
    decimal_validation,
    email_validation,
    enum_validation,
    frozenset_validation,
    ip_validation,
    ipv4_validation,
    ipv6_validation,
    path_validation,
    scale,
    scale_class,
    set_validation,
    time_validation,
    timedelta_validation,
    to_dict,
    to_instance,
    tuple_validation,
    url_validation,
    uuid_validation,
    validate,
    validate_class,
)


class Tier(enum.Enum):
    FREE = 'free'
    PRO = 'pro'


class Priority(enum.IntEnum):
    LOW = 1
    HIGH = 2


class TestTier1DefaultTypes(unittest.TestCase):

    def test_bool_validation(self):
        self.assertIs(bool_validation(True), True)
        self.assertIs(bool_validation(False), False)
        self.assertEqual(validate({'ok': True}, {'ok': {'type': 'bool'}}), {'ok': True})
        self.assertEqual(
            validate({'ok': True}, {'ok': {'type': 'bool', 'choices': [True]}}),
            {'ok': True},
        )
        for bad in (1, 0, 'true', None, []):
            with self.assertRaises(Invalid):
                validate({'ok': bad}, {'ok': {'type': 'bool'}})
        with self.assertRaises(Invalid):
            validate({'ok': False}, {'ok': {'type': 'bool', 'choices': [True]}})

        # cast=True coercion
        for raw, exp in (('true', True), ('YES', True), ('1', True), (1, True), ('false', False), ('No', False), ('0', False), (0, False)):
            self.assertIs(
                validate({'ok': raw}, {'ok': {'type': 'bool', 'cast': True}})['ok'],
                exp,
            )
        for bad_cast in ('maybe', 2, -1, 1.5, []):
            with self.assertRaises(Invalid):
                validate({'ok': bad_cast}, {'ok': {'type': 'bool', 'cast': True}})

    def test_bytes_validation(self):
        self.assertEqual(bytes_validation(b'abc'), b'abc')
        self.assertEqual(
            validate({'raw': b'hello'}, {'raw': {'type': 'bytes', 'min_length': 2, 'max_length': 8, 'choices': [b'hello']}}),
            {'raw': b'hello'},
        )
        for bad in ('hello', bytearray(b'hello'), 123):
            with self.assertRaises(Invalid):
                validate({'raw': bad}, {'raw': {'type': 'bytes'}})
        with self.assertRaises(Invalid):
            validate({'raw': b'a'}, {'raw': {'type': 'bytes', 'min_length': 2}})
        with self.assertRaises(Invalid):
            validate({'raw': b'abcdef'}, {'raw': {'type': 'bytes', 'max_length': 3}})
        with self.assertRaises(Invalid):
            validate({'raw': b'other'}, {'raw': {'type': 'bytes', 'choices': [b'hello']}})

        # cast=True
        self.assertEqual(
            validate({'raw': 'hello'}, {'raw': {'type': 'bytes', 'cast': True}}),
            {'raw': b'hello'},
        )
        self.assertEqual(
            validate({'raw': bytearray(b'xy')}, {'raw': {'type': 'bytes', 'cast': True}}),
            {'raw': b'xy'},
        )
        with self.assertRaises(Invalid):
            validate({'raw': 123}, {'raw': {'type': 'bytes', 'cast': True}})
        with self.assertRaises(Invalid):
            validate({'raw': '\ud800'}, {'raw': {'type': 'bytes', 'cast': True}})

    def test_decimal_validation(self):
        self.assertEqual(decimal_validation(Decimal('12.34')), Decimal('12.34'))
        schema = {
            'price': {
                'type': 'decimal',
                'min_amount': Decimal('0.01'),
                'max_amount': Decimal('999.99'),
                'gt': Decimal('0'),
                'lt': Decimal('1000'),
                'max_digits': 5,
                'decimal_places': 2,
                'choices': [Decimal('19.99'), Decimal('29.99')],
            }
        }
        self.assertEqual(validate({'price': Decimal('19.99')}, schema), {'price': Decimal('19.99')})

        for bad in ('19.99', 19, 19.99, True, Decimal('NaN'), Decimal('Infinity'), Decimal('-Infinity')):
            with self.assertRaises(Invalid):
                validate({'price': bad}, {'price': {'type': 'decimal'}})

        with self.assertRaises(Invalid):
            validate({'price': Decimal('0')}, {'price': {'type': 'decimal', 'min_amount': Decimal('1')}})
        with self.assertRaises(Invalid):
            validate({'price': Decimal('10')}, {'price': {'type': 'decimal', 'max_amount': Decimal('5')}})
        with self.assertRaises(Invalid):
            validate({'price': Decimal('1')}, {'price': {'type': 'decimal', 'gt': Decimal('1')}})
        with self.assertRaises(Invalid):
            validate({'price': Decimal('5')}, {'price': {'type': 'decimal', 'lt': Decimal('5')}})
        with self.assertRaises(Invalid):
            validate({'price': Decimal('1234.56')}, {'price': {'type': 'decimal', 'max_digits': 5}})
        with self.assertRaises(Invalid):
            validate({'price': Decimal('1.234')}, {'price': {'type': 'decimal', 'decimal_places': 2}})
        with self.assertRaises(Invalid):
            validate({'price': Decimal('1E+2')}, {'price': {'type': 'decimal', 'max_digits': 2}})
        with self.assertRaises(Invalid):
            validate({'price': Decimal('9.99')}, {'price': {'type': 'decimal', 'choices': [Decimal('19.99')]}})

        # cast=True
        cast_schema = {'price': {'type': 'decimal', 'cast': True}}
        self.assertEqual(validate({'price': '42.50'}, cast_schema), {'price': Decimal('42.50')})
        self.assertEqual(validate({'price': 42}, cast_schema), {'price': Decimal(42)})
        self.assertEqual(validate({'price': 12.5}, cast_schema), {'price': Decimal('12.5')})
        for bad_cast in (True, 'not-a-decimal', 'NaN', 'Infinity', float('nan'), float('inf'), []):
            with self.assertRaises(Invalid):
                validate({'price': bad_cast}, cast_schema)

    def test_datetime_date_time_timedelta_validation(self):
        dt = datetime(2026, 12, 29, 10, 30, 0, tzinfo=timezone.utc)
        naive_dt = datetime(2026, 12, 29, 10, 30, 0)
        self.assertEqual(datetime_validation(dt), dt)
        self.assertEqual(
            validate(
                {'ts': dt},
                {
                    'ts': {
                        'type': 'datetime',
                        'tz': 'aware',
                        'min_amount': datetime(2026, 1, 1, tzinfo=timezone.utc),
                        'max_amount': datetime(2027, 1, 1, tzinfo=timezone.utc),
                        'gt': datetime(2026, 1, 1, tzinfo=timezone.utc),
                        'lt': datetime(2027, 1, 1, tzinfo=timezone.utc),
                    }
                },
            ),
            {'ts': dt},
        )
        self.assertEqual(
            validate({'ts': naive_dt}, {'ts': {'type': 'datetime', 'tz': 'naive'}}),
            {'ts': naive_dt},
        )
        # date is NOT accepted as datetime; aware/naive mismatch rejected
        for bad_dt in (date(2026, 12, 29), '2026-12-29T10:30:00Z', 12345):
            with self.assertRaises(Invalid):
                validate({'ts': bad_dt}, {'ts': {'type': 'datetime'}})
        with self.assertRaises(Invalid):
            validate({'ts': naive_dt}, {'ts': {'type': 'datetime', 'tz': 'aware'}})
        with self.assertRaises(Invalid):
            validate({'ts': dt}, {'ts': {'type': 'datetime', 'tz': 'naive'}})
        with self.assertRaises(Invalid):
            validate({'ts': naive_dt}, {'ts': {'type': 'datetime', 'min_amount': datetime(2027, 1, 1)}})
        with self.assertRaises(Invalid):
            validate({'ts': naive_dt}, {'ts': {'type': 'datetime', 'max_amount': datetime(2026, 1, 1)}})
        with self.assertRaises(Invalid):
            validate({'ts': naive_dt}, {'ts': {'type': 'datetime', 'tz': 'invalid_mode'}})

        # datetime cast=True (ISO-8601 + Z + offset + custom formats)
        self.assertEqual(
            validate({'ts': '2026-12-29T10:30:00Z'}, {'ts': {'type': 'datetime', 'cast': True}}),
            {'ts': dt},
        )
        self.assertEqual(
            validate({'ts': '2026-12-29T11:30:00+01:00'}, {'ts': {'type': 'datetime', 'cast': True}})['ts'],
            dt,
        )
        self.assertEqual(
            validate({'ts': '29/12/2026'}, {'ts': {'type': 'datetime', 'cast': True, 'formats': ['%Y/%m/%d', '%d/%m/%Y']}}),
            {'ts': datetime(2026, 12, 29)},
        )
        self.assertEqual(
            validate({'ts': '29-12-2026'}, {'ts': {'type': 'datetime', 'cast': True, 'formats': '%d-%m-%Y'}}),
            {'ts': datetime(2026, 12, 29)},
        )
        for bad_dt_cast in ('not-a-dt', '2026-13-40T00:00:00Z', '2026-12-29T10:00:00+25:00', 12345):
            with self.assertRaises(Invalid):
                validate({'ts': bad_dt_cast}, {'ts': {'type': 'datetime', 'cast': True}})
        with self.assertRaises(Invalid):
            validate({'ts': '2026-12-29'}, {'ts': {'type': 'datetime', 'cast': True, 'formats': '%d/%m/%Y'}})

        # date (must reject datetime subclass!)
        d = date(2026, 12, 29)
        self.assertEqual(date_validation(d), d)
        self.assertEqual(
            validate({'d': d}, {'d': {'type': 'date', 'min_amount': date(2026, 1, 1), 'max_amount': date(2026, 12, 31), 'gt': date(2026, 1, 1), 'lt': date(2026, 12, 31)}}),
            {'d': d},
        )
        for bad_d in (naive_dt, '2026-12-29', 20261229):
            with self.assertRaises(Invalid):
                validate({'d': bad_d}, {'d': {'type': 'date'}})
        with self.assertRaises(Invalid):
            validate({'d': date(2025, 1, 1)}, {'d': {'type': 'date', 'min_amount': date(2026, 1, 1)}})
        with self.assertRaises(Invalid):
            validate({'d': date(2027, 1, 1)}, {'d': {'type': 'date', 'max_amount': date(2026, 12, 31)}})
        self.assertEqual(
            validate({'d': '2026-12-29'}, {'d': {'type': 'date', 'cast': True}}),
            {'d': d},
        )
        self.assertEqual(
            validate({'d': '29/12/2026'}, {'d': {'type': 'date', 'cast': True, 'formats': '%d/%m/%Y'}}),
            {'d': d},
        )
        for bad_d_cast in ('bad-date', '2026-02-30', naive_dt, 123):
            with self.assertRaises(Invalid):
                validate({'d': bad_d_cast}, {'d': {'type': 'date', 'cast': True}})
        with self.assertRaises(Invalid):
            validate({'d': '2026-12-29'}, {'d': {'type': 'date', 'cast': True, 'formats': ['%d/%m/%Y']}})

        # time
        tm = time(14, 30, 15)
        aware_tm = time(14, 30, 15, tzinfo=timezone.utc)
        self.assertEqual(time_validation(tm), tm)
        self.assertEqual(
            validate({'t': tm}, {'t': {'type': 'time', 'tz': 'naive', 'min_amount': time(9, 0), 'max_amount': time(18, 0), 'gt': time(8, 0), 'lt': time(19, 0)}}),
            {'t': tm},
        )
        self.assertEqual(
            validate({'t': aware_tm}, {'t': {'type': 'time', 'tz': 'aware'}}),
            {'t': aware_tm},
        )
        with self.assertRaises(Invalid):
            validate({'t': '14:30:15'}, {'t': {'type': 'time'}})
        with self.assertRaises(Invalid):
            validate({'t': tm}, {'t': {'type': 'time', 'tz': 'aware'}})
        with self.assertRaises(Invalid):
            validate({'t': aware_tm}, {'t': {'type': 'time', 'tz': 'naive'}})
        with self.assertRaises(Invalid):
            validate({'t': time(7, 0)}, {'t': {'type': 'time', 'min_amount': time(9, 0)}})
        with self.assertRaises(Invalid):
            validate({'t': time(20, 0)}, {'t': {'type': 'time', 'max_amount': time(18, 0)}})
        self.assertEqual(
            validate({'t': '14:30:15.500Z'}, {'t': {'type': 'time', 'cast': True}}),
            {'t': time(14, 30, 15, 500000, tzinfo=timezone.utc)},
        )
        self.assertEqual(
            validate({'t': '14.30'}, {'t': {'type': 'time', 'cast': True, 'formats': '%H.%M'}}),
            {'t': time(14, 30)},
        )
        for bad_t_cast in ('bad-time', '25:00:00', 1430):
            with self.assertRaises(Invalid):
                validate({'t': bad_t_cast}, {'t': {'type': 'time', 'cast': True}})
        with self.assertRaises(Invalid):
            validate({'t': '14:30'}, {'t': {'type': 'time', 'cast': True, 'formats': '%H.%M'}})

        # timedelta
        td = timedelta(hours=2, minutes=30)
        self.assertEqual(timedelta_validation(td), td)
        self.assertEqual(
            validate({'dur': td}, {'dur': {'type': 'timedelta', 'min_amount': timedelta(minutes=1), 'max_amount': timedelta(days=1), 'gt': timedelta(0), 'lt': timedelta(days=2)}}),
            {'dur': td},
        )
        with self.assertRaises(Invalid):
            validate({'dur': 90}, {'dur': {'type': 'timedelta'}})
        with self.assertRaises(Invalid):
            validate({'dur': timedelta(0)}, {'dur': {'type': 'timedelta', 'min_amount': timedelta(seconds=1)}})
        with self.assertRaises(Invalid):
            validate({'dur': timedelta(days=3)}, {'dur': {'type': 'timedelta', 'max_amount': timedelta(days=1)}})
        self.assertEqual(
            validate({'dur': 'PT2H30M'}, {'dur': {'type': 'timedelta', 'cast': True}}),
            {'dur': td},
        )
        self.assertEqual(
            validate({'dur': '-PT15.5S'}, {'dur': {'type': 'timedelta', 'cast': True}}),
            {'dur': timedelta(seconds=-15, microseconds=-500000)},
        )
        self.assertEqual(
            validate({'dur': '1 day, 02:00:00'}, {'dur': {'type': 'timedelta', 'cast': True}}),
            {'dur': timedelta(days=1, hours=2)},
        )
        self.assertEqual(
            validate({'dur': 120.5}, {'dur': {'type': 'timedelta', 'cast': True}}),
            {'dur': timedelta(seconds=120.5)},
        )
        for bad_td_cast in (True, 'P', 'bad-duration', float('nan'), float('inf'), []):
            with self.assertRaises(Invalid):
                validate({'dur': bad_td_cast}, {'dur': {'type': 'timedelta', 'cast': True}})

    def test_enum_set_frozenset_tuple_and_uuid_upgrades(self):
        # enum
        self.assertIs(enum_validation(Tier.PRO, enum_cls=Tier), Tier.PRO)
        self.assertEqual(
            validate({'tier': Tier.FREE}, {'tier': {'type': 'enum', 'enum_cls': Tier}}),
            {'tier': Tier.FREE},
        )
        with self.assertRaises(Invalid):
            validate({'tier': 'free'}, {'tier': {'type': 'enum', 'enum_cls': Tier}})
        self.assertEqual(
            validate({'tier': 'pro'}, {'tier': {'type': 'enum', 'enum_cls': Tier, 'cast': True}}),
            {'tier': Tier.PRO},
        )
        with self.assertRaises(Invalid):
            validate({'prio': True}, {'prio': {'type': 'enum', 'enum_cls': Priority, 'cast': True}})
        with self.assertRaises(Invalid):
            validate({'tier': 'gold'}, {'tier': {'type': 'enum', 'enum_cls': Tier, 'cast': True}})
        # exact literal-style choices without enum_cls (distinguishes 1 from True)
        self.assertEqual(
            validate({'lit': 1}, {'lit': {'type': 'enum', 'choices': (1, 'auto')}}),
            {'lit': 1},
        )
        with self.assertRaises(Invalid):
            validate({'lit': True}, {'lit': {'type': 'enum', 'choices': (1, 'auto')}})
        with self.assertRaises(Invalid):
            validate({'x': Tier.FREE}, {'x': {'type': 'enum'}})

        # set and frozenset
        self.assertEqual(set_validation({1, 2}), {1, 2})
        self.assertEqual(frozenset_validation(frozenset({'a'})), frozenset({'a'}))
        self.assertEqual(
            validate(
                {'tags': {'a', 'b'}},
                {'tags': {'type': 'set', 'min_amount': 1, 'max_amount': 3, 'items': {'type': 'str', 'min_length': 1}}},
            ),
            {'tags': {'a', 'b'}},
        )
        self.assertEqual(
            validate(
                {'tags': ['a', 'b', 'a']},
                {'tags': {'type': 'frozenset', 'cast': True, 'min_amount': 2, 'items': {'type': 'str'}}},
            ),
            {'tags': frozenset({'a', 'b'})},
        )
        for bad_set in (['a'], 'ab', {1: 2}):
            with self.assertRaises(Invalid):
                validate({'tags': bad_set}, {'tags': {'type': 'set'}})
        for bad_cast_set in ('ab', b'ab', {'a': 1}, 123, [[]]):
            with self.assertRaises(Invalid):
                validate({'tags': bad_cast_set}, {'tags': {'type': 'set', 'cast': True}})
        with self.assertRaises(Invalid):
            validate({'tags': set()}, {'tags': {'type': 'set', 'min_amount': 1}})
        with self.assertRaises(Invalid):
            validate({'tags': {1, 2, 3}}, {'tags': {'type': 'set', 'max_amount': 2}})
        with self.assertRaises(Invalid):
            validate({'tags': {'ok', ''}}, {'tags': {'type': 'set', 'items': {'type': 'str', 'min_length': 1}}})

        # tuple (uniform and positional)
        self.assertEqual(tuple_validation((1, 2)), (1, 2))
        self.assertEqual(
            validate(
                {'coords': ['10', '20']},
                {'coords': {'type': 'tuple', 'cast': True, 'min_amount': 2, 'max_amount': 2, 'items': {'type': 'int', 'cast': True}}},
            ),
            {'coords': (10, 20)},
        )
        self.assertEqual(
            validate(
                {'pair': (7, 'ok')},
                {'pair': {'type': 'tuple', 'items': ({'type': 'int', 'min_amount': 1}, {'type': 'str', 'min_length': 2})}},
            ),
            {'pair': (7, 'ok')},
        )
        with self.assertRaises(Invalid):
            validate({'pair': [7, 'ok']}, {'pair': {'type': 'tuple'}})
        with self.assertRaises(Invalid):
            validate({'pair': 'ab'}, {'pair': {'type': 'tuple', 'cast': True}})
        with self.assertRaises(Invalid):
            validate({'pair': (1,)}, {'pair': {'type': 'tuple', 'min_amount': 2}})
        with self.assertRaises(Invalid):
            validate({'pair': (1, 2, 3)}, {'pair': {'type': 'tuple', 'max_amount': 2}})
        with self.assertRaises(Invalid):
            validate({'pair': (7,)}, {'pair': {'type': 'tuple', 'items': ({'type': 'int'}, {'type': 'str'})}})

        # uuid upgrades (version=None, version=1, UUID instances, cast=True)
        u4 = uuid.uuid4()
        u1 = uuid.uuid1()
        self.assertEqual(uuid_validation(u4), u4)
        self.assertEqual(uuid_validation(str(u4), cast=True), u4)
        self.assertEqual(uuid_validation(str(u1), version=None), str(u1))
        self.assertEqual(uuid_validation(str(u1), version=1, cast=True), u1)
        # Default version=4 rejects UUIDv1!
        with self.assertRaises(Invalid):
            uuid_validation(str(u1))
        with self.assertRaises(Invalid):
            uuid_validation(u1)
        with self.assertRaises(Invalid):
            uuid_validation(str(u4), version=1)
        with self.assertRaises(Invalid):
            uuid_validation('not-a-uuid', version=None)


class TestTier2DefaultTypes(unittest.TestCase):

    def test_email_validation(self):
        self.assertEqual(email_validation('alice@example.com'), 'alice@example.com')
        self.assertEqual(
            validate(
                {'mail': '  Alice.Smith+tag@Sub.Example.CO.UK  '},
                {'mail': {'type': 'email', 'cast': True, 'min_length': 5, 'max_length': 100}},
            ),
            {'mail': 'Alice.Smith+tag@sub.example.co.uk'},
        )
        self.assertEqual(
            validate(
                {'mail': 'dev@company.io'},
                {'mail': {'type': 'email', 'regex': r'.*@company\.io$', 'choices': ['dev@company.io']}},
            ),
            {'mail': 'dev@company.io'},
        )
        for bad_email in (
            123, '', 'plainaddress', '@no-local.com', 'no-domain@', 'two@@example.com',
            '.leadingdot@example.com', 'trailingdot.@example.com', 'double..dot@example.com',
            'user@localhost', 'user@bad_domain.com', 'user@-bad.com', 'user@bad-.com',
            'user@domain.c', 'user@domain..com', 'user name@example.com', 'user@example.com\n',
            'a' * 65 + '@example.com', 'u@' + ('a' * 60 + '.') * 5 + 'com',
        ):
            with self.subTest(bad_email=bad_email):
                with self.assertRaises(Invalid):
                    validate({'mail': bad_email}, {'mail': {'type': 'email'}})
        with self.assertRaises(Invalid):
            validate({'mail': 'a@b.co'}, {'mail': {'type': 'email', 'min_length': 10}})
        with self.assertRaises(Invalid):
            validate({'mail': 'long.address@example.com'}, {'mail': {'type': 'email', 'max_length': 10}})
        with self.assertRaises(Invalid):
            validate({'mail': 'a@other.io'}, {'mail': {'type': 'email', 'regex': r'.*@company\.io$'}})
        with self.assertRaises(Invalid):
            validate({'mail': 'a@company.io'}, {'mail': {'type': 'email', 'choices': ['dev@company.io']}})

    def test_url_validation(self):
        self.assertEqual(url_validation('https://example.com/path?q=1'), 'https://example.com/path?q=1')
        self.assertEqual(
            validate(
                {'u': '  http://localhost:8080/health  '},
                {'u': {'type': 'url', 'cast': True, 'min_length': 10, 'max_length': 100}},
            ),
            {'u': 'http://localhost:8080/health'},
        )
        self.assertEqual(
            validate({'u': 'http://127.0.0.1:9000'}, {'u': {'type': 'url'}}),
            {'u': 'http://127.0.0.1:9000'},
        )
        self.assertEqual(
            validate({'u': 'http://[::1]:8000/api'}, {'u': {'type': 'url'}}),
            {'u': 'http://[::1]:8000/api'},
        )
        self.assertEqual(
            validate({'u': 'postgresql://db.internal:5432/app'}, {'u': {'type': 'url', 'schemes': ('postgresql',)}}),
            {'u': 'postgresql://db.internal:5432/app'},
        )
        for bad_url in (
            123, '', 'example.com', 'ftp://example.com', 'http://', 'https:///path',
            'https://exa mple.com', 'https://example.com:99999', 'https://-bad.com',
            'https://singlelabel', 'https://example.com\n',
        ):
            with self.subTest(bad_url=bad_url):
                with self.assertRaises(Invalid):
                    validate({'u': bad_url}, {'u': {'type': 'url'}})
        with self.assertRaises(Invalid):
            validate({'u': 'http://a.co'}, {'u': {'type': 'url', 'min_length': 20}})
        with self.assertRaises(Invalid):
            validate({'u': 'https://example.com/very/long/path'}, {'u': {'type': 'url', 'max_length': 15}})
        with self.assertRaises(Invalid):
            validate({'u': 'https://other.com'}, {'u': {'type': 'url', 'choices': ['https://example.com']}})

    def test_ip_ipv4_ipv6_and_path_validation(self):
        # ip / ipv4 / ipv6
        self.assertEqual(ip_validation('192.168.1.1'), '192.168.1.1')
        self.assertEqual(ip_validation('2001:db8::1'), '2001:db8::1')
        self.assertEqual(ipv4_validation('10.0.0.1', cast=True), IPv4Address('10.0.0.1'))
        self.assertEqual(ipv6_validation('::1', cast=True), IPv6Address('::1'))
        self.assertEqual(ip_validation(IPv4Address('127.0.0.1'), version=4), IPv4Address('127.0.0.1'))
        for bad_ip in ('999.1.1.1', 'not-an-ip', 12345, True, None):
            with self.assertRaises(Invalid):
                ip_validation(bad_ip)
        with self.assertRaises(Invalid):
            ipv4_validation('::1')
        with self.assertRaises(Invalid):
            ipv6_validation('127.0.0.1')
        with self.assertRaises(Invalid):
            ip_validation(IPv6Address('::1'), version=4)

        # path
        p = Path('/etc/hosts')
        self.assertEqual(path_validation(p), p)
        self.assertEqual(path_validation('/var/log/app.log', cast=True), Path('/var/log/app.log'))
        self.assertEqual(path_validation(PurePosixPath('/etc/nginx'), allow_relative=False), PurePosixPath('/etc/nginx'))
        with self.assertRaises(Invalid):
            path_validation('/etc/hosts')
        with self.assertRaises(Invalid):
            path_validation(Path('relative/file.txt'), allow_relative=False)
        with self.assertRaises(Invalid):
            path_validation('bad\x00path', cast=True)
        with self.assertRaises(Invalid):
            path_validation(123, cast=True)


class TestDefaultTypesInAdaptors(unittest.TestCase):

    def test_class_adaptor_and_dataclass_support_all_new_types(self):
        annotated_cls = getattr(typing, 'Annotated', None)
        tag_item_tp = annotated_cls[str, {'min_length': 2}] if annotated_cls is not None else str
        dc_kw = {'slots': True} if sys.version_info >= (3, 10) else {}

        @dataclasses.dataclass(**dc_kw)
        class ServiceConfig:
            enabled: bool
            mode: Literal['fast', 'safe']
            tier: Tier
            budget: Decimal = Field(ge=Decimal('0'))
            created_at: datetime = dataclasses.field(default_factory=lambda: datetime(2026, 12, 29, 12, 0))
            launch_date: date = date(2026, 12, 29)
            cutoff: time = time(23, 59)
            ttl: timedelta = timedelta(seconds=30)
            token: bytes = b'secret'
            tags: Set[tag_item_tp] = dataclasses.field(default_factory=set)
            frozen_roles: FrozenSet[str] = frozenset({'reader'})
            coords: Tuple[int, str] = (1, 'hq')
            scores: Tuple[int, ...] = (10, 20)
            empty_tup: Tuple[()] = ()
            host_ip: IPv4Address = IPv4Address('127.0.0.1')
            v6_ip: Optional[IPv6Address] = None
            root_dir: Path = Path('/tmp')
            contact: Email = Email('ops@example.com')
            endpoint: Url = Url('https://api.example.com')

        raw = {
            'enabled': True,
            'mode': 'fast',
            'tier': Tier.PRO,
            'budget': Decimal('99.50'),
            'tags': {'core', 'api'},
            'coords': (42, 'ams'),
            'scores': (1, 2, 3),
            'contact': 'team@example.com',
            'endpoint': 'https://maat.example.com/v1',
        }
        cfg = to_instance(raw, ServiceConfig)
        self.assertIs(cfg.enabled, True)
        self.assertEqual(cfg.mode, 'fast')
        self.assertIs(cfg.tier, Tier.PRO)
        self.assertEqual(cfg.budget, Decimal('99.50'))
        self.assertEqual(cfg.tags, {'core', 'api'})
        self.assertEqual(cfg.coords, (42, 'ams'))
        self.assertEqual(cfg.scores, (1, 2, 3))
        self.assertEqual(cfg.empty_tup, ())
        self.assertEqual(to_dict(cfg)['contact'], 'team@example.com')

        # Mutable set default isolation
        cfg_default = to_instance({'enabled': False, 'mode': 'safe', 'tier': Tier.FREE, 'budget': Decimal('0')}, ServiceConfig)
        cfg_default.tags.add('mutated')
        cfg_default_2 = to_instance({'enabled': False, 'mode': 'safe', 'tier': Tier.FREE, 'budget': Decimal('0')}, ServiceConfig)
        self.assertEqual(cfg_default_2.tags, set())

        # Invalid values fail cleanly
        with self.assertRaises(Invalid):
            validate_class({**raw, 'enabled': 1}, ServiceConfig)
        with self.assertRaises(Invalid):
            validate_class({**raw, 'mode': 'invalid'}, ServiceConfig)
        with self.assertRaises(Invalid):
            validate_class({**raw, 'contact': 'not-an-email'}, ServiceConfig)
        with self.assertRaises(Invalid):
            validate_class({**raw, 'coords': (42,)}, ServiceConfig)
        with self.assertRaises(Invalid):
            validate_class({**raw, 'empty_tup': (1,)}, ServiceConfig)

        # handle_all_errors=True collects errors across new types
        with self.assertRaises(Invalid) as ctx:
            scale(
                {'mail': 'bad', 'site': 'ftp://nope', 'flag': 'notbool'},
                {
                    'mail': {'type': 'email'},
                    'site': {'type': 'url'},
                    'flag': {'type': 'bool'},
                },
                handle_all_errors=True,
            )
        self.assertEqual([e['loc'] for e in ctx.exception.errors], [('mail',), ('site',), ('flag',)])

    def test_pydantic_adapter_network_and_path_types(self):
        class EndpointModel(BaseModel):
            model_config = ConfigDict(str_strip_whitespace=True)

            owner: EmailStr
            webhook: HttpUrl
            upstream: AnyUrl
            ipv4: IPv4Address
            ipv6: IPv6Address
            cert_path: Path

        m = EndpointModel(
            owner='  Admin@Example.COM  ',
            webhook='https://hooks.example.com/notify',
            upstream='postgresql://db.internal:5432/prod',
            ipv4='192.168.0.10',
            ipv6='2001:db8::8a2e:370:7334',
            cert_path='/etc/ssl/cert.pem',
        )
        self.assertEqual(m.owner, 'Admin@example.com')
        self.assertEqual(m.webhook, 'https://hooks.example.com/notify')
        self.assertEqual(m.upstream, 'postgresql://db.internal:5432/prod')
        self.assertEqual(m.ipv4, IPv4Address('192.168.0.10'))
        self.assertEqual(m.ipv6, IPv6Address('2001:db8::8a2e:370:7334'))
        self.assertEqual(m.cert_path, Path('/etc/ssl/cert.pem'))

        dumped_json = m.model_dump(mode='json')
        self.assertEqual(
            dumped_json,
            {
                'owner': 'Admin@example.com',
                'webhook': 'https://hooks.example.com/notify',
                'upstream': 'postgresql://db.internal:5432/prod',
                'ipv4': '192.168.0.10',
                'ipv6': '2001:db8::8a2e:370:7334',
                'cert_path': '/etc/ssl/cert.pem',
            },
        )

        schema = EndpointModel.model_json_schema()
        props = schema['properties']
        self.assertEqual(props['owner']['format'], 'email')
        self.assertEqual(props['webhook']['format'], 'uri')
        self.assertEqual(props['upstream']['format'], 'uri')
        self.assertEqual(props['ipv4']['format'], 'ipv4')
        self.assertEqual(props['ipv6']['format'], 'ipv6')
        self.assertEqual(props['cert_path']['format'], 'path')

        with self.assertRaises(ValidationError) as err_ctx:
            EndpointModel(
                owner='bad-email',
                webhook='ftp://not-http.example.com',
                upstream='not a url',
                ipv4='::1',
                ipv6='127.0.0.1',
                cert_path=12345,
            )
        self.assertEqual(err_ctx.exception.error_count(), 6)

        # Strict mode check on Path / IPAddress + NUL path error
        with self.assertRaises(ValidationError):
            TypeAdapter(Path).validate_python('/tmp/a', strict=True)
        with self.assertRaises(ValidationError):
            TypeAdapter(Path).validate_python('bad\x00path')
        self.assertEqual(TypeAdapter(Path).validate_python(Path('/tmp/a'), strict=True), Path('/tmp/a'))
        with self.assertRaises(ValidationError):
            TypeAdapter(IPv4Address).validate_python('127.0.0.1', strict=True)
        self.assertEqual(
            TypeAdapter(IPv4Address).validate_python(IPv4Address('127.0.0.1'), strict=True),
            IPv4Address('127.0.0.1'),
        )

    def test_fast_paths_idna_and_adaptor_error_guards(self):
        # Single-key schema fast paths (len(item) == 1) across all new scalar/collection types
        fast_payload = {
            'b': b'raw',
            'dec': Decimal('3.14'),
            'dt': datetime(2026, 12, 29, 12, 0),
            'd': date(2026, 12, 29),
            'tm': time(12, 30),
            'td': timedelta(seconds=10),
            'st': {1, 2},
            'fst': frozenset({1}),
            'tup': (1, 2),
            'p': Path('/tmp'),
        }
        fast_schema = {
            'b': {'type': 'bytes'},
            'dec': {'type': 'decimal'},
            'dt': {'type': 'datetime'},
            'd': {'type': 'date'},
            'tm': {'type': 'time'},
            'td': {'type': 'timedelta'},
            'st': {'type': 'set'},
            'fst': {'type': 'frozenset'},
            'tup': {'type': 'tuple'},
            'p': {'type': 'path'},
        }
        self.assertEqual(validate(fast_payload, fast_schema), fast_payload)

        # IDNA UnicodeError (label > 63 bytes) rejected cleanly
        with self.assertRaises(Invalid):
            email_validation('user@' + ('a' * 64) + '.com')

        # Bare Set / Tuple generics, dict default containing a set, and rejected nested class inside Set/Tuple
        class BareContainers:
            raw_set: Set
            raw_tup: Tuple
            nested_def: dict = {'default': {'roles': {'admin'}}}

        bc = to_instance({'raw_set': {1}, 'raw_tup': (2,)}, BareContainers)
        self.assertEqual(bc.raw_set, {1})
        self.assertEqual(bc.raw_tup, (2,))
        bc.nested_def['roles'].add('mutated')
        bc2 = to_instance({'raw_set': {1}, 'raw_tup': (2,)}, BareContainers)
        self.assertEqual(bc2.nested_def['roles'], {'admin'})

        class InnerCls:
            x: int

        for bad_cls_fn in (
            lambda: type('BadSet', (), {'__annotations__': {'s': Set[InnerCls]}}),
            lambda: type('BadVarTup', (), {'__annotations__': {'t': Tuple[InnerCls, ...]}}),
            lambda: type('BadPosTup', (), {'__annotations__': {'t': Tuple[int, InnerCls]}}),
            lambda: type('BadListInTup', (), {'__annotations__': {'t': Tuple[typing.List[int], int]}}),
        ):
            with self.assertRaises(TypeError):
                validate_class({}, bad_cls_fn())

    def test_review_edge_cases_and_non_ascii_domains(self):
        # BUG-1: malformed IPv6 brackets in URL + mixed-case schemes + url regex
        for bad_bracket_url in ('http://[::1', 'http://[::1:8080/a', 'http://foo]@example.com'):
            with self.assertRaises(Invalid):
                url_validation(bad_bracket_url)
            with self.assertRaises(ValidationError):
                TypeAdapter(HttpUrl).validate_python(bad_bracket_url)
        self.assertEqual(
            url_validation('HTTP://example.com/a', schemes=('HTTP',), regex=r'^HTTP://'),
            'HTTP://example.com/a',
        )

        # BUG-2 & BUG-3: aware vs naive bound comparisons + ZoneInfo awareness
        aware = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
        naive = datetime(2026, 6, 1, 12, 0)
        with self.assertRaises(Invalid):
            validate({'ts': naive}, {'ts': {'type': 'datetime', 'min_amount': aware}})
        with self.assertRaises(Invalid):
            validate({'ts': naive}, {'ts': {'type': 'datetime', 'gt': aware}})
        if sys.version_info >= (3, 9):
            from zoneinfo import ZoneInfo
            z_dt = datetime(2026, 6, 1, 12, 0, tzinfo=ZoneInfo('UTC'))
            self.assertEqual(datetime_validation(z_dt, tz='aware'), z_dt)
            with self.assertRaises(Invalid):
                datetime_validation(z_dt, tz='naive')

        # BUG-4: unregistered type / invalid spec in set/tuple items + nullable element
        with self.assertRaises(Invalid):
            validate({'s': {1}}, {'s': {'type': 'set', 'items': {'type': 'unregistered_xyz'}}})
        with self.assertRaises(Invalid):
            validate({'s': {1}}, {'s': {'type': 'set', 'items': ('not_a_dict',)}})
        self.assertEqual(
            validate({'t': (None, 5)}, {'t': {'type': 'tuple', 'items': {'type': 'int', 'nullable': True}}}),
            {'t': (None, 5)},
        )
        self.assertEqual(
            validate({'t': (None, 'ok')}, {'t': {'type': 'tuple', 'items': ({'type': 'int', 'nullable': True}, {'type': 'str'})}}),
            {'t': (None, 'ok')},
        )

        # BUG-5: timedelta overflow and out-of-range MM/SS
        for bad_td in (1e20, 10 ** 18, 'P99999999999D', '00:99:00', '00:00:60'):
            with self.assertRaises(Invalid):
                timedelta_validation(bad_td, cast=True)

        # BUG-6 & BUG-8.5: strict JSON Path/IP + Field(max_digits=..., decimal_places=...)
        class StrictEndpoint(BaseModel):
            model_config = ConfigDict(strict=True)
            ip4: IPv4Address
            ip6: IPv6Address
            p: Path
            amount: Decimal = Field(max_digits=4, decimal_places=2)

        se = StrictEndpoint.model_validate_json('{"ip4":"10.0.0.1","ip6":"::1","p":"/etc","amount":"12.34"}')
        self.assertEqual(se.ip4, IPv4Address('10.0.0.1'))
        self.assertEqual(se.p, Path('/etc'))
        self.assertEqual(se.amount, Decimal('12.34'))
        with self.assertRaises(ValidationError):
            StrictEndpoint.model_validate_json('{"ip4":"10.0.0.1","ip6":"::1","p":"/etc","amount":"12.345"}')
        with self.assertRaises(ValidationError):
            StrictEndpoint.model_validate_json('{"ip4":"10.0.0.1","ip6":"::1","p":"/etc","amount":"123.45"}')

        # BUG-7 & BUG-8: AnyUrl/Url non-HTTP scheme in ClassAdaptor, Decimal('0E+5'), bool Enum, IDNA domain, IPv6 zone
        class BoolFlag(enum.Enum):
            YES = True

        self.assertIs(enum_validation(True, enum_cls=BoolFlag, cast=True, choices=[BoolFlag.YES]), BoolFlag.YES)
        with self.assertRaises(Invalid):
            enum_validation(1, enum_cls=BoolFlag, cast=True)
        self.assertEqual(decimal_validation(Decimal('0E+5'), max_digits=1), Decimal('0E+5'))

        class CustomUrlBox:
            dsn: Url

        self.assertEqual(
            validate_class({'dsn': 'postgresql://db.example.com:5432/app'}, CustomUrlBox),
            {'dsn': 'postgresql://db.example.com:5432/app'},
        )
        # Non-ASCII IDNA domain + IPv6 zone ID (Python 3.9+) + dict-schema ip/ipv4/ipv6/uuid fast paths
        u4_obj = uuid.uuid4()
        self.assertEqual(validate({'u': u4_obj}, {'u': {'type': 'uuid'}}), {'u': u4_obj})
        self.assertEqual(email_validation('info@münchen.de'), 'info@münchen.de')
        with self.assertRaises(Invalid):
            email_validation('info@.münchen.de')
        with self.assertRaises(Invalid):
            email_validation('info@' + ('ü' * 64) + '.de')
        self.assertEqual(
            validate(
                {'any_ip': '10.0.0.1', 'v4': '192.168.1.1', 'v6': '2001:db8::1'},
                {'any_ip': {'type': 'ip'}, 'v4': {'type': 'ipv4'}, 'v6': {'type': 'ipv6'}},
            ),
            {'any_ip': '10.0.0.1', 'v4': '192.168.1.1', 'v6': '2001:db8::1'},
        )
        with self.assertRaises(Invalid):
            validate({'v4': 'bad'}, {'v4': {'type': 'ipv4'}})
        with self.assertRaises(Invalid):
            validate({'v6': 'bad'}, {'v6': {'type': 'ipv6'}})
        self.assertEqual(ip_validation('10.0.0.1'), '10.0.0.1')
        self.assertEqual(ip_validation('2001:db8::1', cast=True), IPv6Address('2001:db8::1'))
        self.assertEqual(ip_validation('10.0.0.1', cast=True), IPv4Address('10.0.0.1'))
        if sys.version_info >= (3, 9):
            self.assertEqual(ipv6_validation('fe80::1%eth0'), 'fe80::1%eth0')
            with self.assertRaises(Invalid):
                ipv6_validation('not_v6%eth0')

    def test_core_sharp_edges_bool_aso_scale_mutable_defaults_full_regex_and_typos(self):
        import re
        from maat import int_validation, float_validation, registered_transformation, scale, str_validation

        # 1. Core int rejects bool in all modes (bare, bounded, cast=True)
        for bool_v in (True, False):
            with self.assertRaises(Invalid):
                validate({'n': bool_v}, {'n': {'type': 'int'}})
            with self.assertRaises(Invalid):
                validate({'n': bool_v}, {'n': {'type': 'int', 'min_amount': 0, 'max_amount': 5}})
            with self.assertRaises(Invalid):
                int_validation(bool_v, cast=True)
        self.assertEqual(int_validation('42', cast=True), 42)
        self.assertEqual(validate({'n': 1}, {'n': {'type': 'int', 'min_amount': 0}}), {'n': 1})

        class IntCode(enum.IntEnum):
            OK = 200

        self.assertEqual(int_validation(IntCode.OK), 200)

        # 2. scale() on aso_array recursively applies transforms (both fail-fast and handle_all_errors=True)
        registered_transformation['up_test'] = str.upper
        try:
            aso_sc = {
                'by_id': {
                    'type': 'aso_array',
                    'nested': {'name': {'type': 'str', 'transform': 'up_test'}},
                },
            }
            self.assertEqual(
                validate({'by_id': {'a': {'name': 'alice'}}}, aso_sc),
                {'by_id': {'a': {'name': 'alice'}}},
            )
            self.assertEqual(
                scale({'by_id': {'a': {'name': 'alice'}, 'b': {'name': 'bob'}}}, aso_sc),
                {'by_id': {'a': {'name': 'ALICE'}, 'b': {'name': 'BOB'}}},
            )
            self.assertEqual(
                scale({'by_id': {'a': {'name': 'alice'}}}, aso_sc, handle_all_errors=True),
                {'by_id': {'a': {'name': 'ALICE'}}},
            )
        finally:
            registered_transformation.pop('up_test', None)

        # 3. Raw validate() / scale() return item['default'] directly (zero cloning);
        #    ClassAdaptor isolates mutable defaults in the adaptor layer.
        mut_schema = {
            'tags': {'type': 'list', 'default': ['a']},
            'meta': {'type': 'dict', 'default': {'nested': [1]}},
            'roles': {'type': 'set', 'default': {'viewer'}},
            'count': {'type': 'int', 'default': 5},
        }
        r1 = validate({}, mut_schema)
        self.assertIs(r1['tags'], mut_schema['tags']['default'])
        self.assertIs(r1['meta'], mut_schema['meta']['default'])
        self.assertIs(r1['roles'], mut_schema['roles']['default'])
        r2 = scale({}, mut_schema)
        self.assertIs(r2['tags'], mut_schema['tags']['default'])
        r3 = validate({}, mut_schema, handle_all_errors=True)
        self.assertIs(r3['roles'], mut_schema['roles']['default'])

        class _MutClassDefaults:
            tags: typing.List[str] = ['a']
            meta: dict = {'default': {'nested': [1]}}
            roles: Set[str] = {'viewer'}

        c1 = validate_class({}, _MutClassDefaults)
        c1['tags'].append('mutated')
        c1['meta']['nested'].append(99)
        c1['roles'].add('admin')
        c2 = scale_class({}, _MutClassDefaults)
        self.assertEqual(c2, {'tags': ['a'], 'meta': {'nested': [1]}, 'roles': {'viewer'}})
        inst = to_instance({}, _MutClassDefaults)
        self.assertEqual(inst.tags, ['a'])
        self.assertEqual(inst.roles, {'viewer'})

        # 4. full_regex enforces fullmatch across str, email, url, and ClassAdaptor
        self.assertEqual(str_validation('12345', full_regex=r'\d+'), '12345')
        self.assertEqual(str_validation('12345', full_regex=re.compile(r'\d+')), '12345')
        with self.assertRaises(Invalid):
            str_validation('123abc', full_regex=r'\d+')
        self.assertEqual(
            validate({'code': 'AB-12'}, {'code': {'type': 'str', 'full_regex': r'[A-Z]{2}-\d{2}'}}),
            {'code': 'AB-12'},
        )
        with self.assertRaises(Invalid):
            validate({'code': 'AB-12-extra'}, {'code': {'type': 'str', 'full_regex': r'[A-Z]{2}-\d{2}'}})
        with self.assertRaises(Invalid):
            email_validation('ops@example.com', full_regex=r'admin@example\.com')
        with self.assertRaises(Invalid):
            url_validation('https://example.com/v1/extra', full_regex=r'https://example\.com/v1')

        class FullRegexRecord:
            pin: str = {'full_regex': r'\d{4}'}

        self.assertEqual(validate_class({'pin': '0420'}, FullRegexRecord), {'pin': '0420'})
        with self.assertRaises(Invalid):
            validate_class({'pin': '042099'}, FullRegexRecord)

        # 5. max_amount error messages report "more then" instead of "less then"
        with self.assertRaisesRegex(Invalid, 'integer is more then 10'):
            int_validation(15, key='age', max_amount=10)
        with self.assertRaisesRegex(Invalid, r'float is more then 5\.5'):
            float_validation(7.2, key='score', max_amount=5.5)

        # 6. Custom default_factory inside nested single / list / aso_array dataclasses materializes cleanly
        @dataclasses.dataclass
        class LeafWithFactory:
            tokens: typing.List[str] = dataclasses.field(default_factory=lambda: ['tok'])

        @dataclasses.dataclass
        class RootWithNestedFactories:
            one: Optional[LeafWithFactory] = None
            many: typing.List[LeafWithFactory] = dataclasses.field(default_factory=list)
            by_k: typing.Dict[str, LeafWithFactory] = dataclasses.field(default_factory=dict)

        rnf = to_instance({'one': {}, 'many': [{}], 'by_k': {'k': {}}}, RootWithNestedFactories)
        self.assertEqual((rnf.one.tokens, rnf.many[0].tokens, rnf.by_k['k'].tokens), (['tok'], ['tok'], ['tok']))
        self.assertIsNone(to_instance({}, RootWithNestedFactories).one)

    def test_dict_scalar_maps_and_smart_union_across_core_and_class_adaptor(self):
        from maat import dict_validation, union_validation

        # 1. Core dict scalar maps (keys & values validation, nullable values, cast=True)
        map_schema = {
            'counts': {'type': 'dict', 'keys': {'type': 'str', 'min_length': 1}, 'values': {'type': 'int', 'min_amount': 0}},
            'opt_map': {'type': 'dict', 'values': {'type': 'int', 'nullable': True}, 'optional': True},
            'cast_map': {'type': 'dict', 'values': {'type': 'int', 'cast': True}, 'optional': True},
        }
        self.assertEqual(
            validate({'counts': {'a': 1, 'b': 0}, 'opt_map': {'k': None, 'm': 3}, 'cast_map': {'x': '9'}}, map_schema),
            {'counts': {'a': 1, 'b': 0}, 'opt_map': {'k': None, 'm': 3}, 'cast_map': {'x': 9}},
        )
        for bad_map in (
            {'counts': {'': 1}},
            {'counts': {123: 1}},
            {'counts': {'a': -1}},
            {'counts': {'a': True}},
        ):
            with self.assertRaises(Invalid):
                validate(bad_map, map_schema)
        self.assertEqual(dict_validation({'a': '7'}, keys={'type': 'str'}, values={'type': 'int', 'cast': True}), {'a': 7})

        # 2. Core smart union (2-pass Pydantic-style: exact match before coercion)
        smart_u = {'v': {'type': 'union', 'cast': True, 'any_of': ({'type': 'bool'}, {'type': 'int'}, {'type': 'str', 'min_length': 2})}}
        self.assertIs(validate({'v': True}, smart_u)['v'], True)
        self.assertEqual(validate({'v': 1}, smart_u)['v'], 1)
        self.assertIsNot(validate({'v': 1}, smart_u)['v'], True)
        self.assertEqual(validate({'v': '42'}, smart_u)['v'], '42')
        self.assertIs(validate({'v': 'y'}, smart_u)['v'], True)
        self.assertEqual(validate({'v': '7'}, smart_u)['v'], 7)
        with self.assertRaises(Invalid):
            validate({'v': []}, smart_u)
        with self.assertRaises(Invalid):
            union_validation(1, any_of=())
        self.assertEqual(
            union_validation(None, any_of=({'type': 'int', 'nullable': True}, {'type': 'str'})),
            None,
        )
        # Branch-level cast=True still runs strict Pass 1 before Pass 2 coercion
        branch_cast_u = {'v': {'type': 'union', 'any_of': ({'type': 'int', 'cast': True}, {'type': 'str'})}}
        self.assertEqual(validate({'v': '42'}, branch_cast_u)['v'], '42')
        self.assertEqual(
            union_validation('42', any_of=({'type': 'int', 'cast': True}, {'type': 'bool'})),
            42,
        )

        # 3. ClassAdaptor unification: Dict[str, T], Dict[str, Optional[T]], Union[A, B], Optional[Union[A, B]], List[Union[A, B]], Dict[str, Union[A, B]]
        @dataclasses.dataclass
        class UnifiedPayload:
            metrics: typing.Dict[str, float]
            nullable_scores: typing.Dict[str, Optional[int]]
            id_or_slug: typing.Union[int, str]
            opt_flag_or_count: Optional[typing.Union[bool, int]] = None
            mixed_items: typing.List[typing.Union[int, str]] = dataclasses.field(default_factory=list)
            env: typing.Dict[str, typing.Union[int, bool, str]] = dataclasses.field(default_factory=dict)

        up = to_instance(
            {
                'metrics': {'p99': 1.25},
                'nullable_scores': {'a': 10, 'b': None},
                'id_or_slug': 'alpha',
                'opt_flag_or_count': True,
                'mixed_items': [1, 'two', 3],
                'env': {'PORT': 8080, 'DEBUG': False, 'HOST': '0.0.0.0'},
            },
            UnifiedPayload,
        )
        self.assertEqual(up.metrics, {'p99': 1.25})
        self.assertEqual(up.nullable_scores, {'a': 10, 'b': None})
        self.assertEqual(up.id_or_slug, 'alpha')
        self.assertIs(up.opt_flag_or_count, True)
        self.assertEqual(up.mixed_items, [1, 'two', 3])
        self.assertIs(up.env['DEBUG'], False)
        self.assertEqual(up.env['PORT'], 8080)

        for bad_up in (
            {'metrics': {'p99': 'bad'}, 'nullable_scores': {}, 'id_or_slug': 1},
            {'metrics': {}, 'nullable_scores': {'a': 'bad'}, 'id_or_slug': 1},
            {'metrics': {}, 'nullable_scores': {}, 'id_or_slug': [1]},
            {'metrics': {}, 'nullable_scores': {}, 'id_or_slug': 1, 'mixed_items': [1.5]},
            {'metrics': {}, 'nullable_scores': {}, 'id_or_slug': 1, 'env': {'X': [1]}},
        ):
            with self.assertRaises(Invalid):
                validate_class(bad_up, UnifiedPayload)


if __name__ == '__main__':
    unittest.main()
