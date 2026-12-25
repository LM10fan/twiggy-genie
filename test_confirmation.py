import sqlite3
import unittest
from confirmation import consume, init_schema, issue, snapshot_digest

class PreviewTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        init_schema(self.db)
        self.digest = snapshot_digest({"cart": [["d1", 2]], "total": 25000})
        self.token = issue(self.db, "u1", self.digest, False, now=100)
        self.db.commit()

    def tearDown(self):
        self.db.close()

    def test_digest_is_canonical_and_changes_with_cart(self):
        self.assertEqual(self.digest, snapshot_digest({"total": 25000, "cart": [["d1", 2]]}))
        self.assertNotEqual(self.digest, snapshot_digest({"cart": [["d1", 3]], "total": 25000}))

    def test_one_time_and_token_not_stored_in_plaintext(self):
        self.assertNotEqual(self.db.execute("SELECT token_hash FROM previews").fetchone()[0], self.token)
        self.assertTrue(consume(self.db, "u1", self.token, self.digest, now=101))
        self.assertFalse(consume(self.db, "u1", self.token, self.digest, now=101))

    def test_owner_and_snapshot_binding(self):
        self.assertFalse(consume(self.db, "u2", self.token, self.digest, now=101))
        changed = snapshot_digest({"cart": [["d1", 3]], "total": 35000})
        self.assertFalse(consume(self.db, "u1", self.token, changed, now=101))
        self.assertTrue(consume(self.db, "u1", self.token, self.digest, now=101))

    def test_expiry_boundary(self):
        self.assertFalse(consume(self.db, "u1", self.token, self.digest, now=400))

    def test_extra_consent_must_be_explicit_boolean(self):
        token = issue(self.db, "u1", self.digest, True, now=100)
        self.assertFalse(consume(self.db, "u1", token, self.digest, now=101))
        self.assertFalse(consume(self.db, "u1", token, self.digest, extra_confirmed=1, now=101))
        self.assertTrue(consume(self.db, "u1", token, self.digest, extra_confirmed=True, now=101))

    def test_rollback_restores_token(self):
        self.assertTrue(consume(self.db, "u1", self.token, self.digest, now=101))
        self.db.rollback()
        self.assertTrue(consume(self.db, "u1", self.token, self.digest, now=102))

    def test_invalid_token_fails_closed(self):
        self.assertFalse(consume(self.db, "u1", chr(233), self.digest, now=101))
        self.assertFalse(consume(self.db, "u1", None, self.digest, now=101))

if __name__ == "__main__":
    unittest.main()
