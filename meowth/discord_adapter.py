"""Optional Discord adapter: approvals from the owner's phone, and Meowth's chat in #meowth and #break_room.

Each pending approval is posted to the owner's channel (#meowth) with Approve and Deny buttons.
Only the configured owner user id may press them; a press calls ApprovalStore.approve or deny.
The adapter is disabled (with a clear log line) when the token is missing or discord.py is not
installed, and it refuses to send anything when DRY_RUN or TRIUMVIRATE_SANDBOX is set. The
dashboard buttons always remain available.

From 1.1.0 the adapter also hands chat messages to FleetBrain (meowth.fleet) and posts what it
returns. Every FleetBrain call runs on ONE worker thread, one call at a time and never on the
discord.py event loop, so a slow model call cannot stall the gateway heartbeat or the buttons.
The owner's typed !commands go ahead of queued model work, and any other message that waited
more than 120 seconds in the queue is dropped without a model call.
It asks Discord for the guilds, guild_messages and message_content intents; if Discord refuses the
Message Content Intent it reconnects with the 1.0 intents (buttons keep working, chat is off) and
says how to turn the intent on.

Settings (process environment first, else the home folder's .env): DISCORD_BOT_TOKEN,
MEOWTH_DISCORD_CHANNEL_ID, MEOWTH_OWNER_USER_ID, AGENTS_CHANNEL_ID. The token is never logged.
discord.py is imported only inside functions, so this module imports without it.
"""

from __future__ import annotations

import asyncio
import collections
import concurrent.futures
import logging
import queue
import threading
import time
from datetime import datetime, tzinfo
from pathlib import Path
from typing import Any, Callable, Mapping

from . import persona, scheduler
from .approvals import ApprovalStore
from .commands import CommandHandler
from .fleet import SAFETY_WORDS, FleetBrain, IncomingMessage, Outgoing, first_word
from .ledger import Ledger
from .util import atomic_write_json, external_actions_blocked, money, read_json, setting, utc_now, utc_now_iso

log = logging.getLogger(__name__)

CUSTOM_ID_PREFIX = "meowth"
POLL_SECONDS = 5.0
FLEET_TICK_SECONDS = 60.0  # FleetBrain.tick() (the daily agent message) about once a minute
STALE_SECONDS = 120.0  # a queued chat message (not the owner's !command or safety word, not Claudia's) older is dropped
RETRY_FIRST_SECONDS = 30.0
RETRY_CAP_SECONDS = 900.0  # keeps trying for as long as Meowth runs, at most every 15 minutes
POSTED_FILE = "discord_posted.json"
INTENTS_FILE = "discord_intents.json"
DISCORD_MAX_CHARS = 2000
INTENT_ADVICE = (
    "Turn on Message Content Intent for Meowth's bot in the Discord Developer Portal "
    "(https://discord.com/developers/applications > Meowth's application > Bot > Privileged Gateway Intents), "
    "then restart Meowth"
)


def allowed_mentions_for(out: Outgoing) -> dict:
    """Who a post may ping: never everyone, roles or the replied-to user; only the listed users."""
    return {"everyone": False, "roles": False, "users": list(out.mention_user_ids), "replied_user": False}


def discord_allowed_mentions(discord: Any, out: Outgoing) -> Any:
    """discord.AllowedMentions built from allowed_mentions_for(out) (users as discord.Object ids)."""
    spec = allowed_mentions_for(out)
    return discord.AllowedMentions(
        everyone=spec["everyone"], roles=spec["roles"],
        users=[discord.Object(id=user_id) for user_id in spec["users"]], replied_user=spec["replied_user"],
    )


def _as_id(value: str | None) -> int | None:
    if value is None or not value.strip().isdigit():
        return None
    return int(value.strip())


def good_until(now: datetime | None = None, tz: tzinfo | None = None) -> str:
    """Until when an approval given now can be used: the close of the next trading window.

    In this PC's own time zone, with the zone's name, like the dashboard. `tz` names another zone
    (used by the tests: Windows cannot switch the zone of a running process).
    """
    local = scheduler.approval_good_until(now or utc_now()).astimezone(tz)
    return local.strftime("%a %d %b %H:%M ") + (local.tzname() or "local time")


