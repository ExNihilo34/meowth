"""Command line: python -m meowth <command> --home <folder>

Commands: status, rebalance, run, liquidate, orders, settle, doctor, open, reply-words. Every command needs the home folder,
given with --home or the MEOWTH_HOME environment variable; Meowth never guesses it.
"""

from __future__ import annotations

import argparse
import hashlib
import logging
import os
import socket
import sqlite3
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from typing import Any

from . import __version__, cli as reply_cli, scheduler
from .app import (
    HISTORY_MONTHS,
    NOT_CONNECTING,
    HomePaths,
    Runtime,
    _consecutive,
    build_runtime,
    dashboard_port,
    ensure_home,
    open_connection,
    previous_month,
    setup_logging,
)
from .broker import RobinhoodBroker
from .config import Config, load_config, unreachable_settings
from .data import BUNDLED_CSV, PriceBook
from .dashboard import STATIC_DIR, STATIC_FILES
from .engine import BENCHMARK_SYMBOL
from .ledger import Ledger
from .persona import money as persona_money
from .strategy import CASH
from .util import (
    atomic_write_json, external_actions_blocked, load_env_file, money, parse_ts, read_json, read_text_with_retry, setting, utc_now,
)

log = logging.getLogger(__name__)

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
ROUNDTABLE_REVISION_2 = "aa0bd1901ef8eebefba16c0db9cd632d64ad7516f218c72249c48f81880aa5a3"


def _say(text: str = "") -> None:
    """Print for people; characters the console cannot show are replaced, never fatal."""
    try:
        print(text)
    except UnicodeEncodeError:
        print(text.encode("ascii", "replace").decode("ascii"))


def _order_line(item: dict) -> str:
    amount = money(float(item.get("notional_usd") or 0.0))
    tag = "DRY RUN " if item.get("dry_run") or item.get("status") == "dry_run" else ""
    reason = f"  ({item['reason']})" if item.get("reason") else ""
    return f"  {tag}{item['side']:<4} {item['symbol']:<5} {amount:>12}  {item['status']}{reason}"


def _local(moment: Any) -> str:
    """A moment in this PC's own time, for people."""
    return moment.astimezone().strftime("%a %d %b %H:%M") + " (this PC's time)"


def _mode_line(runtime: Runtime, status: dict) -> str:
    if status.get("live_paused") and runtime.mode_reason == NOT_CONNECTING:
        return "live (this command shows the saved books and does not contact Robinhood)"
    if status.get("live_paused"):
        return f"live, PAUSED  ({status.get('mode_reason')})"
    if runtime.paused:
        return f"practice  (NOT TRADING: {runtime.engine.trading_paused_reason})"
    return str(status["mode"])


def _dry_run_everywhere() -> None:
    """--dry-run switches the process-wide flag on, so every adapter refuses real actions too."""
    os.environ["DRY_RUN"] = "1"


# --------------------------------------------------------------------------- commands


def cmd_status(args: argparse.Namespace) -> int:
    runtime = build_runtime(args.home, dry_run=False, connect=False)
    try:
        status = runtime.engine.status()
        pending = len(status["pending_approvals"])
        mode = "live" if runtime.books == "live" else "practice"
        _say(f"Meowth {__version__}  -  home: {Path(args.home).resolve()}")
        _say(f"Mode:              {_mode_line(runtime, status)}")
        _say(f"Cash:              {money(status['cash_usd'])}  (funds available)")
        _say(f"Invested:          {money(status['invested_usd'])}  (money at work)")
        _say(f"Equity:            {money(status['equity_usd'])}")
        _say(f"Lifetime income:   {money(status['lifetime_income_usd'])}  (realized profit and loss plus dividends)")
        _say(f"Pending approvals: {pending}")
        _say(f"Open orders:       {len(status['open_orders'])}")
        _say(f"Stopped:           {'yes (STOP file present: no new buys)' if status['stopped'] else 'no'}")
        _say(f"Pot cap:           {money(status['pot_cap_usd'])}")
        _say(f"Index core:        {status['core_weight'] * 100:.0f}% in {status['core_symbol']}")
        _say(f"Prices:            {status['prices_info']['note']}")
        if status["needs_attention"]:
            _say("NEEDS ATTENTION (no new buys): " + "; ".join(status["attention"]))
        for note in status["config_warnings"]:
            _say(f"Settings note:     {note}")
        for symbol, held in status["positions"].items():
            price = status["prices"].get(symbol, 0.0)
            _say(f"  position {symbol:<5} {held['quantity']:.6f} shares, worth {money(held['quantity'] * price)}"
                 f" (cost {money(held['cost_basis_usd'])})")
        for order in status["open_orders"]:
            _say(f"  open order {order['side']} {order['symbol']} about {money(float(order['notional_usd'] or 0))}"
                 f" since {str(order['since'])[:10]} ({order['state']})")
        _say(
            f"mode={mode} cash={status['cash_usd']:.2f} invested={status['invested_usd']:.2f} "
            f"equity={status['equity_usd']:.2f} lifetime_income={status['lifetime_income_usd']:.2f} "
            f"pending_approvals={pending}"
        )
        return EXIT_OK
    finally:
        runtime.close()


