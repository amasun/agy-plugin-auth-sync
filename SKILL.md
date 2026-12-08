---
name: agy-plugin-auth-sync
description: Keep Google Antigravity (agy) plugin sign-ins (Figma, Vercel, Cloudflare, invideo, Google Drive and any later plugin) working across Google account switches on macOS and Windows. Use when Antigravity plugins show "Setup required" / "Sign in required" after switching accounts, to install or remove the automatic sync, or to diagnose it.
---

# agy-plugin-auth-sync

Antigravity keeps plugin credentials per Google account (`<scope>/<key>` in the macOS
Keychain service `antigravity.plugins`, or Windows generic credentials
`antigravity.plugins:<scope>/<key>`). The scope comes from `credential-user-scope` and
changes on every account switch, so plugins need sign-in again. This skill's script
copies the newest credential of each plugin into the current scope. Background:
`README.md`.

Script: `scripts/agy_plugin_auth_sync.py` (Python 3.8+, stdlib only). On Windows use
`py` or `python` in place of `python3`.

## Diagnose first

```bash
python3 scripts/agy_plugin_auth_sync.py status
```

- `ok` = current account already has the newest sign-in for that plugin.
- `copy … <- u…` = a newer sign-in exists under another account.
- No line for a plugin = it was never signed in under any account: sign in once in Antigravity.
- `no credential-user-scope` = Antigravity not signed in, or the file lives elsewhere; pass `--scope-file`.

Then read the log: macOS `~/Library/Logs/agy-plugin-auth-sync.log`, Windows
`%LOCALAPPDATA%\agy-plugin-auth-sync\sync.log`. `FAILED` lines name the plugin and error.

## Act

| Goal | Command |
|---|---|
| Copy now | `python3 scripts/agy_plugin_auth_sync.py sync` |
| Sync on every switch from now on | `python3 scripts/agy_plugin_auth_sync.py install` |
| Remove the automatic sync | `python3 scripts/agy_plugin_auth_sync.py uninstall` |

Ask the user before `install` or `uninstall`: they add or remove a login item.
After `sync`, tell the user to restart Antigravity or reload plugins.

## Rules

- Never print, log or paste credential values. Only the script reads them.
- On macOS, `sync` may raise a Keychain password prompt. The user must answer it
  ("Always Allow"); never try to approve it or work around it.
- Do not edit `antigravity.plugins` entries by hand, and do not touch other Keychain or
  Credential Manager entries.
- Tell the user that all accounts end up sharing one identity per plugin (e.g. one Google
  Drive account).
- If entries no longer match `<scope>/<key>`, Antigravity changed its storage: report
  that instead of guessing a fix.
