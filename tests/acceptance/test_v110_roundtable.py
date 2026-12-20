"""Meowth 1.1.0 visible acceptance tests: shared roundtable revision 2 (R40)."""
import ast
import hashlib
import itertools
import random
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pytest  # noqa: E402

from meowth import roundtable as rt  # noqa: E402
from meowth.commands import COMMAND_WORDS_MEOWTH  # noqa: E402

SECRET_ENV = (
    "ANTHROPIC_API_KEY", "AGENTS_CHANNEL_ID", "AGENT_PEERS", "CLAUDIA_BOT_USER_ID",
    "DISCORD_BOT_TOKEN", "MEOWTH_DISCORD_CHANNEL_ID", "MEOWTH_OWNER_USER_ID",
)
PINNED_SHA256 = "830eec19fd5d930288733a0e83eb4c36651561c91fd23e7dd12d3f6d5666e3fb"   # revision 4 (2026-12-09: "news" is a command word; Meowth 1.10.1)
OWNER = 1001
AGENTS_CH = 600
PEERS = {"Zapp": 1, "NineS": 2, "Key": 3, "Meowth": 4}
FIXED_TS = 1762873200.0  # 2025-11-11 15:00 UTC
MEOWTH_ROLE = "Jacob's stock-fund trading agent: monthly index-fund rebalance, practice or live pot, approvals"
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
                         now=lambda: FIXED_TS, rng=random.Random(7))


def from_owner(text):
    return rt.Message(OWNER, "Jacob", text, False, FIXED_TS)


def decide(tmp_path, me, text):
    return make_rt(tmp_path, me).decide(from_owner(text))


def test_r40_agents_lists_five_with_meowth_after_key():
    """R40: AGENTS has the five agents (revision 3 added Smith at the end), Meowth with its documented role right
    after Key."""
    names = list(rt.AGENTS)
    assert set(names) == {"Zapp", "NineS", "Key", "Meowth", "Smith"}
    assert len(names) == 5 and names[-1] == "Smith"
    assert names.index("Meowth") == names.index("Key") + 1
    assert rt.AGENTS["Meowth"] == MEOWTH_ROLE


def test_r40_everyone_words_and_counts_constants():
    """R40: EVERYONE_WORDS gains the 'all three/four of you' phrases and EVERYONE_COUNTS holds the call-outs."""
    assert tuple(rt.EVERYONE_WORDS) == ("everyone", "everybody", "all of you", "you all", "y'all",
                                        "you guys", "all three of you", "all four of you", "all five of you")
    assert tuple(rt.EVERYONE_COUNTS) == ("all three", "all four", "all five")
    assert rt.PASS == "PASS"
    assert rt.MAX_REPLIES_PER_DAY == 3
    assert rt.MAX_STARTS_PER_DAY == 1
    assert tuple(rt.START_WINDOW) == (9, 21)


def test_r40_orders_is_a_command_word():
    """R40: 'orders' is a roundtable command word and every Meowth command word is a roundtable command word."""
    assert isinstance(rt.COMMAND_WORDS, frozenset)
    assert "orders" in rt.COMMAND_WORDS
    assert COMMAND_WORDS_MEOWTH <= rt.COMMAND_WORDS
    assert rt.Roundtable.command_in("@Key !orders") == "!orders"
    assert rt.Roundtable.command_in("@Zapp !status please") == "!status please"


def test_r40_parse_peers_keeps_meowth_any_case():
    """R40: parse_peers keeps Meowth and maps any case to the AGENTS spelling."""
    assert rt.parse_peers("Zapp=1,NineS=2,Key=3,Meowth=4") == PEERS
    assert rt.parse_peers("meowth=4,KEY=3") == {"Meowth": 4, "Key": 3}


def test_r40_meowth_roundtable_is_enabled(tmp_path):
    """R40: Roundtable('Meowth', ...) with Meowth in the peers is enabled and knows its own id."""
    table = make_rt(tmp_path)
    assert table.enabled is True
    assert table.me_id == 4
    assert table.me == "Meowth"


def test_r40_name_addressed_whole_word_any_case_not_possessive():
    """R40: 'Meowth' addresses Meowth as a whole word in any case, but not as a possessive."""
    for text in ("Meowth, status?", "hey MEOWTH what now", "ok meowth: thoughts", "@Meowth !status"):
        assert rt.name_addressed("Meowth", text) is True, text
    for text in ("Meowth's funds look heavy", "Meowthy is not a name", "nobody is named here"):
        assert rt.name_addressed("Meowth", text) is False, text