def _print_results(answer: dict, dry: bool) -> None:
    results = answer.get("results") or []
    if results:
        _say("Intended orders:" if dry else "Orders:")
        for item in results:
            _say(_order_line(item))
        waiting = sum(1 for item in results if item["status"] == "pending_approval")
        if waiting:
            _say(f"{waiting} order(s) wait for your approval on the dashboard or in Discord.")
            _say(f"A yes given now is good until {_local(scheduler.approval_good_until(utc_now()))}; after that Meowth asks again.")
            _say("Approved orders are sent by the running Meowth (start_meowth.bat) in the next trading window.")
    if answer.get("message"):
        _say(answer["message"])


def _trade(args: argparse.Namespace, command: str, symbol: str | None = None, **details: Any) -> int:
    """Carry out an owner command: here when no Meowth is running, else through the running one."""
    from . import runner

    paths = ensure_home(args.home)
    lock = runner.HomeLock(paths.lock)
    if not lock.acquire():
        _say("Meowth is running for this home folder, so the request is handed to it (one trading process at a time).")
        answer = runner.hand_over(paths, command, symbol, **details)
        if answer is None:
            _say("The running Meowth did not answer in time. Nothing was requested; look at the dashboard and try again.")
            return EXIT_ERROR
        _print_results(answer, dry=False)
        if command == "rebalance" and not answer.get("results") and not answer.get("message"):
            _say("No orders: the holdings already match the targets.")
        return EXIT_OK if answer.get("ok") else EXIT_ERROR
    try:
        runtime = build_runtime(paths.home, dry_run=False, connect=command != "settle")
        try:
            if command == "rebalance":
                _say(f"Meowth {__version__} rebalance in {runtime.mode} mode")
                for note in unreachable_settings(runtime.cfg):
                    _say(f"Settings note: {note}")
                if not runtime.paused:
                    _say(runtime.history.info()["note"])
            answer = runner.carry_out(runtime, command, symbol, **details)
            _print_results(answer, dry=False)
            if not answer["results"] and not answer["message"]:
                _say(
                    "No orders: the holdings already match the targets (or prices could not be read; see the activity log)."
                    if command == "rebalance" else
                    "Nothing to sell" + (f": {symbol} is not held." if symbol else ": no positions are held.")
                )
            return EXIT_OK if answer["ok"] else EXIT_ERROR
        finally:
            runtime.close()
    finally:
        lock.release()


def _plan_lines(plan: dict) -> list[str]:
    """1.9.9: the plan preview as plain lines: sells, then buys, each with its dollars and its reason."""
    lines: list[str] = []
    pot = plan.get("pot_usd")
    if isinstance(pot, (int, float)):
        lines.append(f"Pot for this rebalance: {money(pot)}")
    targets = plan.get("targets") or {}
    if targets:
        lines.append("Targets this month: " + ", ".join(
            f"{symbol} {weight * 100:.1f}%" for symbol, weight in sorted(targets.items(), key=lambda kv: (kv[0] == CASH, kv[0]))
        ))
    orders = plan.get("orders") or []
    for side, title in (("sell", "Would SELL"), ("buy", "Would BUY")):
        chosen = [o for o in orders if o.get("side") == side]
        if not chosen:
            continue
        lines.append(f"{title} ({len(chosen)}):")
        for o in chosen:
            approval = "  [waits for your Approve]" if o.get("needs_approval") else ""
            what = "all shares" if side == "sell" and o.get("quantity") else money(o.get("notional_usd", 0.0))
            lines.append(
                f"  {o['symbol']:<6} {what:>12}  (now {money(o.get('current_usd', 0.0))}, target "
                f"{money(o.get('target_usd', 0.0))})  - {o.get('why', '')}{approval}"
            )
    if not orders:
        lines.append("No orders: the holdings already match this month's targets.")
    for note in plan.get("notes") or []:
        lines.append(f"Note: {note}")
    return lines


def _plan_from_running(paths: Any) -> int | None:
    """1.9.9: ask the running Meowth for its plan. None when no Meowth is running (the offline dry run then runs)."""
    from . import runner

    lock = runner.HomeLock(paths.lock)
    if lock.acquire():
        lock.release()
        return None
    _say("Meowth is running, so it is asked for its plan (real prices, the real pot). NOTHING is traded.")
    answer = runner.hand_over(paths, "plan", None)
    if answer is None:
        _say("The running Meowth did not answer in time. Nothing was requested; try again in a minute.")
        return EXIT_ERROR
    plan = answer.get("plan")
    if isinstance(plan, dict) and plan.get("ok"):
        _say(f"Meowth {__version__} - PLAN ONLY, nothing is traded. This is what 'Rebalance now' would do right now:")
        for line in _plan_lines(plan):
            _say(line)
        return EXIT_OK
    _say(answer.get("message") or "No plan could be made right now.")
    return EXIT_ERROR


