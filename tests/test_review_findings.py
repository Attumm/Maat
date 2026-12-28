"""Regression tests for issues found reviewing Maat PR #33."""
import os
import sys
import unittest
from dataclasses import dataclass

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../')))

from maat import (  # noqa: E402
    BaseModel,
    ClassAdaptor,
    Field,
    Invalid,
    ValidationError,
    pydantic_model,
)


class TestMultipleOfFloatPrecision(unittest.TestCase):
    def test_multiple_of_accepts_exact_decimal_multiple(self):
        # 0.3 % 0.1 != 0 in binary float; real pydantic still accepts 0.3.
        class Price(BaseModel):
            amount: float = Field(multiple_of=0.1)

        price = Price(amount=0.3)
        self.assertEqual(price.amount, 0.3)

    def test_multiple_of_still_rejects_a_genuine_non_multiple(self):
        class Price(BaseModel):
            amount: float = Field(multiple_of=0.1)

        with self.assertRaises(ValidationError):
            Price(amount=0.25)


class TestSlottedDataclassFieldsSet(unittest.TestCase):
    @unittest.skipUnless(sys.version_info >= (3, 10), 'dataclass(slots=True) needs 3.10+')
    def test_exclude_unset_respects_defaults_on_slotted_dataclass(self):
        # weakref.ref() fails on slotted dataclasses (no __weakref__ slot),
        # which silently breaks fields-set tracking.
        @pydantic_model
        @dataclass(slots=True)
        class SlottedTwoFields:
            code: int = Field(ge=1)
            name: str = 'default_name'

        inst = SlottedTwoFields(code=10)
        self.assertEqual(inst.model_fields_set, {'code'})
        self.assertEqual(inst.model_dump(exclude_unset=True), {'code': 10})


class TestFieldBoundsDroppedByClassAdaptor(unittest.TestCase):
    def test_gt_is_enforced_when_validated_via_class_adaptor(self):
        # Field()'s maat-compat dict only maps ge/le, not gt/lt.
        @dataclass
        class Bounded:
            x: int = Field(gt=5)

        ca = ClassAdaptor(Bounded)
        with self.assertRaises(Invalid):
            ca.validate({'x': 1})

    def test_lt_is_enforced_when_validated_via_class_adaptor(self):
        @dataclass
        class Bounded:
            x: int = Field(lt=5)

        ca = ClassAdaptor(Bounded)
        with self.assertRaises(Invalid):
            ca.validate({'x': 10})

    def test_float_gt_and_lt_enforced_when_validated_via_class_adaptor(self):
        @dataclass
        class BoundedFloat:
            x: float = Field(gt=1.5, lt=5.5)

        ca = ClassAdaptor(BoundedFloat)
        self.assertEqual(ca.validate({'x': 2.5}), {'x': 2.5})
        with self.assertRaises(Invalid):
            ca.validate({'x': 1.5})
        with self.assertRaises(Invalid):
            ca.validate({'x': 5.5})


if __name__ == '__main__':
    unittest.main()
