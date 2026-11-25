import unittest
from fastapi import HTTPException
from app.routers.auth import normalize_us_phone


class NormalizePhoneTest(unittest.TestCase):
    def test_formats(self):
        for raw in ["(714) 555-1234", "714.555.1234", "+1 714 555 1234", "17145551234"]:
            self.assertEqual(normalize_us_phone(raw), "+17145551234")

    def test_rejects(self):
        for raw in ["555-1234", "(014) 555-1234", "+44 20 7946 0958", "abc"]:
            with self.assertRaises(HTTPException):
                normalize_us_phone(raw)


if __name__ == "__main__":
    unittest.main()