def cmd_rebalance(args: argparse.Namespace) -> int:
    from . import runner

    paths = ensure_home(args.home)
    setup_logging(paths, console=False, filename="cli.log")
    if not args.dry_run:
        return _trade(args, "rebalance")
    shown = _plan_from_running(paths)  # 1.9.9: the running Meowth's own plan, with real prices; nothing is sent
    if shown is not None:
        return shown
    _dry_run_everywhere()
    runtime = build_runtime(paths.home, dry_run=True, connect=False)
    try:
        engine = runtime.engine
        try:
            weights = engine.target_weights()
        except Exception as exc:
            runtime.ledger.log("error", f"Rebalance skipped, no order placed: prices or targets could not be read ({exc})", {"dry_run": True})
            _say(f"No orders: prices could not be read ({exc}).")
            if runtime.cfg.mode == "live":
                _say("Meowth is not running, so this plan has no Robinhood connection. Start Meowth and press Plan again "
                     "to see the real plan.")
            return EXIT_OK
        books = "live" if runtime.books == "live" else "practice"
        _say(f"Meowth {__version__} rebalance on the {books} books - DRY RUN, nothing is traded")
        _say(runtime.history.info()["note"])
        for note in unreachable_settings(runtime.cfg):
            _say(f"Settings note: {note}")
        _say("Targets this month: " + ", ".join(
            f"{symbol} {weight * 100:.1f}%" for symbol, weight in sorted(weights.items(), key=lambda kv: (kv[0] == CASH, kv[0]))
        ))
        started = time.monotonic()
        results = engine.rebalance()
        runner.record_rebalance_runtime(runtime.paths, time.monotonic() - started)
        if not results:
            _say("No orders: the holdings already match the targets (or prices could not be read; see the activity log).")
        _print_results({"results": results}, dry=True)
        return EXIT_OK
    finally:
        runtime.close()


def cmd_run(args: argparse.Namespace) -> int:
    from . import runner

    if args.dry_run:
        _dry_run_everywhere()
    try:
        reply_cli.install_reply_word_log()
    except Exception as exc:  # measuring is optional; trading and the heartbeat must start anyway
        log.warning("Reply length logging is off: %s", exc)
    return runner.run(Path(args.home), dry_run=args.dry_run, port=args.port)


def cmd_reply_words(args: argparse.Namespace) -> int:
    """Average words per Meowth reply after the first one in each conversation, read from logs/meowth.log."""
    paths = HomePaths(Path(args.home).resolve())
    stats = reply_cli.reply_word_stats(paths.logs)
    if stats["later_replies"] == 0:
        _say(f"No later replies logged yet ({stats['first_replies']} first replies seen in {paths.logs}).")
        return EXIT_OK
    _say(f"Later replies: {stats['later_replies']}  words: {stats['later_words']}  "
         f"average words per reply after the first: {stats['average']:.1f}")
    if not args.no_record:
        reply_cli.append_fleet_metric(paths, reply_cli.REPLY_WORDS_METRIC, round(stats["average"], 2))
        _say(f"Recorded {reply_cli.REPLY_WORDS_METRIC} in logs/fleet_metrics.jsonl.")
    return EXIT_OK


def cmd_liquidate(args: argparse.Namespace) -> int:
    paths = ensure_home(args.home)
    setup_logging(paths, console=False, filename="cli.log")
    symbol = args.symbol.strip().upper() if args.symbol else None
    if args.yes:
        return _trade(args, "liquidate", symbol)
    runtime = build_runtime(paths.home, dry_run=True, connect=False)
    try:
        status = runtime.engine.status()
        held = {name: item for name, item in status["positions"].items() if symbol is None or name == symbol}
        if not held:
            _say("Nothing to sell" + (f": {symbol} is not held." if symbol else ": no positions are held."))
        else:
            _say(f"Would sell ({'live' if runtime.books == 'live' else 'practice'} books):")
            for name, item in held.items():
                _say(f"  {name:<5} {item['quantity']:.6f} shares, about {money(item['quantity'] * status['prices'].get(name, 0.0))}")
        _say("Nothing was sold. Add --yes to sell.")
        return EXIT_OK
    finally:
        runtime.close()


def cmd_orders(args: argparse.Namespace) -> int:
    """List every open order in the saved books (reads only; does not contact Robinhood)."""
    runtime = build_runtime(args.home, dry_run=False, connect=False)
    try:
        ids = {entry["ref_id"]: entry["data"].get("order_id") for entry in runtime.ledger.open_orders()}
        orders = runtime.engine.open_orders()
        if not orders:
            _say("No open orders in the saved books.")
            return EXIT_OK
        _say(f"Open orders in the saved {'live' if runtime.books == 'live' else 'practice'} books (oldest first):")
        for order in orders:
            _say(
                f"  ref {order['ref_id'][:8]}  {order['symbol']}  {order['side']}  about {money(float(order['notional_usd'] or 0))}  "
                f"state: {order['state']}  first sent: {_local(parse_ts(order['since']))}  "
                f"order id: {ids.get(order['ref_id']) or 'none yet'}"
            )
            _say(f"      {order['waiting_for']}")
            if order["stuck"]:
                _say("      Meowth has stopped trying to resolve this order. Check the Robinhood app first, then run ONE of:")
                for part in order["settle_command"].replace(". Each prints", ".\nEach prints").replace("   OR   ", "\n").split("\n"):
                    _say(f"        {part}")
            elif order["still_checking"]:
                _say("      Meowth is still checking this order.")
        return EXIT_OK
    finally:
        runtime.close()


