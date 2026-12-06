"""Meowth 1.1.0 held-out tests: roundtable revision 2 call-outs, owner-only commands and helpers (R40)."""
import itertools
import random
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pytest  # noqa: E402

from meowth import roundtable as rt  # noqa: E402

SECRET_ENV = (
    "ANTHROPIC_API_KEY", "AGENTS_CHANNEL_ID", "AGENT_PEERS", "CLAUDIA_BOT_USER_ID",
    "DISCORD_BOT_TOKEN", "MEOWTH_DISCORD_CHANNEL_ID", "MEOWTH_OWNER_USER_ID",
)
OWNER = 2002
AGENTS_CH = 6060
PEERS = {"Zapp": 11, "NineS": 22, "Key": 33, "Meowth": 44}
FIXED_TS = 1767268800.0  # 2026-01-01 12:00 UTC
_dirs = itertools.count()


@pytest.fixture(autouse=True)
def _runner_env(monkeypatch):
    monkeypatch.setenv("DRY_RUN", "1")
    monkeypatch.setenv("TRIUMVIRATE_SANDBOX", "1")
    for name in SECRET_ENV:
        monkeypatch.delenv(name, raising=False)


def make_rt(tmp_path, me="Meowth", peers=None, channel=AGENTS_CH, owner=OWNER):
    state = tmp_path / f"rt_{me}_{next(_dirs)}"
    state.mkdir(parents=True, exist_ok=True)
    return rt.Roundtable(me, channel, dict(PEERS if peers is None else peers), owner, str(state),
                         now=lambda: FIXED_TS, rng=random.Random(11))


def decide(tmp_path, me, text, author=OWNER, name="Jacob", is_bot=False):
    return make_rt(tmp_path, me).decide(rt.Message(author, name, text, is_bot, FIXED_TS))


@pytest.mark.parametrize("text", [
    "hey all three: !status",
    "ok All three, !status",
    "Zapp !status, all four?",
    "good morning all four, !status",
    "Thanks all three: !status",
    "All four: !status",
])
def test_r40_call_out_forms_spread_command_to_key(tmp_path, text):
    """R40: 'all three'/'all four' as a documented call-out addresses everyone, so Key gets the command."""
    d = decide(tmp_path, "Key", text)
    assert d.kind == "command", text
    assert d.command.startswith("!status"), text


@pytest.mark.parametrize("text", [
    "Zapp !status, and the same from all four of you",
    "Zapp !status for everyone please",
    "Zapp !status y'all",
    "Zapp, !status - all three of you",
])
def test_r40_everyone_words_anywhere_spread_command(tmp_path, text):
    """R40: EVERYONE_WORDS address every agent anywhere in the message."""
    d = decide(tmp_path, "Key", text)
    assert d.kind == "command", text


@pytest.mark.parametrize("text", [
    "Zapp !status for all three funds",
    "Zapp, of all three, !status",
    "Zapp !stop, sell all three, now",
    "Zapp !status on all four funds today",
])
def test_r40_counts_inside_sentence_do_not_spread_command(tmp_path, text):
    """R40: 'all three'/'all four' inside a sentence does not address Key, so Key ignores Zapp's command."""
    assert decide(tmp_path, "Key", text).kind == "ignore", text
    assert decide(tmp_path, "Zapp", text).kind == "command", text


def test_r40_closing_list_addresses_everyone(tmp_path):
    """R40: 'all three' closing the message after a comma addresses everyone, so Key answers."""
    assert decide(tmp_path, "Key", "Zapp, are you holding SPY, QQQ, all three?").kind == "answer"
    assert decide(tmp_path, "Key", "Zapp, why are all three funds down?").kind == "ignore"


def test_r40_meowth_possessive_command_is_ignored(tmp_path):
    """R40: "Meowth's" does not address Meowth, so "Meowth's !status" is an unnamed command and is ignored."""
    assert decide(tmp_path, "Meowth", "Meowth's !status").kind == "ignore"


def test_r40_meowth_named_in_any_case_gets_command(tmp_path):
    """R40: 'MEOWTH !positions' is a command for Meowth with the name stripped."""
    d = decide(tmp_path, "Meowth", "MEOWTH !positions")
    assert d.kind == "command"
    assert d.command.startswith("!positions")
    assert "meowth" not in d.command.lower()


@pytest.mark.parametrize("author,name,is_bot,kind,peer", [
    (555, "Jacob", False, "ignore", ""), (11, "Zapp", True, "peer_reply", "Zapp"), (77, "Claudia", True, "ignore", ""),
])
def test_r40_only_the_owner_can_command_meowth(tmp_path, author, name, is_bot, kind, peer):
    """R40: 'Meowth !stop' from a non-owner is never a command: a peer gets peer_reply, anyone else is ignored."""
    d = decide(tmp_path, "Meowth", "Meowth !stop", author=author, name=name, is_bot=is_bot)
    assert d.kind == kind
    if kind == "peer_reply":
        assert d.peer == peer


