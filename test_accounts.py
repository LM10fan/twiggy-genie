import sqlite3
import unittest
from unittest.mock import patch

import accounts

class Accounts(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        accounts.init_schema(self.db)

    def test_eval_users_are_fresh_and_tokens_are_hashed(self):
        a = accounts.create_eval_user(self.db, "veg", [" Peanuts "], "Delhi", 50000)
        b = accounts.create_eval_user(self.db, "veg", [], "Delhi", 50000)
        owner_a, profile = accounts.resolve_token(self.db, a)
        owner_b, _ = accounts.resolve_token(self.db, b)
        self.assertNotEqual(owner_a, owner_b)
        self.assertEqual(profile["allergens"], ["peanuts"])
        self.assertNotIn(a, [row[0] for row in self.db.execute("SELECT token_hash FROM sessions")])

    def test_registration_login_and_revocation(self):
        token = accounts.register(self.db, "Test@example.com", "long-enough-password", "jain", [], "Delhi", 10000, "Hostel")
        owner, profile = accounts.resolve_token(self.db, token)
        self.assertEqual(profile["address"], "Hostel")
        self.assertIsNone(accounts.login(self.db, "test@example.com", "wrong-password"))
        again = accounts.login(self.db, "TEST@example.com", "long-enough-password")
        self.assertEqual(accounts.resolve_token(self.db, again)[0], owner)
        accounts.revoke(self.db, token)
        self.assertIsNone(accounts.resolve_token(self.db, token))

    def test_expired_and_invalid_tokens_fail(self):
        with patch("accounts.time.time", return_value=100):
            token = accounts.create_eval_user(self.db, "nonveg", [], "Pune", 50000)
        with patch("accounts.time.time", return_value=100 + accounts.SESSION_SECONDS):
            self.assertIsNone(accounts.resolve_token(self.db, token))
        self.assertIsNone(accounts.resolve_token(self.db, "bad"))
        self.assertIsNone(accounts.resolve_token(self.db, "é"))

    def test_bad_profiles_are_rejected(self):
        self.assertRaises(ValueError, accounts.clean_profile, "unknown", [], "Delhi", 500)
        self.assertRaises(ValueError, accounts.clean_profile, "veg", "peanuts", "Delhi", 500)
        self.assertRaises(ValueError, accounts.clean_profile, "veg", [], "", 500)
        self.assertRaises(ValueError, accounts.clean_profile, "veg", [], "Delhi", -1)
        self.assertRaises(ValueError, accounts.clean_profile, "veg", [], "Delhi", True)
        