def cmd_settle(args: argparse.Namespace) -> int:
    """The owner states what Robinhood shows for one open order; without --yes nothing is recorded."""
    paths = ensure_home(args.home)
    setup_logging(paths, console=False, filename="cli.log")
    if args.filled + args.cancelled + args.undo != 1:
        _say("Say what Robinhood shows for this order: add --cancelled, or --filled --quantity Q --price P. "
             "To take a settlement back, add --undo.")
        return EXIT_USAGE
    return _trade(
        args, "settle", None, ref=args.ref.strip().lower(), filled=args.filled, quantity=args.quantity,
        price=args.price, fee_usd=args.fee, confirm=args.yes, force=args.force, undo=args.undo,
    )


def cmd_running(args: argparse.Namespace) -> int:
    """For restart_meowth.bat: exit code 0 when a Meowth holds this home folder, 1 when none does.

    When none does, a process-id file left behind by a crash or a closed window is removed.
    """
    from . import runner

    paths = HomePaths(Path(args.home).resolve())
    lock = runner.HomeLock(paths.lock)
    if lock.acquire():
        try:
            paths.pid.unlink(missing_ok=True)
        except OSError:
            pass
        finally:
            lock.release()
        _say("No Meowth is running for this home folder.")
        return EXIT_ERROR
    beat = read_json(paths.health)
    try:
        age = (utc_now() - parse_ts(beat["ts"])).total_seconds()
    except (TypeError, KeyError, ValueError):
        age = None
    if age is None or age > 180:
        _say("A Meowth process holds this home folder but has not reported for over 3 minutes: it is stuck.")
        _say("End it (close its window, or end python.exe in Task Manager), then double-click restart_meowth.bat again.")
    else:
        _say("Meowth is running for this home folder.")
    return EXIT_OK


def _meowth_running(paths: HomePaths) -> bool:
    """True when a Meowth process holds this home folder's lock (the test of "alive", as in `running`)."""
    from . import runner

    if not paths.lock.is_file():
        return False  # a running Meowth always has its lock file
    lock = runner.HomeLock(paths.lock)
    if lock.acquire():
        lock.release()
        return False
    return True


def cmd_open(args: argparse.Namespace) -> int:
    paths = HomePaths(Path(args.home).resolve())
    if not _meowth_running(paths):
        for leftover in (paths.dashboard_info, paths.dashboard_token):  # left by a crash or a closed window
            try:
                leftover.unlink(missing_ok=True)
            except OSError as exc:
                log.warning("Could not remove %s: %s", leftover.name, exc)
        _say("Meowth is not running for this home folder. Start it first (start_meowth.bat).")
        return EXIT_ERROR
    info = read_json(paths.dashboard_info)
    try:
        token = read_text_with_retry(paths.dashboard_token).strip()
    except OSError:
        token = ""
    if not isinstance(info, dict) or not isinstance(info.get("port"), int) or not token:
        _say("Meowth is not running for this home folder. Start it first (start_meowth.bat).")
        return EXIT_ERROR
    plain = f"http://127.0.0.1:{info['port']}/"
    link = f"{plain}#token={token}"
    _say(f"Dashboard: {plain}")
    if args.show_link:
        _say("Link with this session's access key (do not share it):")
        _say(link)
    if not args.no_browser:
        try:
            opened = webbrowser.open(link)
        except Exception:
            opened = False
        if not opened:
            _say("The browser could not be opened. Run this command again with --show-link and paste the link yourself.")
    elif not args.show_link:
        _say("The page needs its access key. Use --show-link to print the full link.")
    return EXIT_OK


def cmd_window(args: argparse.Namespace) -> int:
    """1.3.0: the desktop window. It only talks to the running Meowth; closing it changes nothing."""
    home = Path(args.home).resolve()
    if not home.is_dir():
        _say(f"The home folder {home} was not found.")
        return EXIT_ERROR
    page = getattr(args, "page", None)
    if not getattr(args, "classic", False):
        try:
            from .desk.app import main as open_desk
        except ImportError as exc:  # PySide6 is not in this Python: the first window needs nothing extra
            log.warning("The new window cannot open here (%s); opening the classic one", exc)
        else:
            try:
                return open_desk(home, page)
            except Exception:  # noqa: BLE001 - whatever is wrong with it, the owner still gets a window
                log.exception("The new window failed; opening the classic one")
    from . import window

    return window.main(home, page)


def _start_detached(script: Path, home: Path) -> None:
    """Start start_meowth.bat in its own minimised console window (the watchdog's only action)."""
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
    subprocess.Popen(["cmd.exe", "/c", "start", "Meowth", "/min", "cmd.exe", "/c", str(script)],  # noqa: S603
                     cwd=str(home), creationflags=flags, close_fds=True)


