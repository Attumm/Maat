from importlib.metadata import version as _pkg_version
import marshmallow
from marshmallow import EXCLUDE, INCLUDE, Schema, ValidationError, fields, validate

_MM_VERSION = getattr(marshmallow, '__version__', None) or _pkg_version('marshmallow')
_IS_MM4 = int(_MM_VERSION.split('.')[0]) >= 4
_DEFAULT_KW = {'load_default': 0} if _IS_MM4 else {'default': 0}


class TestMarshmallow:
    package = 'marshmallow'
    version = _MM_VERSION

    def __init__(self, allow_extra):
        unknown_mode = INCLUDE if allow_extra else EXCLUDE

        class LocationSchema(Schema):
            class Meta:
                unknown = unknown_mode

            latitude = fields.Float(allow_none=True)
            longitude = fields.Float(allow_none=True)

        class SkillSchema(Schema):
            class Meta:
                unknown = unknown_mode

            subject = fields.Str(required=True)
            subject_id = fields.Integer(required=True)
            category = fields.Str(required=True)
            qual_level = fields.Str(required=True)
            qual_level_id = fields.Integer(required=True)
            qual_level_ranking = fields.Float(**_DEFAULT_KW)

        class Model(Schema):
            class Meta:
                unknown = unknown_mode

            id = fields.Integer(required=True)
            client_name = fields.Str(validate=validate.Length(max=255), required=True)
            sort_index = fields.Float(required=True)
            # client_email = fields.Email()
            client_phone = fields.Str(validate=validate.Length(max=255), allow_none=True)

            location = fields.Nested(LocationSchema, allow_none=True)

            contractor = fields.Integer(validate=validate.Range(min=1), allow_none=True)
            upstream_http_referrer = fields.Str(validate=validate.Length(max=1023), allow_none=True)
            grecaptcha_response = fields.Str(validate=validate.Length(min=20, max=1000), required=True)
            last_updated = fields.DateTime(allow_none=True)
            skills = fields.Nested(SkillSchema, many=True)

        self.allow_extra = allow_extra
        self.schema = Model()

    def validate(self, data):
        try:
            result = self.schema.load(data)
        except ValidationError as e:
            return False, e.normalized_messages()
        else:
            return True, result
