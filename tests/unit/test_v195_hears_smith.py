"""1.9.5: Meowth hears Smith, the security agent, in #break_room and sees Smith's seat in #meeting_room."""
from meowth import partners, roundtable

SMITH = 1580000000000000001
PEERS = "Zapp=1562715696532693074,NineS=1563427933765378098,Key=1564195028811915327,Meowth=1570271772153086002"


def test_break_room_keeps_smith_on_the_peer_list_and_hears_smith(tmp_path):
    peers = roundtable.parse_peers(PEERS + f",Smith={SMITH}")
    assert peers["Smith"] == SMITH and roundtable.REVISION >= 3   # 4 since 1.10.1
    rt = roundtable.Roundtable("Meowth", 42, peers, 555, str(tmp_path))
    assert rt.peer_name(SMITH) == "Smith"
    msg = roundtable.Message(SMITH, "Smith", "<@1570271772153086002> Your .env file is readable by every user.",
                             is_bot=True)
    assert rt.decide(msg).kind == "peer_reply"


def test_meeting_room_has_smiths_seat():
    assert partners.REVISION == 3 and partners.AGENTS[-1] == "Smith"
    assert "Smith" not in partners.TRADERS and "does not trade" in partners.ROLES["Smith"]