def cmd_watchdog(args: argparse.Namespace) -> int:
    """1.4.0: check once and exit. Starts Meowth when it is not running and was not stopped on purpose.

    Never starts a second copy (the home lock decides). A Meowth that runs but whose heartbeat is old
    (a hung loop) is reported, not killed. A halt does not keep Meowth down: a halted Meowth is started
    like any other and stays halted, because the HALT file is still there.
    """
    from . import runner

    paths = HomePaths(Path(args.home).resolve())
    log_file = paths.logs / "watchdog.log"

    def note(text: str) -> None:
        try:
            paths.logs.mkdir(parents=True, exist_ok=True)
            last = ""
            if log_file.is_file():
                lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines()
                last = lines[-1].split("  ", 1)[-1] if lines else ""
            if last != text:  # the same finding every few minutes is written once
                with log_file.open("a", encoding="utf-8") as handle:
                    handle.write(f"{utc_now().isoformat(timespec='seconds')}  {text}\n")
        except OSError as exc:
            log.warning("watchdog.log could not be written: %s", exc)
        _say(text)

    age: float | None = None
    beat = read_json(paths.health)
    if isinstance(beat, dict):
        try:
            age = (utc_now() - parse_ts(beat.get("ts") or beat.get("timestamp"))).total_seconds()
        except (TypeError, ValueError):
            age = None
    if _meowth_running(paths):
        if age is None or age > runner.WATCHDOG_STALE_SECONDS:
            minutes = "unknown" if age is None else f"{int(age // 60)} minutes"
            note(f"Meowth is running but its heartbeat is {minutes} old: it looks stuck. It was NOT restarted "
                 "(a second copy is never started). Close its window, then double-click restart_meowth.bat.")
            return EXIT_ERROR
        return EXIT_OK
    if (paths.data / runner.STOPPED_ON_PURPOSE_FILE).exists() or (paths.home / runner.SHUTDOWN_FILE).exists():
        note("Meowth is not running because it was stopped on purpose; the watchdog leaves it alone. "
             "start_meowth.bat starts it again.")
        return EXIT_OK
    script = paths.home / "start_meowth.bat"
    if not script.is_file():
        note(f"Meowth is not running and {script} was not found, so it could not be started.")
        return EXIT_ERROR
    if external_actions_blocked():
        note("Meowth is not running. DRY RUN: it would be started now (nothing was started).")
        return EXIT_OK
    try:
        _start_detached(script, paths.home)
    except OSError as exc:
        note(f"Meowth is not running and could not be started ({type(exc).__name__}: {exc}).")
        return EXIT_ERROR
    halted = " It is HALTED (the HALT file is there), so it sends nothing until you lift the halt." \
        if (paths.home / "HALT").exists() else ""
    note("Meowth was not running (crash, closed window or power cut). The watchdog started it." + halted)
    return EXIT_OK


def cmd_doctor(args: argparse.Namespace) -> int:
    problems = 0

    def check(label: str, ok: bool, detail: str = "") -> None:
        nonlocal problems
        problems += 0 if ok else 1
        _say(f"  [{'ok' if ok else 'PROBLEM'}] {label}" + (f": {detail}" if detail else ""))

    def note(label: str, detail: str) -> None:
        _say(f"  [info] {label}: {detail}")

    _say(f"Meowth {__version__} doctor")
    check("Python 3.11 or newer", sys.version_info >= (3, 11), sys.version.split()[0])
    try:
        from zoneinfo import ZoneInfo

        ZoneInfo("America/New_York")
        check("New York time zone data", True)
    except Exception as exc:
        check("New York time zone data", False, f"{exc} (pip install tzdata)")
    paths = ensure_home(args.home)
    check("home folder is writable", _writable(paths.data), str(paths.home))
    cfg = None
    try:
        cfg = load_config(paths.config)
        check("config.toml is valid", True, f"mode {cfg.mode}, pot cap {money(cfg.pot_cap_usd)}")
    except (OSError, ValueError) as exc:
        check("config.toml is valid", False, str(exc))
    if cfg is not None:
        notes = unreachable_settings(cfg)
        for text in notes:
            check("settings can be carried out", False, text)
        if not notes:
            check("settings can be carried out", True)
    try:
        last = PriceBook().last_month()
        stale = last < previous_month(utc_now())
        note("bundled price history", f"through {last}" + (" (older than last month: practice prices are frozen)" if stale else ""))
    except Exception as exc:
        check("bundled price history", False, f"{BUNDLED_CSV}: {exc}")
    missing = [name for name in STATIC_FILES if not (STATIC_DIR / name).is_file()]
    check("dashboard files", not missing, ", ".join(missing))
    for mode in ("practice", "live"):
        db = paths.ledger(mode)
        if db.is_file():
            try:
                with sqlite3.connect(str(db)) as conn:
                    verdict = conn.execute("PRAGMA quick_check").fetchone()[0]
                check(f"{mode} ledger integrity", verdict == "ok", verdict)
            except sqlite3.Error as exc:
                check(f"{mode} ledger integrity", False, f"{db.name}: {exc}")
    env_file = load_env_file(paths.home)
    try:
        port, _explicit = dashboard_port(env_file)
        note("dashboard port", f"{port} ({'free' if _port_free(port) else 'in use (fine if Meowth is running)'})")
    except ValueError as exc:
        check("dashboard port", False, str(exc))
    note("kill switch", "STOP file present: no new buys" if paths.stop.exists() else "off")
    note("needs attention", "NEEDS_ATTENTION file present: no new buys" if (paths.home / "NEEDS_ATTENTION").exists() else "no")
    note("LIVE_OK file", "present" if paths.live_ok.is_file() else "absent (needed for live trading)")
    for name in ("DISCORD_BOT_TOKEN", "MEOWTH_DISCORD_CHANNEL_ID", "MEOWTH_OWNER_USER_ID", "MEOWTH_ROBINHOOD_ACCOUNT"):
        note(name, "set" if setting(name, env_file) else "not set")  # never the value
    note("discord.py (optional)", "installed" if _importable("discord") else "not installed")
    note("mcp (optional, needed for live)", "installed" if _importable("mcp") else "not installed")
    if external_actions_blocked():
        note("dry-run flags", "DRY_RUN or TRIUMVIRATE_SANDBOX is set: nothing real is sent")
    _doctor_chat(paths, env_file, cfg)

    if args.broker:
        problems += _doctor_broker(paths, env_file, cfg)
    _say("All checks passed." if problems == 0 else f"{problems} problem(s) found.")
    return EXIT_OK if problems == 0 else EXIT_ERROR


