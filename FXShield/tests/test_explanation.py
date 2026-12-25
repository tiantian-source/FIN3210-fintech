"""Offline checks for the response renderer extracted from the Qwen integration."""

import unittest
from explanation import Explanation


class ExplanationTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.renderer = Explanation(
            {"amount": {"value": "1234.50", "unit": "CNY"}}, self.events.append
        )

    def test_split_metric_reference(self):
        self.renderer.chunk("Profit: {{amo")
        self.assertFalse(self.events)
        self.renderer.chunk("unt}}\n")
        self.assertEqual(self.events, [{"type": "text", "text": "Profit: 1,234.5 CNY\n"}])

    def test_unknown_field(self):
        self.renderer.accept("Profit: {{unknown}}.")
        self.assertTrue(self.renderer.rejected)
        self.assertFalse(self.events)

    def test_literal_number(self):
        self.renderer.accept("Profit: 1234 CNY.")
        self.assertTrue(self.renderer.rejected)
        self.assertFalse(self.events)
