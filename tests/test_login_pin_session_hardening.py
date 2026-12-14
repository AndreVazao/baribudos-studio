from __future__ import annotations

import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from studio_core.api.routes import users
from studio_core.core.models import UserPinPatch
from studio_core.services.auth_credentials import hash_pin, validate_pin, verify_pin
from studio_core.services.auth_sessions import SessionManager


class Clock:
    def __init__(self):
        self.value = datetime(2026, 12, 14, 12, tzinfo=timezone.utc)

    def __call__(self):
        return self.value


class LoginPinSessionHardeningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Path(self.tmp.name) / "sessions.sqlite"
        self.clock = Clock()
        self.manager = SessionManager(self.store, clock=self.clock)
        self.user = {
            "id": "owner-1", "name": "Andre", "role": "owner",
            "pin": hash_pin("94720518"), "is_active": True,
            "credential_version": 0, "created_at": "t0", "updated_at": "t0",
        }

    def test_strong_pin_policy_accepts_random_pin_and_rejects_obvious_ones(self):
        self.assertEqual(validate_pin("94720518"), "94720518")
        for weak in ("12345678", "87654321", "00000000", "11111111", "password", "qwerty12", "1234", "ab123456cd", "abababab", "mypassword123"):
            with self.subTest(weak=weak):
                with self.assertRaises(ValueError):
                    validate_pin(weak)
        self.assertTrue(verify_pin("94720518", self.user["pin"]))

    def test_bootstrap_and_pin_change_reject_weak_pin(self):
        from studio_core.api.routes.users import OwnerBootstrapPayload
        with self.assertRaises(Exception):
            OwnerBootstrapPayload(bootstrap_token="x" * 32, name="Andre", pin="1234")
        with patch.dict("os.environ", {"BARIBUDOS_BOOTSTRAP_TOKEN": "b" * 32}):
            with self.assertRaises(HTTPException) as raised:
                users.bootstrap_owner(OwnerBootstrapPayload(
                    bootstrap_token="b" * 32, name="Andre", pin="12345678"
                ))
        self.assertEqual(raised.exception.status_code, 422)
        with self.assertRaises(Exception):
            UserPinPatch(pin="1234")
        with patch.object(users, "update_json_item") as update:
            with self.assertRaises(HTTPException) as raised:
                users.patch_user_pin("owner-1", UserPinPatch(pin="12345678"))
        self.assertEqual(raised.exception.status_code, 422)
        update.assert_not_called()

    def test_new_family_account_creation_rejects_weak_pin(self):
        from studio_core.core.models import UserCreate
        with patch.object(users, "append_json_item") as append:
            with self.assertRaises(HTTPException) as raised:
                users.create_user(UserCreate(name="Family", role="editor", pin="12345678"))
        self.assertEqual(raised.exception.status_code, 422)
        append.assert_not_called()

    def test_simulated_brute_force_triggers_progressive_lockout_and_audit(self):
        for _ in range(4):
            self.assertEqual(self.manager.record_login_failure("Andre"), 0)
        self.assertEqual(self.manager.record_login_failure("Andre"), 30)
        self.assertGreater(self.manager.check_login_lockout("andre"), 0)
        self.assertEqual(self.manager.record_login_failure("Andre"), 30)
        self.clock.value += timedelta(seconds=31)
        self.assertEqual(self.manager.check_login_lockout("Andre"), 0)
        for _ in range(4):
            self.assertEqual(self.manager.record_login_failure("Andre"), 0)
        self.assertEqual(self.manager.record_login_failure("Andre"), 120)
        with sqlite3.connect(self.store) as connection:
            outcomes = connection.execute(
                "SELECT outcome, COUNT(*) FROM login_audit GROUP BY outcome"
            ).fetchall()
        self.assertIn(("invalid", 10), outcomes)
        self.assertIn(("blocked", 1), outcomes)

    def test_successful_login_after_lockout_clears_state_and_issues_session(self):
        for _ in range(5):
            self.manager.record_login_failure("Andre")
        with patch.object(users, "_session_manager", return_value=self.manager), patch.object(
            users, "list_json_items", return_value=[dict(self.user)]
        ):
            with self.assertRaises(HTTPException) as locked:
                users.login(users.LoginPayload(name="Andre", pin="94720518"))
            self.assertEqual(locked.exception.status_code, 429)
            self.clock.value += timedelta(seconds=31)
            result = users.login(users.LoginPayload(name="Andre", pin="94720518"))
        self.assertEqual(result["user"]["id"], "owner-1")
        self.assertTrue(self.manager.resolve(result["session"]["token"]))
        self.assertEqual(self.manager.check_login_lockout("Andre"), 0)

    def test_session_expiration_and_individual_and_all_revocation(self):
        manager = SessionManager(self.store, ttl_seconds=60, clock=self.clock)
        first = manager.create("owner-1")["token"]
        second = manager.create("owner-1")["token"]
        other = manager.create("editor-1")["token"]
        self.assertTrue(manager.revoke(first))
        self.assertIsNone(manager.resolve(first))
        self.assertEqual(manager.revoke_user("owner-1"), 1)
        self.assertIsNone(manager.resolve(second))
        self.assertEqual(manager.resolve(other)["user_id"], "editor-1")
        expiring = manager.create("short-lived")["token"]
        self.clock.value += timedelta(seconds=61)
        self.assertIsNone(manager.resolve(expiring))

    def test_credential_version_invalidates_old_sessions(self):
        token = self.manager.create("owner-1", credential_version=0)["token"]
        changed = {**self.user, "credential_version": 1}
        from studio_core.services import auth_principal
        from fastapi.security import HTTPAuthorizationCredentials
        with patch.object(auth_principal, "_session_manager", return_value=self.manager), patch.object(
            auth_principal, "get_json_item", return_value=changed
        ):
            with self.assertRaises(HTTPException) as raised:
                auth_principal.get_current_principal(
                    HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)
                )
        self.assertEqual(raised.exception.status_code, 401)
        self.assertIsNone(self.manager.resolve(token))

    def test_pin_change_increments_credential_version_and_revokes_sessions(self):
        old = self.manager.create("owner-1", credential_version=0)["token"]
        updated = {**self.user, "credential_version": 1, "pin": hash_pin("68249175")}
        with patch.object(users, "update_json_item", return_value=updated), patch.object(
            users, "_session_manager", return_value=self.manager
        ):
            result = users.patch_user_pin("owner-1", UserPinPatch(pin="68249175"))
        self.assertEqual(result["user"]["id"], "owner-1")
        self.assertIsNone(self.manager.resolve(old))

    def test_account_role_change_increments_credential_version_and_revokes_sessions(self):
        old = self.manager.create("owner-1", credential_version=0)["token"]
        captured = {}
        def update(file, user_id, updater):
            changed = updater(dict(self.user))
            captured.update(changed)
            return changed
        from studio_core.core.models import UserPatch
        with patch.object(users, "update_json_item", side_effect=update), patch.object(
            users, "_session_manager", return_value=self.manager
        ):
            users.patch_user("owner-1", UserPatch(role="editor"))
        self.assertEqual(captured["credential_version"], 1)
        self.assertIsNone(self.manager.resolve(old))

    def test_owner_can_revoke_all_sessions_for_a_family_account(self):
        first = self.manager.create("owner-1")["token"]
        second = self.manager.create("owner-1")["token"]
        with patch.object(users, "list_json_items", return_value=[self.user]), patch.object(
            users, "_session_manager", return_value=self.manager
        ):
            result = users.revoke_all_user_sessions("owner-1")
        self.assertEqual(result["revoked_sessions"], 2)
        self.assertIsNone(self.manager.resolve(first))
        self.assertIsNone(self.manager.resolve(second))

    def test_successful_login_clears_previous_failure_progression(self):
        self.manager.record_login_failure("Andre")
        self.manager.record_login_success("Andre")
        self.assertEqual(self.manager.check_login_lockout("Andre"), 0)


    def test_unknown_account_uses_dummy_pbkdf2_verification(self):
        with patch.object(users, "_session_manager", return_value=self.manager), patch.object(
            users, "list_json_items", return_value=[]
        ), patch.object(users, "verify_pin", wraps=verify_pin) as verify:
            with self.assertRaises(HTTPException) as raised:
                users.login(users.LoginPayload(name="not-a-user", pin="wrong-pin"))
        self.assertEqual(raised.exception.status_code, 401)
        verify.assert_called_once_with("wrong-pin", users._DUMMY_PIN_HASH)

    def test_inactive_account_uses_dummy_pbkdf2_verification(self):
        inactive = {**self.user, "is_active": False}
        with patch.object(users, "_session_manager", return_value=self.manager), patch.object(
            users, "list_json_items", return_value=[inactive]
        ), patch.object(users, "verify_pin", wraps=verify_pin) as verify:
            with self.assertRaises(HTTPException) as raised:
                users.login(users.LoginPayload(name="Andre", pin="wrong-pin"))
        self.assertEqual(raised.exception.status_code, 401)
        verify.assert_called_once_with("wrong-pin", users._DUMMY_PIN_HASH)


if __name__ == "__main__":
    unittest.main()
