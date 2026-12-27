"""Follow-up regressions for Attumm/Maat PR 33 at 5d31cbf.

Run with python -m unittest -v tests.test_pr33_followup.
Set MAAT_TEST_WITH_REAL_PYDANTIC=1 to compare the shared behavior.
The Maat-specific expectations cover its new collector and dataclass adapter.
"""

import os
import sys
import unittest
from dataclasses import dataclass
from importlib.util import find_spec
from typing import Dict, List
from unittest.mock import patch

REFERENCE = os.getenv("MAAT_TEST_WITH_REAL_PYDANTIC") == "1"
if REFERENCE:
    import pydantic as m
else:
    import maat as m


class Guest(m.BaseModel):
    name: str
    notes: str


class Trip(m.BaseModel):
    guests: List[Guest]


class ResponseTests(unittest.TestCase):
    def setUp(self):
        self.trip = Trip(guests=[{"name": "Ada", "notes": "bring towels"}])
        self.public = {"guests": [{"name": "Ada"}]}

    def test_list_exclusion_applies_to_every_guest(self):
        rules = {"guests": {"__all__": {"notes"}}}
        self.assertEqual(self.trip.model_dump(exclude=rules), self.public)

    def test_list_include_can_select_a_single_field_by_index(self):
        rules = {"guests": {0: {"name"}}}
        self.assertEqual(self.trip.model_dump(include=rules), self.public)

    def test_map_exclusion_reaches_named_entry(self):
        class Directory(m.BaseModel):
            guests: Dict[str, Guest]

        directory = Directory(guests={"primary": self.trip.guests[0]})
        rules = {"guests": {"primary": {"notes"}}}
        self.assertEqual(directory.model_dump(exclude=rules),
                         {"guests": {"primary": {"name": "Ada"}}})

    @unittest.skipUnless(find_spec("fastapi") and find_spec("httpx"), "Requires FastAPI and httpx")
    def test_fastapi_response_omits_excluded_notes(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        app = FastAPI()

        @app.get("/trip", response_model=Trip,
                 response_model_exclude={"guests": {"__all__": {"notes"}}})
        def get_trip():
            return self.trip

        with TestClient(app) as client:
            response = client.get("/trip")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), self.public)


class ValidatorTests(unittest.TestCase):
    def test_assignment_enforces_cross_field_rule(self):
        class Stay(m.BaseModel):
            model_config = m.ConfigDict(validate_assignment=True)
            start: int
            end: int

            @m.model_validator(mode="after")
            def check_dates(self):
                if self.end <= self.start:
                    raise ValueError("checkout must follow check-in")
                return self

        stay = Stay(start=2, end=4)
        stay.end = 5
        self.assertEqual(stay.end, 5)
        with self.assertRaises(m.ValidationError):
            stay.end = 1

    def test_invalid_field_does_not_repeat_before_model_validator(self):
        calls = []

        class Quantity(m.BaseModel):
            count: int

            @m.model_validator(mode="before")
            @classmethod
            def record_input(cls, data):
                calls.append(data["count"])
                return data

        with self.assertRaises(m.ValidationError):
            Quantity(count="bad")
        self.assertEqual(calls, ["bad"])


@unittest.skipIf(REFERENCE, "Maat features")
class MaatTests(unittest.TestCase):
    @unittest.skipUnless(sys.version_info >= (3, 10), "Slotted dataclasses need Python 3.10+")
    def test_live_slotted_instances_keep_their_field_sets(self):
        @m.pydantic_model
        @dataclass(slots=True)
        class Update:
            name: str
            comment: str = "unset"

        first = Update(name="first")
        self.assertEqual(first.model_dump(exclude_unset=True), {"name": "first"})
        # Hold all objects so CPython cannot reuse their ids.
        others = [Update(name=str(i)) for i in range(4096)]
        self.assertEqual(len(others), 4096)
        self.assertEqual(first.model_dump(exclude_unset=True), {"name": "first"})

    def test_invalid_sibling_does_not_replay_a_transform(self):
        calls = []

        def observe(value):
            calls.append(value)
            return value

        schema = {"price": {"type": "int", "transform": "record_price"},
                  "count": {"type": "int"}}
        with patch.dict(m.registered_transformation, {"record_price": observe}):
            with self.assertRaises(m.Invalid) as err:
                m.scale({"price": 5, "count": "bad"}, schema, handle_all_errors=True)
        self.assertEqual([e["loc"] for e in err.exception.errors], [("count",)])
        self.assertEqual(calls, [5])

    @staticmethod
    def reject(value):
        raise m.Invalid("stay rejected")

    def check_transform_errors(self, kind, use_scale):
        schema = {
            "stay": {"type": "dict", "nested": {"days": {"type": "int"}}, kind: "reject_stay"},
            "guests": {"type": "int"},
        }
        data = {"stay": {"days": 1}, "guests": "bad"}
        with patch.dict(m.registered_transformation, {"reject_stay": self.reject}):
            if use_scale:
                with self.assertRaises(m.Invalid) as caught:
                    m.scale(data, schema, handle_all_errors=True)
                errors = caught.exception.errors
            else:
                errors = m.collect_all_errors(data, schema, use_transforms=True)
        self.assertIsInstance(errors, list)
        self.assertEqual([e["loc"] for e in errors], [("stay",), ("guests",)])

    def test_collector_includes_nested_pre_transform_failure(self):
        self.check_transform_errors("pre_transform", use_scale=False)

    def test_collector_includes_nested_post_transform_failure(self):
        self.check_transform_errors("transform", use_scale=False)

    def test_scale_includes_nested_pre_transform_failure(self):
        self.check_transform_errors("pre_transform", use_scale=True)

    def test_scale_includes_nested_post_transform_failure(self):
        self.check_transform_errors("transform", use_scale=True)


if __name__ == "__main__":
    unittest.main()
