from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

from fastapi import HTTPException

from studio_core.api.routes import users
from studio_core.services.auth_credentials import hash_pin


class LoginDummyHashTests(unittest.TestCase):
    def _manager(self):
        manager = Mock()
        manager.check_login_lockout.return_value = 0
        manager.record_login_failure.return_value = 0
        return manager

    def test_unknown_account_executes_dummy_pbkdf2_verification(self):
        manager = self._manager()
        with patch.object(users, "_session_manager", return_value=manager), patch.object(
            users, "list_json_items", return_value=[]
        ), patch.object(users, "verify_pin", wraps=users.verify_pin) as verify:
            with self.assertRaises(HTTPException) as raised:
                users.login(users.LoginPayload(name="not-a-real-account", pin="wrong-pin"))
        self.assertEqual(raised.exception.status_code, 401)
        verify.assert_called_once_with("wrong-pin", users._DUMMY_PIN_HASH)
        manager.create.assert_not_called()

    def test_existing_hashed_account_uses_one_real_pbkdf2_verification(self):
        manager = self._manager()
        record = {
            "id": "owner-1",
            "name": "Andre",
            "role": "owner",
            "is_active": True,
            "pin": hash_pin("94720518"),
        }
        with patch.object(users, "_session_manager", return_value=manager), patch.object(
            users, "list_json_items", return_value=[record]
        ), patch.object(users, "verify_pin", wraps=users.verify_pin) as verify:
            with self.assertRaises(HTTPException) as raised:
                users.login(users.LoginPayload(name="Andre", pin="wrong-pin"))
        self.assertEqual(raised.exception.status_code, 401)
        verify.assert_called_once_with("wrong-pin", record["pin"])
        manager.create.assert_not_called()


if __name__ == "__main__":
    unittest.main()
