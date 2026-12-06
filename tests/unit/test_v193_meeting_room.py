"""1.9.3: the agents' meeting-room talk is posted in #meeting_room by Meowth's own bot (fake discord client, no
network). The shared rules of the room: test_partners_shared.py; Meowth's seat: test_v170_partner.py."""

from __future__ import annotations

import logging

import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location("_adapter_fakes", Path(__file__).with_name("test_v110_discord_adapter.py"))
_fakes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_fakes)  # the fake discord client of the 1.1.0 adapter tests (the run uses importlib mode)
MEOWTH_CH, assert_no_pings, make_adapter, run = _fakes.MEOWTH_CH, _fakes.assert_no_pings, _fakes.make_adapter, _fakes.run
discord_module = _fakes.discord_module

ROOM = 222222222222222222


def test_room_lines_are_posted_in_the_room_and_owner_notices_in_meowths_channel(tmp_path, discord_module, real_orders):
    adapter = make_adapter(tmp_path)
    client = adapter.build_client(discord_module, True)
    assert adapter.room_notify("🤝 Meowth → Zapp: Bonds lead, pal.", str(ROOM)) is True
    adapter.notify("Meowth changed its own settings: top_n 3 -> 2")
    run(client.post_once(set()))
    by_channel = {channel: text for channel, text, _ in client.sent}
    assert by_channel[ROOM] == "🤝 Meowth → Zapp: Bonds lead, pal."            # as said: no flavour line in front
    assert "changed its own settings" in by_channel[MEOWTH_CH]
    for _channel, _text, kwargs in client.sent:
        assert_no_pings(kwargs["allowed_mentions"])
    assert adapter._room_outbox.empty()


def test_a_room_that_refuses_the_post_gets_the_line_into_meowths_own_channel(tmp_path, discord_module, real_orders, caplog):
    adapter = make_adapter(tmp_path)
    client = adapter.build_client(discord_module, True)
    real = client.get_partial_messageable

    class Forbidden(Exception):
        pass

    def channel_of(channel_id):
        channel = real(channel_id)
        if channel_id == ROOM:
            async def refuse(content=None, **kwargs):
                raise Forbidden("Missing Access")
            channel.send = refuse
        return channel

    client.get_partial_messageable = channel_of
    adapter.room_notify("line one", ROOM)
    adapter.room_notify("line two", ROOM)
    with caplog.at_level(logging.WARNING):
        run(client.post_once(set()))
    assert [(channel, text) for channel, text, _ in client.sent] == [(MEOWTH_CH, "line one"), (MEOWTH_CH, "line two")]
    assert caplog.text.count("could not post in #meeting_room (Forbidden)") == 1      # said once, not per line


def test_nothing_is_posted_in_a_dry_run(tmp_path, discord_module, real_orders, monkeypatch):
    adapter = make_adapter(tmp_path)
    client = adapter.build_client(discord_module, True)
    adapter.room_notify("held back", ROOM)
    monkeypatch.setenv("DRY_RUN", "1")
    run(client.post_once(set()))
    assert client.sent == []
