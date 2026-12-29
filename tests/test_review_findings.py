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
    PydanticAdapter,
    ValidationError,
    pydantic_model,
    to_instance,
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

    @unittest.skipUnless(sys.version_info >= (3, 10), 'dataclass(slots=True) needs 3.10+')
    def test_slotted_custom_and_inherited_del_no_id_collision_or_leak(self):
        import gc
        from maat.adaptors import _pydantic_bridge as _pb

        del_events = []

        @dataclass(slots=True)
        class SlottedWithOwnDel:
            code: int
            label: str = 'def'

            def __del__(self):
                del_events.append(('own', self.code))

        class BaseWithDel:
            __slots__ = ()

            def __del__(self):
                del_events.append(('base', getattr(self, 'code', None)))

        @dataclass(slots=True)
        class SlottedInheritedDel(BaseWithDel):
            code: int
            label: str = 'def'

        pa_own = PydanticAdapter(SlottedWithOwnDel)
        pa_inh = PydanticAdapter(SlottedInheritedDel)

        before_keys = set(_pb._SLOTTED_FIELDS_SET.keys())
        for idx in range(50):
            o1 = pa_own.validate_python({'code': idx})
            o2 = pa_inh.validate_python({'code': idx})
            self.assertEqual(pa_own.dump_python(o1, exclude_unset=True), {'code': idx})
            self.assertEqual(pa_inh.dump_python(o2, exclude_unset=True), {'code': idx})
            del o1, o2
        gc.collect()

        self.assertEqual(len([e for e in del_events if e[0] == 'own']), 50)
        self.assertEqual(len([e for e in del_events if e[0] == 'base']), 50)
        self.assertEqual(set(_pb._SLOTTED_FIELDS_SET.keys()) - before_keys, set())

        # Direct constructor instances reusing freed memory addresses must never pick up stale fields_set
        fresh = [SlottedWithOwnDel(code=i) for i in range(50)]
        for item in fresh:
            self.assertEqual(pa_own.dump_python(item, exclude_unset=True), {'code': item.code, 'label': 'def'})


class TestNonMutatingCompilationAndDataclassPostInit(unittest.TestCase):
    def test_pydantic_adapter_does_not_mutate_user_plain_or_dataclass_types(self):
        @dataclass
        class CleanUserDC:
            x: int
            y: str = 'ok'

        class CleanPlain:
            x: int
            y: str = 'ok'

        dc_keys_before = set(CleanUserDC.__dict__.keys())
        plain_keys_before = set(CleanPlain.__dict__.keys())

        pa_dc = PydanticAdapter(CleanUserDC)
        pa_pl = PydanticAdapter(CleanPlain)
        self.assertEqual(pa_dc.validate_python({'x': 1}).x, 1)
        self.assertEqual(pa_pl.validate_python({'x': 2}).x, 2)

        self.assertEqual(set(CleanUserDC.__dict__.keys()), dc_keys_before)
        self.assertEqual(set(CleanPlain.__dict__.keys()), plain_keys_before)

    def test_class_adaptor_mutate_class_false_and_dataclass_post_init_opt_in(self):
        from dataclasses import field
        from typing import Dict, List, Optional

        class UntouchedPlain:
            age: int = {'min_amount': 18}
            tags: List[str] = ['guest']

        snap_keys = set(UntouchedPlain.__dict__.keys())
        ad_nomut = ClassAdaptor(UntouchedPlain, mutate_class=False)
        self.assertEqual(set(UntouchedPlain.__dict__.keys()), snap_keys)
        self.assertEqual(UntouchedPlain.age, {'min_amount': 18})
        self.assertIs(type(UntouchedPlain.tags), list)

        u1 = ad_nomut.to_instance({'age': 21})
        u1.tags.append('edited')
        u2 = ad_nomut.to_instance({'age': 25})
        self.assertEqual(u2.tags, ['guest'])
        with self.assertRaises(Invalid):
            ad_nomut.validate({'age': 12})

        @dataclass
        class LineItem:
            price: int
            qty: int
            subtotal: int = field(init=False, default=0)

            def __post_init__(self):
                if self.qty <= 0:
                    raise ValueError('qty must be positive')
                self.subtotal = self.price * self.qty

        @dataclass
        class Order:
            primary: LineItem
            items: List[LineItem]
            by_sku: Dict[str, LineItem]
            opt_bonus: Optional[LineItem] = None
            grand_total: int = field(init=False, default=0)

            def __post_init__(self):
                self.grand_total = (
                    self.primary.subtotal
                    + sum(i.subtotal for i in self.items)
                    + sum(v.subtotal for v in self.by_sku.values())
                )

        payload = {
            'primary': {'price': 10, 'qty': 2},
            'items': [{'price': 5, 'qty': 3}],
            'by_sku': {'A1': {'price': 7, 'qty': 1}},
        }
        # Default call_post_init=False keeps fast direct hydration
        ord_fast = to_instance(payload, Order)
        self.assertEqual(ord_fast.grand_total, 0)

        # Opt-in call_post_init=True runs __post_init__ bottom-up across nested and root dataclasses
        ord_post = to_instance(payload, Order, call_post_init=True)
        self.assertEqual(ord_post.primary.subtotal, 20)
        self.assertEqual(ord_post.items[0].subtotal, 15)
        self.assertEqual(ord_post.by_sku['A1'].subtotal, 7)
        self.assertEqual(ord_post.grand_total, 42)

        ad_post = ClassAdaptor(Order, call_post_init=True)
        self.assertEqual(ad_post.to_instance(payload).grand_total, 42)
        with self.assertRaises(ValueError):
            ad_post.to_instance({**payload, 'primary': {'price': 10, 'qty': 0}})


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