def chat_off_reason(cfg: Config, key_set: bool, usage: dict) -> str:
    """Why chat is off ('' when it is on). DRY_RUN, TRIUMVIRATE_SANDBOX and the Discord settings do not count."""
    if not key_set:
        return "ANTHROPIC_API_KEY is not set"
    if cfg.chat_monthly_cap_usd <= 0:
        return "chat_monthly_cap_usd is 0 in config.toml"
    if cfg.chat_max_calls_per_day <= 0:
        return "chat_max_calls_per_day is 0 in config.toml"
    if usage.get("unreadable"):
        return ("the chat spending file data/chat_usage.json cannot be read right now (another program may be "
                "holding it, or Windows refuses access); chat stays off until Meowth can read it again")
    if usage["damaged"]:
        return ("the chat spending file data/chat_usage.json was damaged, so this month counts as at the cap; "
                "chat comes back next month")
    if usage["spent_usd"] >= cfg.chat_monthly_cap_usd:
        return "this month's chat cap is reached; chat comes back next month"
    if usage["calls_today"] >= cfg.chat_max_calls_per_day:
        return "today's chat call limit is reached; chat comes back tomorrow (UTC)"
    return ""


def _doctor_chat(paths: HomePaths, env_file: dict, cfg: Any) -> None:
    """The 1.1.0 chat lines. Never prints the value of a key, token or id."""
    from . import roundtable
    from .llm import usage_snapshot

    chat_cfg = cfg if cfg is not None else Config()  # a broken config.toml is reported above
    usage = usage_snapshot(paths.chat_usage, chat_cfg.chat_monthly_cap_usd, chat_cfg.chat_max_calls_per_day)
    key_set = setting("ANTHROPIC_API_KEY", env_file) is not None
    why = chat_off_reason(chat_cfg, key_set, usage)
    peers = roundtable.parse_peers(setting("AGENT_PEERS", env_file) or "")
    digest = hashlib.sha256(Path(roundtable.__file__).read_bytes()).hexdigest()
    _say("Chat (#break_room and #meowth):")
    _say("  chat: on" if not why else f"  chat: off ({why})")
    _say(f"  chat model: {chat_cfg.chat_model}")
    _say(f"  ANTHROPIC_API_KEY: {'set' if key_set else 'not set'}")
    _say(f"  AGENTS_CHANNEL_ID: {'set' if setting('AGENTS_CHANNEL_ID', env_file) else 'not set'}")
    _say(f"  AGENT_PEERS includes Meowth: {'yes' if 'Meowth' in peers else 'no'}")
    _say(f"  CLAUDIA_BOT_USER_ID: {'set' if setting('CLAUDIA_BOT_USER_ID', env_file) else 'not set'}")
    _say(f"  chat spend this month: {persona_money(usage['spent_usd'])} of {persona_money(chat_cfg.chat_monthly_cap_usd)}")
    _say(f"  roundtable.py sha256: {digest} (revision 2: {'yes' if digest == ROUNDTABLE_REVISION_2 else 'no'})")
    _say("  Reminder: Message Content Intent must be ON for Meowth's bot in the Discord Developer Portal "
         "(Applications > Meowth > Bot > Privileged Gateway Intents); without it Meowth sees empty #break_room messages.")
    refused = read_json(paths.discord_intents, {})
    if isinstance(refused, dict) and refused.get("message_content_refused") is True:
        _say("  WARNING: at its last connection Discord refused the Message Content Intent, so chat was off. Turn on "
             "Message Content Intent for Meowth's bot in the Discord Developer Portal, then restart Meowth.")