def test_r40_own_messages_are_ignored(tmp_path):
    """R40: a message from Meowth's own bot id is ignored."""
    assert decide(tmp_path, "Meowth", "Meowth !status", author=44, name="Meowth", is_bot=True).kind == "ignore"


def test_r40_roundtable_disabled_without_meowth_channel_or_owner(tmp_path):
    """R40: Roundtable('Meowth') is disabled when Meowth is not in peers or channel/owner is missing."""
    assert make_rt(tmp_path, peers={"Zapp": 11, "Key": 33}).enabled is False
    assert make_rt(tmp_path, channel=None).enabled is False
    assert make_rt(tmp_path, owner=None).enabled is False
    assert make_rt(tmp_path).enabled is True


def test_r40_parse_peers_drops_unknown_names_and_maps_case():
    """R40: parse_peers drops names outside AGENTS and maps any case to the AGENTS spelling."""
    assert rt.parse_peers("zapp=1,MEOWTH=4,Bogus=9") == {"Zapp": 1, "Meowth": 4}
    assert rt.parse_peers("nines=2") == {"NineS": 2}


def test_r40_static_helpers():
    """R40: mention, is_pass (lenient: PASS in any case inside spaces, '*', '`', quotes and '.') and command_in follow their documented results."""
    assert rt.mention(42) == "<@42>"
    for reply in ("PASS", "pass", "**PASS**.", " Pass ", "`pass`", '"PASS"', "'Pass'.", "*PASS*"):
        assert rt.Roundtable.is_pass(reply) is True, reply
    for reply in ("PASS, boss", "PASS boss", "I pass", "passing", "bypass", ""):
        assert rt.Roundtable.is_pass(reply) is False, reply
    assert rt.Roundtable.command_in("nothing to do here") == ""
    assert rt.Roundtable.command_in("@Meowth !orders please") == "!orders please"


def test_r40_peer_name_and_outgoing(tmp_path):
    """R40: peer_name names other agents only, and outgoing() prefixes the peer mention."""
    table = make_rt(tmp_path)
    assert table.peer_name(11) == "Zapp"
    assert table.peer_name(44) is None
    assert table.peer_name(999) is None
    assert table.outgoing("Key", "Morning, Key") == "<@33> Morning, Key"


@pytest.mark.parametrize("reply,expected", [
    ('{"to": "Zapp", "text": "Morning Zapp"}', ("Zapp", "Morning Zapp")),
    ("PASS", None),
    ("not json at all", None),
    ('{"to": "Bogus", "text": "hi"}', None),
    ('{"to": "Meowth", "text": "hi me"}', None),
])
def test_r40_parse_start_rules(tmp_path, reply, expected):
    """R40: parse_start returns (peer, text) and None for PASS, bad JSON, unknown or own name."""
    assert make_rt(tmp_path).parse_start(reply) == expected


def test_r40_names_in_finds_meowth_any_case(tmp_path):
    """R40: names_in reports Meowth by its AGENTS spelling when named in any case."""
    assert "Meowth" in make_rt(tmp_path, me="Key").names_in("ok MEOWTH, go ahead")


@pytest.mark.parametrize("text", [
    "so meowth, how is the pot?", "what do you think, MEOWTH?", "Meowth and Claudia: thoughts on SPY?",
    "Meowth, why are all four funds down?", "MEOWTH !orders", "thanks Meowth: !stop please",
])
def test_r40_owner_message_naming_only_meowth_ignored_by_each_other_agent(tmp_path, text):
    """R40: Key, Zapp and NineS each ignore an owner message naming only Meowth (any case, any place, with Claudia or a count)."""
    for me in ("Key", "Zapp", "NineS"):
        assert decide(tmp_path, me, text).kind == "ignore", (me, text)
    mine = decide(tmp_path, "Meowth", text)
    if "!" in text:
        assert mine.kind == "command" and mine.command.startswith(text[text.index("!"):].split()[0])
    else:
        assert (mine.kind, mine.must_answer) == ("answer", True)


def test_r40_peer_message_naming_one_agent_reaches_only_that_agent(tmp_path):
    """R40: a peer post naming only Meowth is a peer_reply for Meowth alone; Meowth's own post naming Key reaches Key."""
    from_zapp = rt.Message(11, "Zapp", "Meowth, what do you hold?", True, FIXED_TS)
    assert make_rt(tmp_path, me="Key").decide(from_zapp).kind == "ignore"
    assert make_rt(tmp_path, me="NineS").decide(from_zapp).kind == "ignore"
    d = make_rt(tmp_path).decide(from_zapp)
    assert (d.kind, d.peer) == ("peer_reply", "Zapp")
    from_meowth = rt.Message(44, "Meowth", "Key, how are the groceries?", True, FIXED_TS)
    k = make_rt(tmp_path, me="Key").decide(from_meowth)
    assert (k.kind, k.peer) == ("peer_reply", "Meowth")
    assert make_rt(tmp_path, me="Zapp").decide(from_meowth).kind == "ignore"
    assert make_rt(tmp_path).decide(from_meowth).kind == "ignore"