def describe(approval: dict) -> str:
    """The text of an approval request, built only from numbers and symbols Meowth itself wrote."""
    order = approval.get("order", {})
    side = str(order.get("side", "?")).upper()[:8]
    symbol = str(order.get("symbol", "?"))[:12]
    amount = order.get("notional_usd")
    amount_text = money(float(amount)) if isinstance(amount, (int, float)) and not isinstance(amount, bool) else "?"
    mode = "LIVE (real money)" if order.get("mode") == "live" else "PRACTICE (pretend money)"
    return (
        f"Meowth wants to {side} about {amount_text} of {symbol}.\n"
        f"Mode: {mode}. Why: {str(order.get('why', 'rebalance'))[:60]}.\n"
        f"This request expires at {approval.get('expires_at', '?')} (UTC).\n"
        f"A yes given now is good until {good_until()}; after that Meowth asks again."
    )


def approval_post(approval: dict) -> str:
    """An approval post: Meowth's line, then the 1.0 description unchanged."""
    return f"{persona.say('approval')}\n{describe(approval)}"


def outcome_sentence(current: dict, changed: bool) -> str:
    """The 1.0 sentence after a button press."""
    return (f"{current['status'].upper()} by the owner." if changed
            else f"No change: this request is already {current['status']}.")


def decided_post(current: dict, changed: bool) -> str:
    """The approval message after a press: describe(current), the 1.0 outcome sentence and Meowth's line."""
    text = f"{describe(current)}\n{outcome_sentence(current, changed)}"
    if current.get("status") in ("approved", "denied"):
        text += "\n" + persona.say(current["status"])
    return text


def room_text(text: str) -> str:
    """1.9.3: a line of the agents' meeting-room talk as it is posted: Meowth's own words, each line made safe
    to post (no mass mention, no forbidden phrase), without the flavour line of an owner notice."""
    lines = [persona.safe_line(line) for line in str(text).split("\n") if line.strip()]
    return "\n".join(lines)[: persona.MAX_POST_CHARS] or "(nothing)"


def notice_text(text: str) -> str:
    """An owner notice from Meowth's own code, with Meowth's line in front."""
    body = str(text)
    if "attention" in body.lower() or body.startswith("Meowth: Still unresolved"):
        try:
            return persona.say("needs_attention", {"details": persona.safe_line(body)})
        except ValueError:
            pass
    return persona.notice(body)


