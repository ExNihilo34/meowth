# Meowth 1.3.1 - what changed

Built 2026-11-19 in a Claude chat at the owner's request ("meowth has been signed into robinhood. go on all open
problems"): the sign-in had in fact been refused, and this version fixes why.

## The fix (Robinhood connection only; trading, chat and the window are untouched)
- **Cause.** After you sign in, Robinhood sends your browser back to Meowth with three values: a code, a state and
  `iss` (who answered, RFC 9207). Meowth's local callback kept the first two and dropped `iss`. The connector
  library (`mcp` 2.3) checks `iss` and refused every sign-in with "Authorization response missing iss parameter".
  The check only showed "ExceptionGroup", which hid the reason.
- **Change.** `meowth/mcp_client.py`: the callback now hands `iss` on (`callback_fields`, `_wait_for_callback`,
  `AuthorizationCodeResult(code, state, iss)`), and a failed connection reports its innermost error
  (`root_cause`), with long unbroken values cut out so no token can appear in a message.
- **Tests.** `tests/unit/test_v131_sign_in.py` (5 tests): the callback against a real local socket, a refused
  sign-in, the error text, and that long values are hidden. No test contacts Robinhood.

## Files
- `meowth/mcp_client.py`, `meowth/__init__.py` (version), `home_template/CURRENT`, `README.md`, `USER_GUIDE.txt`
  (version lines), `tests/unit/test_v131_sign_in.py` (new), this file, `docs/RELEASE_MANIFEST.json`.

## After deploying
Double-click `C:\AI Agent\Guides\_claude_meowth_connect_robinhood.bat` once. Sign in in the browser if asked.
The line "broker connection" should then read `[ok]`. Live trading still needs the steps in USER_GUIDE.txt
section 7 (LIVE_OK file, mode = "live"); this version turns none of them on.
