import os
import sys
import uuid
import unittest

from deepdiff import DeepDiff as ddiff

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../')))
import maat

from maat.exceptions import Invalid

from maat.validations import str_validation, float_validation, list_validation, dict_validation, uuid_validation


class Foo(str):
    """Error once when str is called.
    Test report should not have Exception
    """

    def __init__(self):
        self.first_time = True

    def __str__(self):
        if self.first_time:
            self.first_time = False
            raise ValueError
        return "i'm foo who are you?"


class TestHandleStrCast(unittest.TestCase):

    def setUp(self):
        pass

    def test_validation(self):
        """Happy path test"""

        expected = Foo()
        result = str_validation(val=expected)
        self.assertEqual(result, expected)


    def test_validation_with_cast(self):
        
        with self.assertRaisesRegex(Invalid, 'key: "None" contains invalid item "Foo": unable to convert from type  to str'):
            str_validation(val=Foo(), cast=True)

class TestInvalidUUID(unittest.TestCase):

    def test_message_has_key_and_value(self):
        with self.assertRaisesRegex(Invalid, 'key: "id" contains invalid item "foo": invalid UUID4'):
            uuid_validation(val='foo', key='id')

    def test_non_v4_uuids_rejected_with_key_and_value(self):
        for val in (
            '00000000-0000-0000-0000-000000000000',
            str(uuid.uuid1()),
            str(uuid.uuid3(uuid.NAMESPACE_DNS, 'example.com')),
            str(uuid.uuid5(uuid.NAMESPACE_DNS, 'example.com')),
        ):
            expected_msg = f'key: "id" contains invalid item "{val}": invalid UUID4'
            with self.assertRaises(Invalid) as ctx:
                uuid_validation(val=val, key='id')
            self.assertEqual(str(ctx.exception), expected_msg)
            with self.assertRaises(Invalid) as ctx_v:
                maat.validate({'id': val}, {'id': {'type': 'uuid'}})
            self.assertEqual(str(ctx_v.exception), expected_msg)


if __name__ == '__main__':
    unittest.main()