class _Worker:
    """One daemon thread that runs submitted calls one at a time (all FleetBrain calls).

    Urgent calls (the owner's typed !commands and safety words) go ahead of every queued normal call; within each
    kind the order is the arrival order. A call submitted with `stale_result` is a chat message: if
    it waited more than STALE_SECONDS in the queue it is not run (so no model call) and the
    awaiting coroutine gets `stale_result` instead. A call already running is never interrupted.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._ready = threading.Condition()
        self._urgent: "collections.deque[tuple]" = collections.deque()
        self._normal: "collections.deque[tuple]" = collections.deque()
        self._stopped = False
        self._thread = threading.Thread(target=self._run, name="meowth-chat", daemon=True)
        self._thread.start()

    def submit(self, fn: Callable[..., Any], *args: Any, urgent: bool = False,
               stale_result: Any = None) -> concurrent.futures.Future:
        future: concurrent.futures.Future = concurrent.futures.Future()
        with self._ready:
            if self._stopped:
                future.cancel()
                return future
            (self._urgent if urgent else self._normal).append((future, fn, args, self._clock(), stale_result))
            self._ready.notify()
        return future

    def _next(self) -> tuple | None:
        with self._ready:
            while not self._stopped and not self._urgent and not self._normal:
                self._ready.wait()
            if self._stopped:
                return None
            return self._urgent.popleft() if self._urgent else self._normal.popleft()

    def _run(self) -> None:
        while True:
            item = self._next()
            if item is None:
                return
            future, fn, args, queued_at, stale_result = item
            if not future.set_running_or_notify_cancel():
                continue
            waited = self._clock() - queued_at
            if stale_result is not None and waited > STALE_SECONDS:
                log.info("A chat message waited %.0f seconds behind earlier model calls and was skipped "
                         "(no model call)", waited)
                future.set_result(stale_result)
                continue
            try:
                future.set_result(fn(*args))
            except BaseException as exc:  # handed to the awaiting coroutine
                future.set_exception(exc)

    def stop(self) -> None:
        """No further calls are run; calls still queued are cancelled."""
        with self._ready:
            self._stopped = True
            left = [*self._urgent, *self._normal]
            self._urgent.clear()
            self._normal.clear()
            self._ready.notify_all()
        for future, *_rest in left:
            future.cancel()


class DiscordAdapter:
    """Posts pending approvals, takes the owner's button presses and carries Meowth's chat."""

    def __init__(
        self,
        home: Path,
        token: str | None,
        channel_id: int | None,
        owner_id: int | None,
        approvals: ApprovalStore,
        ledger: Ledger,
        *,
        fleet: FleetBrain | None = None,
        agents_channel_id: int | None = None,
    ) -> None:
        self.home = Path(home)
        self._token = token
        self.channel_id = channel_id
        self.owner_id = owner_id
        self.approvals = approvals
        self.ledger = ledger
        self.fleet = fleet
        self.agents_channel_id = agents_channel_id
        self._outbox: "queue.Queue[str]" = queue.Queue()
        self._room_outbox: "queue.Queue[tuple[int, str]]" = queue.Queue()  # 1.9.3: (channel id, text) for #meeting_room
        self._room_refused = ""
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._client: Any = None
        self._worker: _Worker | None = None
        self._tick_task: asyncio.Task | None = None
        self._stopping = threading.Event()
        self._online = False
        self.intents_refused = False
        self.enabled, self.disabled_reason = self._check()
        if self.enabled:
            log.info("Discord approvals are on (channel and owner are configured)")
        elif self._token and not external_actions_blocked():
            log.error("Discord approvals are OFF: %s. Approve or deny on the dashboard instead.", self.disabled_reason)
        else:
            log.info("Discord approvals are off: %s. Approve or deny on the dashboard instead.", self.disabled_reason)

    @classmethod
    def from_settings(
        cls, home: Path, env_file: Mapping[str, str], approvals: ApprovalStore, ledger: Ledger,
        fleet: FleetBrain | None = None,
    ) -> "DiscordAdapter":
        return cls(
            home,
            setting("DISCORD_BOT_TOKEN", env_file),
            _as_id(setting("MEOWTH_DISCORD_CHANNEL_ID", env_file)),
            _as_id(setting("MEOWTH_OWNER_USER_ID", env_file)),
            approvals,
            ledger,
            fleet=fleet,
            agents_channel_id=_as_id(setting("AGENTS_CHANNEL_ID", env_file)),
        )

    def _check(self) -> tuple[bool, str]:
        if not self._token:
            return False, "DISCORD_BOT_TOKEN is not set"
        if external_actions_blocked():
            return False, "DRY_RUN or TRIUMVIRATE_SANDBOX is set, so nothing is sent to Discord"
        if self.channel_id is None:
            return False, "MEOWTH_DISCORD_CHANNEL_ID is missing or not a number, so there is nowhere to post"
        if self.owner_id is None:
            return False, "MEOWTH_OWNER_USER_ID is missing or not a number, so nobody could press the buttons"
        try:
            import discord  # noqa: F401
        except ImportError:
            return False, "discord.py is not installed (pip install discord.py)"
        return True, ""

    # ------------------------------------------------------------------ public

    @property
    def state(self) -> str:
        """'off' (not set up), 'online', or 'offline' (set up but not connected right now)."""
        if not self.enabled:
            return "off"
        return "online" if self._online else "offline"

    def notify(self, text: str) -> None:
        """Queue a short notice for the owner's channel. Raises when there is nowhere to send it."""
        if not self.enabled:
            raise RuntimeError(f"Discord notice not sent: {self.disabled_reason}")
        if external_actions_blocked():
            raise RuntimeError("Discord notice not sent: DRY_RUN or TRIUMVIRATE_SANDBOX is set")
        self._outbox.put(str(text)[:1500])

    def room_notify(self, text: str, channel_id: Any) -> bool:
        """1.9.3: queue one line of the agents' talk for the #meeting_room channel. False = it cannot go there
        (Discord is off, a dry run, or that is not a channel id): the caller posts it in Meowth's own channel
        instead. A line that Discord then refuses there is posted in Meowth's own channel (see post_once)."""
        cid = _as_id(str(channel_id)) if isinstance(channel_id, (str, int)) and not isinstance(channel_id, bool) else None
        if not self.enabled or external_actions_blocked() or cid is None:
            return False
        self._room_outbox.put((cid, room_text(str(text)[:1500])))
        return True

    def start(self) -> None:
        """Start the background thread. Does nothing when the adapter is disabled."""
        if not self.enabled or self._thread is not None:
            return
        if self.fleet is not None:
            self._worker = _Worker()
        self._thread = threading.Thread(target=self._run, name="meowth-discord", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stopping.set()
        loop, client = self._loop, self._client
        if loop is not None and client is not None and not loop.is_closed():
            try:
                asyncio.run_coroutine_threadsafe(client.close(), loop).result(timeout=10)
            except Exception as exc:
                log.debug("Discord client did not close cleanly: %s", type(exc).__name__)
        if self._thread is not None:
            self._thread.join(timeout=10)
        if self._worker is not None:
            self._worker.stop()

    # ------------------------------------------------------------------ posted-message memory

    def _posted(self) -> set[str]:
        stored = read_json(self.home / "data" / POSTED_FILE, [])
        return {item for item in stored if isinstance(item, str)} if isinstance(stored, list) else set()

    def _remember(self, posted: set[str]) -> None:
        try:
            atomic_write_json(self.home / "data" / POSTED_FILE, sorted(posted)[-500:])
        except OSError as exc:
            log.warning("Could not remember posted approvals: %s", exc)

    # ------------------------------------------------------------------ the Message Content Intent

    def _intents_note(self, refused: bool) -> None:
        """Write (or remove) data/discord_intents.json so `doctor` can tell the owner."""
        path = self.home / "data" / INTENTS_FILE
        try:
            if refused:
                atomic_write_json(path, {"message_content_refused": True, "at": utc_now_iso()})
            else:
                path.unlink(missing_ok=True)
        except OSError as exc:
            log.warning("Could not update %s: %s", INTENTS_FILE, type(exc).__name__)

    @staticmethod
    def intents(discord: Any, chat: bool) -> Any:
        """guilds + guild_messages + message_content for chat; the 1.0 intents (none) otherwise."""
        intents = discord.Intents.none()
        if chat:
            intents.guilds = True
            intents.guild_messages = True
            intents.message_content = True
        return intents

    # ------------------------------------------------------------------ background thread

    def _run(self) -> None:
        wait = RETRY_FIRST_SECONDS
        while not self._stopping.is_set():
            started = time.monotonic()
            try:
                asyncio.run(self._main())
            except Exception as exc:  # never log the exception text of a login failure: keep the token out
                log.error(
                    "Phone approvals are offline (%s). Trying again in %.0f seconds; the dashboard buttons still work.",
                    type(exc).__name__, wait,
                )
            self._online = False
            if time.monotonic() - started > 600:
                wait = RETRY_FIRST_SECONDS  # it had been up for a while: start the back-off afresh
            if self._stopping.wait(wait):
                return
            wait = min(wait * 2, RETRY_CAP_SECONDS)

    async def _main(self) -> None:
        import discord

        self._loop = asyncio.get_running_loop()
        chat = self.fleet is not None and not self.intents_refused
        while not self._stopping.is_set():
            client = self.build_client(discord, chat)
            self._client = client
            try:
                await client.start(self._token)
                return
            except discord.PrivilegedIntentsRequired:
                if not chat:
                    raise
                self.intents_refused, chat = True, False
                self._intents_note(True)
                log.error("Discord refused the Message Content Intent, so chat is off and only the approval "
                          "buttons work. %s.", INTENT_ADVICE)
            finally:
                if not client.is_closed():
                    await client.close()
                self._client = None

    async def in_worker(self, fn: Callable[..., Any], *args: Any, urgent: bool = False,
                        stale_result: Any = None) -> Any:
        """Run fn(*args) on the chat worker thread (never on the event loop) and wait for it.

        urgent puts it ahead of queued normal calls; with stale_result it is skipped (and stale_result
        returned) when it waited longer than STALE_SECONDS."""
        if self._worker is None:
            self._worker = _Worker()
        return await asyncio.wrap_future(self._worker.submit(fn, *args, urgent=urgent, stale_result=stale_result))

    async def handle_message(self, incoming: IncomingMessage) -> list[Outgoing]:
        """FleetBrain.on_message on the worker: the owner's typed !commands and his safety words go ahead
        of queued model work; Claudia's messages are never dropped (certification has its own limits);
        any other message is dropped unanswered (no model call) when it waited longer than STALE_SECONDS."""
        if self.is_owner_command(incoming) or self.is_owner_safety_word(incoming):
            return await self.in_worker(self.fleet.on_message, incoming, urgent=True)
        if self.is_from_claudia(incoming):
            return await self.in_worker(self.fleet.on_message, incoming)
        return await self.in_worker(self.fleet.on_message, incoming, stale_result=[])

    def _from_owner(self, incoming: IncomingMessage) -> bool:
        return self.owner_id is not None and incoming.author_id == self.owner_id and not incoming.is_bot

    def is_owner_command(self, incoming: IncomingMessage) -> bool:
        """True for the owner's own typed message that holds one of Meowth's !commands."""
        return self._from_owner(incoming) and CommandHandler.find_command(incoming.content) is not None

    def is_owner_safety_word(self, incoming: IncomingMessage) -> bool:
        """True for the owner's own typed message whose first word (R33's skipping rules) is a safety word."""
        return self._from_owner(incoming) and first_word(incoming.content or "") in SAFETY_WORDS

    def is_from_claudia(self, incoming: IncomingMessage) -> bool:
        """True for a message from Claudia's bot (claudia_bot_id of the FleetBrain)."""
        claudia = getattr(self.fleet, "claudia_bot_id", None)
        return claudia is not None and incoming.author_id == claudia

    def chat_channels(self) -> set[int]:
        return {cid for cid in (self.channel_id, self.agents_channel_id) if cid is not None}

    async def post(self, client: Any, discord: Any, outs: list[Outgoing], reference: Any = None) -> None:
        """Post FleetBrain's Outgoing list; every send carries AllowedMentions from allowed_mentions_for."""
        for out in outs or []:
            if external_actions_blocked():
                log.info("A chat message was not sent: DRY_RUN or TRIUMVIRATE_SANDBOX is set")
                return
            kwargs: dict[str, Any] = {"allowed_mentions": discord_allowed_mentions(discord, out)}
            if out.reply_to_incoming and reference is not None:
                kwargs["reference"] = reference.to_reference(fail_if_not_exists=False)
                kwargs["mention_author"] = False
            try:
                channel = client.get_partial_messageable(out.channel_id)
                await channel.send(out.text[:DISCORD_MAX_CHARS], **kwargs)
            except Exception as exc:
                log.warning("A chat message could not be posted (%s)", type(exc).__name__)

    def build_client(self, discord: Any, chat: bool) -> Any:
        """The discord.Client for one connection (chat intents or the 1.0 intents)."""
        adapter = self

        def buttons(approval_id: str) -> Any:
            view = discord.ui.View(timeout=None)
            view.add_item(discord.ui.Button(
                style=discord.ButtonStyle.success, label="Approve",
                custom_id=f"{CUSTOM_ID_PREFIX}:approve:{approval_id}",
            ))
            view.add_item(discord.ui.Button(
                style=discord.ButtonStyle.danger, label="Deny",
                custom_id=f"{CUSTOM_ID_PREFIX}:deny:{approval_id}",
            ))
            return view

        def plain(text: str) -> Any:
            return discord_allowed_mentions(discord, Outgoing(adapter.channel_id or 0, text))

        class Client(discord.Client):
            async def setup_hook(self) -> None:
                self._poster = asyncio.create_task(self.post_loop())

            async def on_ready(self) -> None:
                adapter._online = True
                if adapter.fleet is None:
                    return
                if chat:
                    adapter._intents_note(False)
                if self.user is not None:
                    await adapter.in_worker(adapter.fleet.learn_my_bot_id, self.user.id)
                await adapter.post(self, discord, await adapter.in_worker(adapter.fleet.startup))

            async def on_disconnect(self) -> None:
                adapter._online = False

            async def on_resumed(self) -> None:
                adapter._online = True

            async def on_message(self, message: Any) -> None:
                if adapter.fleet is None or not chat:
                    return
                author = message.author
                if self.user is not None and author.id == self.user.id:
                    return
                channel_id = getattr(message.channel, "id", None)
                if channel_id not in adapter.chat_channels():
                    return
                created = getattr(message, "created_at", None)
                incoming = IncomingMessage(
                    int(channel_id), int(author.id), str(getattr(author, "display_name", None) or author.name),
                    message.content or "", bool(getattr(author, "bot", False)),
                    created.timestamp() if created is not None else time.time(),
                )
                outs = await adapter.handle_message(incoming)
                await adapter.post(self, discord, outs, reference=message)

            async def fleet_tick(self) -> None:
                try:
                    await adapter.post(self, discord, await adapter.in_worker(adapter.fleet.tick))
                except Exception as exc:
                    log.warning("The daily agent message could not be handled (%s)", type(exc).__name__)

            async def post_loop(self) -> None:
                await self.wait_until_ready()
                posted = adapter._posted()
                last_tick = 0.0
                while not self.is_closed():
                    try:
                        await self.post_once(posted)
                    except Exception as exc:
                        log.warning("Posting to Discord failed (%s); will try again", type(exc).__name__)
                    idle = adapter._tick_task is None or adapter._tick_task.done()
                    if adapter.fleet is not None and chat and idle and time.monotonic() - last_tick >= FLEET_TICK_SECONDS:
                        last_tick = time.monotonic()  # its own task: a slow model call never holds up the posts
                        adapter._tick_task = asyncio.create_task(self.fleet_tick())
                    await asyncio.sleep(POLL_SECONDS)

            async def post_once(self, posted: set[str]) -> None:
                if external_actions_blocked():
                    return  # refuse to send while a dry-run flag is set
                channel = self.get_partial_messageable(adapter.channel_id)
                while True:
                    try:
                        notice = adapter._outbox.get_nowait()
                    except queue.Empty:
                        break
                    text = notice_text(notice)
                    await channel.send(text, allowed_mentions=plain(text))
                while True:  # 1.9.3: the agents' talk, for #meeting_room
                    try:
                        room_id, line = adapter._room_outbox.get_nowait()
                    except queue.Empty:
                        break
                    try:
                        await self.get_partial_messageable(room_id).send(line, allowed_mentions=plain(line))
                        adapter._room_refused = ""
                    except Exception as exc:  # no such channel, or Meowth may not post there: its own channel
                        why = type(exc).__name__
                        if why != adapter._room_refused:
                            adapter._room_refused = why
                            log.warning("Meowth could not post in #meeting_room (%s); the talk is posted in its own "
                                        "channel until that works", why)
                        await channel.send(line, allowed_mentions=plain(line))
                for approval in adapter.approvals.pending():
                    if approval["id"] in posted:
                        continue
                    text = approval_post(approval)
                    await channel.send(text, view=buttons(approval["id"]), allowed_mentions=plain(text))
                    posted.add(approval["id"])
                    adapter._remember(posted)

            async def on_interaction(self, interaction: Any) -> None:
                data = getattr(interaction, "data", None) or {}
                custom_id = str(data.get("custom_id", ""))
                parts = custom_id.split(":")
                if len(parts) != 3 or parts[0] != CUSTOM_ID_PREFIX or parts[1] not in ("approve", "deny"):
                    return
                if getattr(interaction.user, "id", None) != adapter.owner_id:
                    text = "Paws off, pal: only Meowth's owner can approve or deny its orders."
                    await interaction.response.send_message(text, ephemeral=True, allowed_mentions=plain(text))
                    return
                if external_actions_blocked():
                    text = "Dry-run is on, boss; nothing was changed."
                    await interaction.response.send_message(text, ephemeral=True, allowed_mentions=plain(text))
                    return
                action, approval_id = parts[1], parts[2]
                decide = adapter.approvals.approve if action == "approve" else adapter.approvals.deny
                changed = decide(approval_id, by="discord:owner")
                try:
                    current = adapter.approvals.get(approval_id)
                except KeyError:
                    text = "That ticket no longer exists, boss."
                    await interaction.response.send_message(text, ephemeral=True, allowed_mentions=plain(text))
                    return
                if changed:
                    order = current.get("order", {})
                    adapter.ledger.log(
                        "approval",
                        f"Owner {'approved' if action == 'approve' else 'denied'} on Discord: "
                        f"{order.get('side')} {order.get('symbol')}",
                        {"approval_id": approval_id, "decision": current["status"], "by": "discord"},
                    )
                text = decided_post(current, changed)
                await interaction.response.edit_message(content=text, view=None, allowed_mentions=plain(text))

        return Client(intents=self.intents(discord, chat))
