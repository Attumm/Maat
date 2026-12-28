import re
from datetime import datetime, timedelta, timezone
from typing import Annotated, Dict, List, Optional, Type, Union

from maat import (
    BaseModel as MaatBaseModel,
    ClassAdaptor,
    ConfigDict,
    Field,
    Invalid,
    ValidationError as MaatValidationError,
    types,
    validate,
    version,
)


date_expr = r'(?P<year>\d{4})-(?P<month>\d{1,2})-(?P<day>\d{1,2})'
time_expr = (
    r'(?P<hour>\d{1,2}):(?P<minute>\d{1,2})'
    r'(?::(?P<second>\d{1,2})(?:\.(?P<microsecond>\d{1,6})\d{0,6})?)?'
    r'(?P<tzinfo>Z|[+-]\d{2}(?::?\d{2})?)?$'
)

date_re = re.compile(f'{date_expr}$')
time_re = re.compile(time_expr)
datetime_re = re.compile(f'{date_expr}[T ]{time_expr}')

EPOCH = datetime(1970, 1, 1)
MS_WATERSHED = int(2e10)
MAX_NUMBER = int(3e20)


def get_numeric(value, native_expected_type):
    if isinstance(value, (int, float)):
        return value
    try:
        return float(value)
    except ValueError:
        return None
    except TypeError:
        raise TypeError(f'invalid type; expected {native_expected_type}, string, bytes, int or float')


def _parse_timezone(value: Optional[str], error: Type[Exception]) -> Union[None, int, timezone]:
    if value == 'Z':
        return timezone.utc
    elif value is not None:
        offset_mins = int(value[-2:]) if len(value) > 3 else 0
        offset = 60 * int(value[1:3]) + offset_mins
        if value[0] == '-':
            offset = -offset
        try:
            return timezone(timedelta(minutes=offset))
        except ValueError:
            raise error()
    else:
        return None


def from_unix_seconds(seconds: Union[int, float]) -> datetime:
    if seconds > MAX_NUMBER:
        return datetime.max
    elif seconds < -MAX_NUMBER:
        return datetime.min

    while abs(seconds) > MS_WATERSHED:
        seconds /= 1000
    dt = EPOCH + timedelta(seconds=seconds)
    return dt.replace(tzinfo=timezone.utc)


def _make_datetime_parse(exc_cls):
    def _parse(val, key, *args, **kwargs):
        if isinstance(val, datetime):
            return val

        number = get_numeric(val, 'datetime')
        if number is not None:
            return from_unix_seconds(number)

        if isinstance(val, bytes):
            val = val.decode()

        match = datetime_re.match(val)  # type: ignore
        if match is None:
            raise exc_cls(f'key: "{key}" contains invalid item "{type(val).__name__}": unable to convert from type')

        kw = match.groupdict()
        if kw['microsecond']:
            kw['microsecond'] = kw['microsecond'].ljust(6, '0')

        tzinfo = _parse_timezone(kw.pop('tzinfo'), exc_cls)
        kw_: Dict[str, Union[None, int, timezone]] = {k: int(v) for k, v in kw.items() if v is not None}
        kw_['tzinfo'] = tzinfo

        try:
            return datetime(**kw_)  # type: ignore
        except ValueError:
            raise exc_cls(f'key: "{key}" contains invalid item "{type(val).__name__}": unable to convert from type')

    return _parse


datetime_parse = _make_datetime_parse(Invalid)
datetime_parse.takes_item = True
types['datetime'] = datetime_parse


def _maat_schema():
    return {
        'id': {'type': 'int'},
        'client_name': {'type': 'str', 'max_length': 255},
        'sort_index': {'type': 'float'},
        'client_phone': {'type': 'str', 'max_length': 255, 'optional': True, 'nullable': True},
        'location': {'type': 'dict', 'nested': {
            'latitude': {'type': 'float'},
            'longitude': {'type': 'float'},
        }},
        'contractor': {'type': 'int', 'cast': True, 'min_amount': 1},
        'upstream_http_referrer': {'type': 'str', 'max_length': 1023, 'optional': True, 'nullable': True},
        'grecaptcha_response': {'type': 'str', 'min_length': 20, 'max_length': 1000},
        'last_updated': {'type': 'datetime'},
        'skills': {'type': 'list_dicts', 'nested': {
            'subject': {'type': 'str'},
            'subject_id': {'type': 'int'},
            'category': {'type': 'str'},
            'qual_level': {'type': 'str'},
            'qual_level_id': {'type': 'int'},
            'qual_level_ranking': {'type': 'float', 'default': 0},
        }},
    }


class TestMaat:
    package = 'maat'
    version = version

    def __init__(self, allow_extra):
        self.schema = _maat_schema()

    def validate(self, data):
        try:
            return True, validate(data, self.schema)
        except Invalid as e:
            return False, str(e)


class TestMaatClasses:
    package = 'maat (classes)'
    version = version

    def __init__(self, allow_extra):
        class Location:
            latitude: float
            longitude: float

        class Skill:
            subject: str
            subject_id: int
            category: str
            qual_level: str
            qual_level_id: int
            qual_level_ranking: float = 0

        class Model:
            id: int
            client_name: str = {'max_length': 255}
            sort_index: float
            client_phone: Optional[str] = {'max_length': 255, 'optional': True}
            location: Location
            contractor: int = {'cast': True, 'min_amount': 1}
            upstream_http_referrer: Optional[str] = {'max_length': 1023, 'optional': True}
            grecaptcha_response: str = {'min_length': 20, 'max_length': 1000}
            last_updated: 'datetime'
            skills: List[Skill]

        self._types = (Model, Location, Skill)
        self.adaptor = ClassAdaptor(Model)

    def validate(self, data):
        try:
            return True, self.adaptor.to_instance(data)
        except Invalid as e:
            return False, str(e)


class TestMaatPydantic:
    package = 'maat (pydantic)'
    version = version

    def __init__(self, allow_extra):
        class Location(MaatBaseModel):
            latitude: Optional[float] = None
            longitude: Optional[float] = None

        class Skill(MaatBaseModel):
            subject: str
            subject_id: int
            category: str
            qual_level: str
            qual_level_id: int
            qual_level_ranking: float = 0

        class Model(MaatBaseModel):
            model_config = ConfigDict(extra='allow' if allow_extra else 'forbid')
            id: int
            client_name: Annotated[str, Field(max_length=255)]
            sort_index: float
            client_phone: Optional[Annotated[str, Field(max_length=255)]] = None
            location: Optional[Location] = None
            contractor: Optional[Annotated[int, Field(gt=0)]] = None
            upstream_http_referrer: Optional[Annotated[str, Field(max_length=1023)]] = None
            grecaptcha_response: Annotated[str, Field(min_length=20, max_length=1000)]
            last_updated: Optional[datetime] = None
            skills: List[Skill] = []

        self.model = Model

    def validate(self, data):
        try:
            return True, self.model.model_validate(data)
        except MaatValidationError as e:
            return False, e.errors()

    def to_json(self, model):
        return model.model_dump_json()
