# Local login, PIN and session security

## PIN policy
- New owner bootstrap, new family accounts and PIN changes require 8–20 characters.
- Obvious/common values, repeated digits and ascending/descending sequences are rejected.
- Existing legacy credentials remain usable for migration compatibility until the owner changes them; the policy applies to all newly set credentials.
- PINs are salted PBKDF2-SHA256 hashes. Plaintext is never returned in user DTOs or written to the session ledger.

## Login throttling
- Failed attempts are keyed by a SHA-256 digest of the normalized account name; raw account names and PINs are not stored in the throttle ledger.
- Five failed attempts in the active window trigger a 30-second cooldown. Repeated lockouts escalate to 2 minutes, 5 minutes and a 15-minute cap.
- A successful login clears the current failure counter and progressive lockout level.
- Lockout state and a 90-day audit trail live in the private SQLite session database. Events contain only a hashed account key, outcome, timestamp, failure count and cooldown duration.
- The Studio remains loopback-only. This is a local defensive throttle, not a substitute for network perimeter controls.

## Local lockout recovery (owner-controlled)
If André is temporarily locked out, wait for the displayed cooldown first. If local recovery is required:
1. Stop the Studio application completely.
2. Open a terminal on the Studio computer under André's Windows account.
3. From the repository root, run: python -m scripts.reset_local_login_lockout --username "Andre"
4. Start the Studio and sign in normally.

The command clears only that account's login-throttle row. It does not delete users, change PINs, remove sessions, or touch project data. It requires local filesystem access to the private Studio directory. Do not copy the SQLite database to shared storage or send it through chat. If the private directory is configured outside the default location, set BARIBUDOS_PRIVATE_ROOT to that existing local directory for the command.

## Session lifecycle
- Opaque random bearer tokens are stored only as SHA-256 hashes.
- Sessions expire after 8 hours by default.
- Logout revokes one token; the owner/admin endpoint POST /api/users/{user_id}/sessions/revoke-all revokes all sessions for that account.
- PIN, account name, role or active-state changes increment the persisted credential version. Existing sessions are rejected immediately even if physical SQLite cleanup is temporarily unavailable.
- The API principal compares the session's credential version to the current user record on every authenticated request.

## Boundaries
This change does not implement Windows ACL verification or IPC/local-engine isolation. It does not authorize real family data or external publication.
