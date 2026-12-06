import json
import re
from pathlib import Path

import pytest

import meowth
from meowth import proposals, util
from meowth.config import Config
from meowth.dashboard import STATIC_DIR, STATIC_FILES
from meowth.discord_adapter import DiscordAdapter, describe

ROOT = Path(__file__).resolve().parents[2]
# In the released layout the three launchers live in the home folder; a copy is kept in home_template/.
SCRIPTS = ROOT if (ROOT / "start_meowth.bat").exists() else ROOT / "home_template"


def test_version_is_a_plain_semver_string():
    assert re.fullmatch(r"\d+\.\d+\.\d+", meowth.__version__)


def test_money_conversion_is_exact():
    assert util.to_micro(0.1) + util.to_micro(0.2) == util.to_micro(0.3) == 300_000
    assert util.from_micro(util.to_micro(1234.56)) == 1234.56 and util.money(-5) == "-$5.00"
    for bad in (float("nan"), float("inf"), "1", None, True):
        with pytest.raises(ValueError):
            util.to_micro(bad)


def test_env_flags(monkeypatch):
    monkeypatch.delenv("DRY_RUN", raising=False)
    monkeypatch.delenv("TRIUMVIRATE_SANDBOX", raising=False)
    assert not util.external_actions_blocked()
    monkeypatch.setenv("DRY_RUN", "0")
    assert not util.dry_run_env()
    monkeypatch.setenv("DRY_RUN", "1")
    assert util.dry_run_env() and util.external_actions_blocked()
    monkeypatch.delenv("DRY_RUN")
    monkeypatch.setenv("TRIUMVIRATE_SANDBOX", "1")
    assert util.external_actions_blocked()


def test_settings_prefer_the_environment_and_ignore_blanks(monkeypatch):
    monkeypatch.setenv("MEOWTH_DASHBOARD_PORT", "9001")
    assert util.setting("MEOWTH_DASHBOARD_PORT", {"MEOWTH_DASHBOARD_PORT": "9002"}) == "9001"
    monkeypatch.setenv("MEOWTH_DASHBOARD_PORT", "  ")
    assert util.setting("MEOWTH_DASHBOARD_PORT", {"MEOWTH_DASHBOARD_PORT": "9002"}) == "9002"
    assert util.setting("MEOWTH_UNSET_THING", {}) is None
    assert util.load_env_file(Path("/definitely/not/here")) == {}


def test_discord_adapter_is_off_without_a_token_and_never_sends_in_dry_run(tmp_path, ledger, approvals, monkeypatch):
    adapter = DiscordAdapter(tmp_path, None, 1, 2, approvals, ledger)
    assert adapter.enabled is False and "DISCORD_BOT_TOKEN" in adapter.disabled_reason
    adapter.start()  # does nothing
    with pytest.raises(RuntimeError):
        adapter.notify("hello")  # a message with nowhere to go is never dropped silently
    monkeypatch.setenv("DRY_RUN", "1")
    blocked = DiscordAdapter(tmp_path, "token-value", 1, 2, approvals, ledger)
    assert blocked.enabled is False and "DRY_RUN" in blocked.disabled_reason
    assert "token-value" not in blocked.disabled_reason
    monkeypatch.delenv("DRY_RUN")
    monkeypatch.delenv("TRIUMVIRATE_SANDBOX", raising=False)
    no_channel = DiscordAdapter(tmp_path, "token-value", None, 2, approvals, ledger)
    assert no_channel.enabled is False and "MEOWTH_DISCORD_CHANNEL_ID" in no_channel.disabled_reason
    text = describe({"order": {"side": "buy", "symbol": "SPY", "notional_usd": 100.0}, "expires_at": "soon"})
    assert "BUY" in text and "$100.00" in text and "SPY" in text


def test_proposal_is_a_file_and_never_touches_config(tmp_path, ledger):
    cfg = Config()
    for day in range(1, 131):
        month, dom = divmod(day - 1, 28)
        ledger.record_snapshot(f"2026-{month + 1:02d}-{dom + 1:02d}", 270.0, 0.0, 300.0)
    path = proposals.review_against_benchmark(tmp_path / "proposals", ledger, cfg, month="2026-06")
    assert path is not None and path.parent == tmp_path / "proposals"
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["status"] == "proposed" and payload["suggested_config_changes"] == {"core_symbol": "SPY", "core_weight": 0.25}
    assert proposals.review_against_benchmark(tmp_path / "proposals", ledger, cfg, month="2026-06") is None  # one a month
    assert cfg == Config() and list(tmp_path.glob("*.toml")) == []


def test_no_proposal_without_enough_history_or_a_real_gap(tmp_path, ledger):
    ledger.record_snapshot("2026-01-01", 100.0, 0.0, 300.0)
    folder = tmp_path / "proposals"
    assert proposals.review_against_benchmark(folder, ledger, Config(), month="2026-01") is None
    assert not folder.exists() or list(folder.iterdir()) == []


