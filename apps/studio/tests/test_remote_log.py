"""録画係: VRChat の output_log の読み取り。行は実際のログから、個人の ID と名前を作り物に置き換えたもの。"""
from datetime import datetime, timezone

from aegis.recorder import vrc_log

ME = "usr_11111111-1111-4111-8111-111111111111"
HOST = "usr_22222222-2222-4222-8222-222222222222"
WORLD = "wrld_00000000-0000-4000-8000-000000000001"
LOCATION = f"{WORLD}:06124~private({HOST})~canRequestInvite~region(jp)"

INVITE = (
    "2026.12.10 15:04:08 Debug      -  Received Notification: <Notification from username:ばれー太郎, "
    f"sender user id:{HOST} to {ME} of type: invite, id: not_00000000-0000-4000-8000-0000000000a1, "
    f"created at: 12/10/2026 06:04:08 UTC, details: {{{{worldId={LOCATION}, worldName=VRC Volleyball}}}}, "
    'type:invite, m seen:False, message: "">')
FRIEND_REQUEST = (
    "2026.10.30 22:05:34 Debug      -  Received Notification: <Notification from username:ばれー太郎, "
    f"sender user id:{HOST} to {ME} of type: friendRequest, id: frq_00000000-0000-4000-8000-0000000000b2, "
    'created at: 10/30/2026 13:05:34 UTC, details: {{}}, type:friendRequest, m seen:False, message: "">')
SYSTEM = (
    "2026.12.10 14:13:36 Debug      -  Received Notification: <Notification from username:System, "
    f"sender user id:vF8OwsCETo to {ME} of type: message, id: not_00000000-0000-4000-8000-0000000000c3, "
    'created at: 12/10/2026 05:13:36 UTC, details: {{}}, type:message, m seen:False, message: "Hello, world">')
# 受けた通知を消すときの行（招待そのものではない）
REMOVED = INVITE.replace("Received Notification: ", "Remove notification from AllTime notifications:")
LOGIN = ("2026.12.10 15:15:58 Debug      -  [Authentication - ÌÎÍÏ] Preforming post login checks for "
         f"rec-staff ({ME})")
JOINING = f"2026.12.10 15:04:34 Debug      -  [Behaviour] Joining {LOCATION}"
ENTERING = "2026.12.10 15:04:34 Debug      -  [Behaviour] Entering Room: VRC Volleyball"
JOINED_HOST = f"2026.12.10 15:04:48 Debug      -  [Behaviour] OnPlayerJoined ばれー太郎 ({HOST})"
JOINED_ME = f"2026.12.10 15:04:48 Debug      -  [Behaviour] OnPlayerJoined rec-staff ({ME})"
STREAMING = "2026.12.10 14:29:30 Debug      -  [VRC_Camera]Toggle: Streaming"


def test_invite_has_sender_and_full_location():
    e = vrc_log.parse(INVITE)
    assert e == vrc_log.Notification(
        kind="invite", sender_name="ばれー太郎", sender_id=HOST,
        id="not_00000000-0000-4000-8000-0000000000a1",
        created_at=datetime(2026, 12, 10, 6, 4, 8, tzinfo=timezone.utc),
        location=LOCATION, world_name="VRC Volleyball")
    assert vrc_log.split_location(e.location) == (WORLD, f"06124~private({HOST})~canRequestInvite~region(jp)")


def test_other_notifications():
    fr = vrc_log.parse(FRIEND_REQUEST)
    assert (fr.kind, fr.sender_name, fr.sender_id, fr.location) == ("friendRequest", "ばれー太郎", HOST, None)
    sysmsg = vrc_log.parse(SYSTEM)  # 本文に「, 」があっても読める
    assert (sysmsg.kind, sysmsg.sender_name) == ("message", "System")
    assert vrc_log.parse(REMOVED) is None


def test_name_with_comma_and_world_name_with_comma():
    line = INVITE.replace("username:ばれー太郎,", "username:a, b,").replace("worldName=VRC Volleyball",
                                                                         "worldName=Gym, Court 2")
    e = vrc_log.parse(line)
    assert (e.sender_name, e.world_name, e.location) == ("a, b", "Gym, Court 2", LOCATION)


def test_room_and_players():
    assert vrc_log.parse(JOINING) == vrc_log.Joining(LOCATION)
    assert vrc_log.parse(ENTERING) == vrc_log.EnteringRoom("VRC Volleyball")
    assert vrc_log.parse(JOINED_ME) == vrc_log.PlayerJoined("rec-staff", ME)
    assert vrc_log.parse("2026.10.30 22:08:00 Debug      -  [Behaviour] OnPlayerJoined 名前 だけ") == \
        vrc_log.PlayerJoined("名前 だけ", None)
    assert vrc_log.parse(LOGIN) == vrc_log.Login("rec-staff", ME)
    assert vrc_log.parse(STREAMING) == vrc_log.CameraStreaming()
    assert vrc_log.parse("2026.12.10 15:04:34 Debug      -  [Behaviour] Successfully joined room") is None
    assert vrc_log.line_time(JOINING) == datetime(2026, 12, 10, 15, 4, 34)


def test_last_login():
    assert vrc_log.last_login([ENTERING, LOGIN, JOINED_ME]) == vrc_log.Login("rec-staff", ME)
    assert vrc_log.last_login([ENTERING]) is None


def test_latest_log_by_name(tmp_path):
    assert vrc_log.latest_log(tmp_path) is None
    for name in ("output_log_2026-12-10_14-50-55.txt", "output_log_2026-12-10_15-04-24.txt", "other.txt"):
        (tmp_path / name).write_text("")
    assert vrc_log.latest_log(tmp_path).name == "output_log_2026-12-10_15-04-24.txt"


def test_tail_reads_appended_lines_and_follows_new_log(tmp_path):
    first = tmp_path / "output_log_2026-12-10_15-00-00.txt"
    first.write_text(INVITE + "\n", encoding="utf-8")
    tail = vrc_log.Tail(tmp_path)  # すでにある行は読まない
    assert tail.read() == []
    with first.open("a", encoding="utf-8") as f:
        f.write(ENTERING + "\n" + JOINED_HOST[:30])  # 最後の行は書きかけ
    assert tail.read() == [ENTERING]
    with first.open("a", encoding="utf-8") as f:
        f.write(JOINED_HOST[30:] + "\n")
    assert tail.read_events() == [vrc_log.PlayerJoined("ばれー太郎", HOST)]
    # VRChat を起動し直すと新しいログができる。前のログの書き残しを読んでから、新しい方を頭から読む
    with first.open("a", encoding="utf-8") as f:
        f.write(STREAMING + "\n")
    (tmp_path / "output_log_2026-12-10_15-10-00.txt").write_text(LOGIN + "\n" + JOINING + "\n", encoding="utf-8")
    assert tail.read() == [STREAMING, LOGIN, JOINING]


def test_tail_from_start(tmp_path):
    (tmp_path / "output_log_2026-12-10_15-00-00.txt").write_text(INVITE + "\n", encoding="utf-8")
    assert [e.kind for e in vrc_log.Tail(tmp_path, from_end=False).read_events()] == ["invite"]


def test_tail_without_logs(tmp_path):
    tail = vrc_log.Tail(tmp_path / "none")
    assert tail.read() == []
