import os
import sys
import unittest

from deepdiff import DeepDiff as ddiff

import base64
from Crypto.Cipher import AES

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../')))


def encode(msg_text):
    """Encrypt plaintext with AES-GCM and return base64 string."""
    secret_key = base64.b64decode(os.environ['secret'])
    cipher = AES.new(secret_key, AES.MODE_GCM, nonce=os.urandom(12))
    ciphertext, tag = cipher.encrypt_and_digest(msg_text.encode('utf-8'))
    return base64.b64encode(cipher.nonce + tag + ciphertext).decode('utf-8')


def decode(encoded):
    """Verify and decrypt base64 AES-GCM ciphertext."""
    secret_key = base64.b64decode(os.environ['secret'])
    raw = base64.b64decode(encoded)
    cipher = AES.new(secret_key, AES.MODE_GCM, nonce=raw[:12])
    return cipher.decrypt_and_verify(raw[28:], raw[12:28]).decode('utf-8')


import maat  # noqa:E402
os.environ['secret'] = base64.b64encode(os.urandom(32)).decode('utf-8')
maat.registered_transformation['encode'] = encode
maat.registered_transformation['decode'] = decode


class TestEncryptDecrypt(unittest.TestCase):
    """For EU compliance reasons user data is stored encrypted in
    the database. Following examples take the stated above as true."""

    def setUp(self):
        os.environ['secret'] = base64.b64encode(os.urandom(32)).decode('utf-8')
        maat.registered_transformation['encode'] = encode
        maat.registered_transformation['decode'] = decode
        self.expected = {
            'name': 'John Doe',
            'address': 'John Doe Street',
        }

    def test_validate_and_transform_incoming_data(self):
        """This test takes data, validates and then encrypts."""
        test_input = {
            'name': 'John Doe',
            'address': 'John Doe Street',
        }
        counter_dict = {
            'name': {
                'type': 'str', 'regex': 'John Doe', 'transform': 'encode'
            },
            'address': {
                'type': 'str', 'regex': 'John Doe Street', 'transform': 'encode'
            },
        }
        validated_items = maat.scale(test_input, counter_dict)
        self.assertNotEqual(validated_items['name'], self.expected['name'])
        self.assertNotEqual(validated_items['address'], self.expected['address'])

        decrypted_items = {k: decode(v) for k, v in validated_items.items()}
        difference = ddiff(decrypted_items, self.expected)
        self.assertEqual(difference, {})

    def test_decrypt_validate_and_encrypt(self):
        """This test takes encrypted data, validates and then re-encrypts with a fresh nonce."""
        test_input = {k: encode(v) for k, v in self.expected.items()}

        counter_dict = {
            'name': {
                'type': 'str', 'regex': 'John Doe',
                'pre_transform': 'decode', 'transform': 'encode'
            },
            'address': {
                'type': 'str', 'regex': 'John Doe Street',
                'pre_transform': 'decode', 'transform': 'encode'
            },
        }
        validated_items = maat.scale(test_input, counter_dict)
        self.assertNotEqual(validated_items['name'], test_input['name'])
        self.assertNotEqual(validated_items['address'], test_input['address'])

        decrypted_items = {k: decode(v) for k, v in validated_items.items()}
        difference = ddiff(decrypted_items, self.expected)
        self.assertEqual(difference, {})

    def test_decrypt_validate_and_encrypt_fail_on_name(self):
        """This test takes encrypted data, validates and before
        encrypting fails because the value of name is not valid."""
        test_input = {k: encode(v) for k, v in self.expected.items()}

        counter_dict = {
            'name': {
                'type': 'str', 'regex': 'Jane',
                'pre_transform': 'decode', 'transform': 'encode'
            },
            'address': {
                'type': 'str', 'regex': 'John Doe Street',
                'pre_transform': 'decode', 'transform': 'encode'
            },
        }

        err_msg = 'key: "name" contains invalid item "John Doe": does not adhere to regex rules Jane'
        with self.assertRaisesRegex(maat.Invalid, err_msg):
            _ = maat.scale(test_input, counter_dict)

    def test_tampered_ciphertext_fails_authentication(self):
        """Tampering with AES-GCM ciphertext fails authentication before validation."""
        test_input = {k: encode(v) for k, v in self.expected.items()}
        raw = bytearray(base64.b64decode(test_input['name']))
        raw[-1] ^= 0x01
        test_input['name'] = base64.b64encode(bytes(raw)).decode('utf-8')

        counter_dict = {
            'name': {
                'type': 'str', 'regex': 'John Doe',
                'pre_transform': 'decode', 'transform': 'encode'
            },
            'address': {
                'type': 'str', 'regex': 'John Doe Street',
                'pre_transform': 'decode', 'transform': 'encode'
            },
        }

        with self.assertRaises(ValueError):
            _ = maat.scale(test_input, counter_dict)


if __name__ == '__main__':
    unittest.main()