def test_r40_owner_naming_meowth_must_answer(tmp_path):
    """R40: an owner message naming Meowth (any case) is an answer Meowth must give."""
    for text in ("Meowth, why are all three funds down?", "MEOWTH: how is the pot?"):
        d = decide(tmp_path, "Meowth", text)
        assert d.kind == "answer", text
        assert d.must_answer is True, text


def test_r40_possessive_does_not_address_meowth(tmp_path):
    """R40: an owner message with only the possessive "Meowth's" is unnamed, so Meowth may answer but need not."""
    d = decide(tmp_path, "Meowth", "how are Meowth's funds doing?")
    assert (d.kind, d.must_answer) == ("answer", False)


def test_r40_key_orders_goes_to_key_not_meowth(tmp_path):
    """R40: '@Key !orders' is a command for Key and is ignored by Meowth."""
    for_key = decide(tmp_path, "Key", "@Key !orders")
    assert for_key.kind == "command"
    assert for_key.command == "!orders"
    assert decide(tmp_path, "Meowth", "@Key !orders").kind == "ignore"


@pytest.mark.parametrize("me", ["Key", "Zapp", "NineS"])
@pytest.mark.parametrize("text", [
    "Meowth, how is the pot?", "MEOWTH: thoughts on SPY?", "hey meowth what now", "Meowth !status",
    "@Meowth !orders please",
])
def test_r40_other_agents_ignore_owner_message_naming_only_meowth(tmp_path, me, text):
    """R40: Key, Zapp and NineS ignore an owner message (question or command) that names only Meowth."""
    d = decide(tmp_path, me, text)
    assert d.kind == "ignore", (me, text)
    mine = decide(tmp_path, "Meowth", text)
    if "!" in text:
        assert mine.kind == "command" and mine.command.startswith(text[text.index("!"):].split()[0])
    else:
        assert (mine.kind, mine.must_answer) == ("answer", True)


def test_r40_unnamed_orders_command_is_ignored(tmp_path):
    """R40: an unnamed owner message containing '!orders' is ignored."""
    assert decide(tmp_path, "Meowth", "show me !orders").kind == "ignore"


def test_r40_all_three_inside_sentence_addresses_meowth_alone(tmp_path):
    """R40: 'all three' inside a sentence no longer addresses everyone or spreads a command."""
    assert decide(tmp_path, "Key", "Meowth, why are all three funds down?").kind == "ignore"
    assert decide(tmp_path, "Key", "Meowth, of all three, which is best?").kind == "ignore"
    assert decide(tmp_path, "Key", "Meowth !stop, sell all three, now").kind == "ignore"
    mine = decide(tmp_path, "Meowth", "Meowth !stop, sell all three, now")
    assert mine.kind == "command"
    assert mine.command.startswith("!stop")


def test_r40_all_four_call_out_spreads_command(tmp_path):
    """R40: a leading 'All four,' call-out addresses every agent, so its command reaches Key and Zapp."""
    for me in ("Key", "Zapp", "Meowth"):
        d = decide(tmp_path, me, "All four, !status please")
        assert d.kind == "command", me
        assert d.command.startswith("!status"), me


def test_r40_rules_block_roster_has_meowth(tmp_path):
    """R40: rules_block names Meowth in a roster of four and says 'his agents'."""
    block = make_rt(tmp_path).rules_block()
    for name in ("Zapp", "NineS", "Key", "Meowth"):
        assert name in block
    assert "his agents" in block


def test_r40_roundtable_copy_has_pinned_sha256():
    """R40: meowth/roundtable.py is byte-identical to revision 3 (pinned sha256)."""
    path = Path(rt.__file__)
    assert path.name == "roundtable.py" and path.parent.name == "meowth"
    assert hashlib.sha256(path.read_bytes()).hexdigest() == PINNED_SHA256


def test_r40_roundtable_imports_standard_library_only():
    """R40: the shared roundtable imports only the standard library and nothing from an agent package."""
    tree = ast.parse(Path(rt.__file__).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots = [alias.name.split(".")[0] for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "relative import in roundtable.py"
            roots = [(node.module or "").split(".")[0]]
        else:
            continue
        for root in roots:
            assert root == "__future__" or root in sys.stdlib_module_names, root