def test_dashboard_page_has_every_required_part_and_loads_nothing_remote():
    page = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    for needed in ("Lifetime income", "Funds available", "Money at work", "Equity", "mode-badge", "positions-table",
                   "approvals-list", "activity-kind", "summary-form", "chart-equity", "chart-income", "chart-benchmark",
                   "stop-button", "resume-button", "liquidate-all"):
        assert needed in page
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    for needed in ("Approve", "Deny", "Liquidate", "/api/liquidate/confirm", "sessionStorage", "PRACTICE", "LIVE"):
        assert needed in script
    assert "innerHTML" not in script and "eval(" not in script and "document.write" not in script
    for name in STATIC_FILES:
        text = (STATIC_DIR / name).read_text(encoding="utf-8")
        if not name.startswith("vendor/"):
            assert not re.search(r"https?://|//[a-z0-9.-]+\.[a-z]{2,}/", text), name
    assert not re.search(r"""(src|href)\s*=\s*["'](https?:)?//""", page)


def test_windows_scripts_use_crlf_and_the_venv_python():
    for name in ("start_meowth.bat", "restart_meowth.bat", "open_dashboard.bat"):
        raw = (SCRIPTS / name).read_bytes()
        assert b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b""), name
    for name in ("start_meowth.bat", "open_dashboard.bat"):
        assert rb".venv\Scripts\python.exe" in (SCRIPTS / name).read_bytes()
    assert b"-m meowth run --home" in (SCRIPTS / "start_meowth.bat").read_bytes()


def test_env_example_lists_every_variable_the_code_reads():
    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    names = set()
    for source in (ROOT / "meowth").glob("*.py"):
        names |= set(re.findall(r"""["']((?:MEOWTH|DISCORD|TRIUMVIRATE)_[A-Z_]+|DRY_RUN)["']""", source.read_text(encoding="utf-8")))
    assert names and all(f"{name}=" in example for name in names), sorted(names)
    assert not re.search(r"^[A-Z_]+=\S", example, flags=re.MULTILINE)  # never real values


def test_windows_scripts_find_a_sibling_code_folder_and_keep_the_window_open():
    start = (SCRIPTS / "start_meowth.bat").read_text(encoding="ascii")
    restart = (SCRIPTS / "restart_meowth.bat").read_text(encoding="ascii")
    opener = (SCRIPTS / "open_dashboard.bat").read_text(encoding="ascii")
    for script in (start, opener):
        assert r'"%HOME_DIR%\..\%CURRENT_NAME%\meowth\__main__.py"' in script   # code folder next to the home folder
        assert r'"%HOME_DIR%\%CURRENT_NAME%\meowth\__main__.py"' in script      # or inside it
        assert script.index(r"%CODE_DIR%\.venv\Scripts\python.exe") < script.index(r"%HOME_DIR%\.venv\Scripts\python.exe")
        assert "pause" in script
    assert "logs\\meowth.log" in start and start.count("pause") >= 2
    # restart: when the old process has not stopped, no second copy is started and the request stays
    still_running = restart[restart.index(":still_running"):restart.index(":start_again")]
    assert 'call "%HOME_DIR%\\start_meowth.bat"' not in still_running and "pause" in still_running
    assert "double-click restart_meowth.bat again" in still_running  # the dead end names the next step
    assert "taskkill" not in restart.lower() and "del " not in restart
    # G7: a process file left by a crash does not block a restart: Python tells dead from live by the home lock
    asks = restart.index('-m meowth running --home "%HOME_DIR%"')
    assert asks < restart.index("echo stop>") and "if errorlevel 1 goto start_again" in restart[asks:restart.index("echo stop>")]
    after_wait = restart[restart.index(":check_again"):restart.index(":still_running")]
    assert "-m meowth running" in after_wait and "goto start_again" in after_wait
    for line in ("double-click open_dashboard.bat", "double-click start_meowth.bat again"):
        assert line in start


def test_readme_has_the_first_live_run_checklist_and_the_owner_commands():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    section = readme[readme.index("## First live run: shake-down checklist"):readme.index("## Tests")]
    assert "supervised first run" in section
    for item in ("order id", "same reference", "cumulative_quantity", "order_checks", "buying power", "Reconnecting"):
        assert item in section, item
    for seen in ("rejected", "stays open", "needs attention"):
        assert seen in section, seen
    for command in ("-m meowth orders", "-m meowth settle", "good until the close of the next trading window",
                    "Check the Robinhood app first", "Add `--yes` only after reading the preview", "--force", "--undo"):
        assert command in readme, command
    assert "--cancelled --yes" not in readme and not re.search(r"--price \S+ --yes", readme)  # no suggested command carries --yes
    script = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert "Meowth is still checking this order." in script and "Check the Robinhood app first, then run ONE of:" in script