def broker_checks(
    broker: RobinhoodBroker, symbols: tuple[str, ...], now: Any = None,
    companies: tuple[str, ...] = (), min_price: float = 0.0, young_ok: tuple[str, ...] = (),
) -> list[tuple[str, bool, str]]:
    """Read-only shape checks, one per tool: (tool, passed, what was found or missing).

    Nothing that identifies the account is ever put in the text: no account number, no balance.
    """
    moment = now or utc_now()
    through = previous_month(moment)
    results: list[tuple[str, bool, str]] = []

    def attempt(tool: str, work) -> None:
        try:
            results.append((tool, True, work()))
        except Exception as exc:
            results.append((tool, False, f"{type(exc).__name__}: {exc}"))

    def accounts() -> str:
        allowed, why = broker.agentic_allowed()
        if not allowed:
            raise ValueError(why)
        return "the configured account is listed and enabled for agents"

    def portfolio() -> str:
        broker.buying_power_usd()
        return "buying power can be read"

    def positions() -> str:
        return f"{len(broker.broker_positions())} position(s) can be read"

    def orders() -> str:
        listed = broker.recent_orders()
        for order in listed:
            if not isinstance(order.get("id"), str) or not isinstance(order.get("state"), str):
                raise ValueError("an order has no id or no state")
        return f"{len(listed)} order(s) on the first page, each with id and state" if listed else "the list can be read (no orders yet)"

    def quotes() -> str:
        found = broker.quotes(list(symbols))
        missing = [symbol for symbol in symbols if symbol not in found]
        if missing:
            raise ValueError("no usable quote for " + ", ".join(missing))
        return f"a quote for each of the {len(symbols)} funds"

    def historicals() -> str:
        year, month = moment.year, moment.month - HISTORY_MONTHS
        while month <= 0:
            year, month = year - 1, month + 12
        bars = broker.monthly_closes(list(symbols), f"{year:04d}-{month:02d}-01T00:00:00Z")
        short = []
        for symbol in symbols:
            labels = [label for label, _close in bars.get(symbol, []) if label <= through]
            if len(labels) < 13 or labels[-1] != through or not _consecutive(labels):
                short.append(symbol)
        young = [symbol for symbol in short if symbol in young_ok]  # 1.9.1: a new fund may be short (1.9.2: judged on what it has)
        short = [symbol for symbol in short if symbol not in young_ok]
        if short:
            raise ValueError(f"fewer than 13 complete months through {through} for " + ", ".join(short))
        if young:
            return (f"13 or more monthly closes through {through} for each fund, except the new fund(s) "
                    + ", ".join(young) + " (judged on the months they have; held as they are with under 2 month-end closes)")
        return f"13 or more monthly closes through {through} for each fund"

    def company_history() -> str:
        """1.9.0: the single companies. Some may be short of history; too many is a failure."""
        year, month = moment.year, moment.month - HISTORY_MONTHS
        while month <= 0:
            year, month = year - 1, month + 12
        bars = broker.monthly_closes(list(companies), f"{year:04d}-{month:02d}-01T00:00:00Z")
        usable = 0
        for symbol in companies:
            rows = [(label, close) for label, close in bars.get(symbol, []) if label <= through]
            labels = [label for label, _close in rows]
            if len(labels) >= 13 and labels[-1] == through and _consecutive(labels[-13:]) and rows[-1][1] >= min_price:
                usable += 1
        if usable < 0.85 * len(companies):
            raise ValueError(f"only {usable} of {len(companies)} companies have 13 complete months through {through}")
        return f"{usable} of {len(companies)} companies have 13 complete months and pass the price floor"

    def approval_setting() -> str:
        answer = broker.trade_approval_setting()
        if not isinstance(answer, dict) or not answer:
            raise ValueError("the answer is empty or not an object")
        fields = answer["data"] if isinstance(answer.get("data"), dict) else answer
        return "fields: " + ", ".join(sorted(str(key) for key in fields))[:200]

    attempt("get_accounts", accounts)
    attempt("get_portfolio", portfolio)
    attempt("get_equity_positions", positions)
    attempt("get_equity_orders", orders)
    attempt("get_equity_quotes", quotes)
    attempt("get_equity_historicals", historicals)
    if companies:
        attempt("get_equity_historicals (companies)", company_history)
    attempt("get_trade_approval_setting", approval_setting)
    return results


def _doctor_broker(paths: HomePaths, env_file: dict, cfg: Any) -> int:
    """`doctor --broker`: read-only calls only. Writes the marker live mode needs when every check passes."""
    try:
        paths.doctor_marker.unlink(missing_ok=True)  # a pass must be earned again on every run
    except OSError:
        pass
    _say("Broker checks (read-only calls; no order tool is used):")
    account = setting("MEOWTH_ROBINHOOD_ACCOUNT", env_file)
    if cfg is None:
        _say("  [FAIL] broker checks: config.toml must be valid first")
        return 1
    if account is None:
        _say("  [FAIL] broker connection: MEOWTH_ROBINHOOD_ACCOUNT is not set in .env")
        return 1
    connection, why = open_connection(paths, env_file)
    if connection is None:
        _say(f"  [FAIL] broker connection: {why}")
        return 1
    from . import mcp_client

    scratch = Ledger(":memory:")
    try:
        broker = RobinhoodBroker(mcp_client.read_only(connection.call_tool), account, scratch)
        symbols = tuple(dict.fromkeys(cfg.fund_symbols() + (BENCHMARK_SYMBOL,)))
        results = broker_checks(
            broker, symbols, companies=cfg.stocks, min_price=float(cfg.min_stock_price), young_ok=cfg.optional_funds,
        )
    finally:
        connection.close()
        scratch.close()
    failed = 0
    for tool, passed, detail in results:
        failed += 0 if passed else 1
        _say(f"  [{'PASS' if passed else 'FAIL'}] {tool}: {detail}")
    if failed == 0:
        atomic_write_json(paths.doctor_marker, {"version": __version__, "passed": True, "at": utc_now().isoformat()})
        _say("  Every broker check passed. Live mode may now start for this version (with mode = \"live\" and LIVE_OK).")
    else:
        _say("  Live mode will not start until every broker check passes.")
    return failed


def _writable(folder: Path) -> bool:
    probe = folder / ".write_test"
    try:
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def _importable(name: str) -> bool:
    import importlib.util

    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


# --------------------------------------------------------------------------- parser


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m meowth", description="Meowth: a rules-based index-fund trading agent.")
    parser.add_argument("--version", action="version", version=f"Meowth {__version__}")
    commands = parser.add_subparsers(dest="command")

    def add(name: str, handler, text: str) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=text, description=text)
        sub.add_argument("--home", type=Path, default=None,
                         help="Meowth's home folder (config, data, logs); or set MEOWTH_HOME")
        sub.set_defaults(handler=handler)
        return sub

    add("status", cmd_status, "Show mode, cash, invested, equity, lifetime income and pending approvals.")
    rebalance = add("rebalance", cmd_rebalance, "Plan this month's orders and carry them out through the limits.")
    rebalance.add_argument("--dry-run", action="store_true", help="only log and print the intended orders; trade nothing")
    run = add("run", cmd_run, "Run continuously: heartbeat, dashboard, monthly rebalance.")
    run.add_argument("--dry-run", action="store_true", help="log intended orders instead of trading")
    run.add_argument("--port", type=int, default=None, help="dashboard port on 127.0.0.1 (default 8787)")
    liquidate = add("liquidate", cmd_liquidate, "Sell one position or all of them.")
    liquidate.add_argument("--symbol", default=None, help="sell only this fund (default: every position)")
    liquidate.add_argument("--yes", action="store_true", help="really sell; without it the command only lists")
    add("orders", cmd_orders, "List the open orders in the saved books and what each one is waiting for.")
    settle = add("settle", cmd_settle, "Record what Robinhood shows for one stuck order (after you checked the app).")
    settle.add_argument("--ref", required=True, help="the order's reference as listed by `orders` (its first 8 characters)")
    settle.add_argument("--cancelled", action="store_true", help="Robinhood shows it cancelled, rejected or not at all")
    settle.add_argument("--filled", action="store_true", help="Robinhood shows it filled; give --quantity and --price")
    settle.add_argument("--quantity", type=float, default=None, help="shares filled, as Robinhood shows them")
    settle.add_argument("--price", type=float, default=None, help="average price per share in USD")
    settle.add_argument("--fee", type=float, default=0.0, help="fees in USD (default 0)")
    settle.add_argument("--force", action="store_true", help="record a fill although its numbers do not fit the order")
    settle.add_argument("--undo", action="store_true", help="take the latest settlement of this order back")
    settle.add_argument("--yes", action="store_true", help="really record it; add it only after reading the preview")
    add("running", cmd_running, "Tell whether a Meowth is running for this home folder (used by restart_meowth.bat).")
    doctor = add("doctor", cmd_doctor, "Check the installation and the home folder.")
    doctor.add_argument("--broker", action="store_true", help="also check the Robinhood connection (read-only calls)")
    opener = add("open", cmd_open, "Open the dashboard of the running Meowth in the browser.")
    opener.add_argument("--no-browser", action="store_true", help="do not open a browser")
    opener.add_argument("--show-link", action="store_true", help="also print the link that carries the access key")
    add("watchdog", cmd_watchdog, "Check once: start Meowth when it is not running and was not stopped on purpose.")
    desk = add("window", cmd_window,
               "Open Meowth's desktop window (works while Meowth runs; shows a Start button when it does not).")
    desk.add_argument("--page", default=None, help="the page to open on: Overview, Holdings, Plan, Approvals, Activity, Performance, Reports, News or Money")
    desk.add_argument("--classic", action="store_true", help="open the window of versions 1.3 to 1.11 instead of the new one")
    words = add("reply-words", cmd_reply_words,
                "Average words per chat reply after the first one in a conversation (from logs/meowth.log).")
    words.add_argument("--no-record", action="store_true", help="only print; do not append a fleet metric line")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "handler", None) is None:
        parser.print_help()
        return EXIT_USAGE
    if args.home is None:
        from_env = os.environ.get("MEOWTH_HOME", "").strip()
        if not from_env:
            _say("No home folder given: add --home <folder> (or set MEOWTH_HOME). Meowth never guesses where its files are.")
            return EXIT_USAGE
        args.home = Path(from_env)
    if getattr(args, "port", None) is not None and not 0 < args.port < 65536:
        parser.error("--port must be from 1 to 65535")
    # Expected errors are explained in one sentence; the traceback goes to the log file only.
    if not logging.getLogger().handlers:
        logging.getLogger().addHandler(logging.NullHandler())
    try:
        return args.handler(args)
    except sqlite3.Error as exc:
        log.exception("Command failed")
        home = Path(args.home)
        _say(f"error: a data file in {home / 'data'} cannot be read ({exc}). Restore the newest copy from "
             f"{home / 'backups'} or move the damaged file away, then try again.")
        return EXIT_ERROR
    except (ValueError, OSError) as exc:
        log.exception("Command failed")
        _say(f"error: {exc}")
        return EXIT_ERROR
    except KeyboardInterrupt:
        return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
