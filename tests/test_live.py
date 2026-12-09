from fastapi.testclient import TestClient

from conftest import ORIGIN, login


def ws_client(app, state, email):
    c = TestClient(app, base_url=ORIGIN)
    csrf = login(c, state, email)
    c.headers.update({"Origin": ORIGIN, "X-CSRF-Token": csrf})
    return c, csrf


def recv_until(ws, t, limit=20):
    for _ in range(limit):
        m = ws.receive_json()
        if m["t"] == t:
            return m
    raise AssertionError(f"no {t}")


def test_show_follow_chat_and_comments(app, state):
    ute, cu = ws_client(app, state, "ute@example.org")
    bea, cb = ws_client(app, state, "bea@example.org")
    with ute.websocket_connect("/ws", headers={"Origin": ORIGIN}) as wu, \
         bea.websocket_connect("/ws", headers={"Origin": ORIGIN}) as wb:
        wu.send_json({"csrf": cu})
        wb.send_json({"csrf": cb})
        recv_until(wu, "shows")
        recv_until(wb, "shows")
        wu.send_json({"t": "show.start"})
        joined = recv_until(wu, "show.joined")
        sid = joined["show"]
        shows = recv_until(wb, "shows")
        assert shows["shows"][0]["presenter"] == "Ute"

        wb.send_json({"t": "show.join", "show": sid})
        j = recv_until(wb, "show.joined")
        assert j["role"] == "watcher"
        bea_conn = j["conn"]

        # watcher cannot steer
        wb.send_json({"t": "show.state", "view": "photo", "photo": 2})
        wu.send_json({"t": "show.state", "view": "photo", "photo": 3, "next": 4})
        st = recv_until(wb, "show.state")
        assert st["photo"] == 3 and st["next"] == 4

        # chat in a show is tagged with the presenter's photo
        wb.send_json({"t": "chat", "text": "Schönes Foto!"})
        msg = recv_until(wu, "chat")
        assert msg["photo"] == 3 and msg["name"] == "Bea"   # single device: no number
        mid = msg["id"]

        # only the author edits/deletes
        wu.send_json({"t": "chat.delete", "id": mid})
        wb.send_json({"t": "chat.edit", "id": mid, "text": "Sehr schönes Foto!"})
        m = recv_until(wu, "chat")
        assert m["text"] == "Sehr schönes Foto!" and m["edited"]
        wb.send_json({"t": "chat.delete", "id": mid})
        m = recv_until(wu, "chat")
        assert m["deleted"] and m["text"] is None
        assert state.db.q1("SELECT body FROM chat_msg WHERE id=?", (mid,))["body"] is None

        # it shows up as a comment on photo 3
        com = ute.get("/api/photo/3").json()["comments"]
        assert com[0]["deleted"] and com[0]["author"] == "bea@example.org"

        # hand over, then end by the new presenter
        wu.send_json({"t": "show.handover", "to": bea_conn})
        mem = recv_until(wb, "show.members")
        while mem["presenter"] != "bea@example.org":
            mem = recv_until(wb, "show.members")
        wb.send_json({"t": "show.end"})
        assert recv_until(wu, "show.ended")["show"] == sid


def test_comment_outside_show_needs_photo(app, state):
    ute, cu = ws_client(app, state, "ute@example.org")
    with ute.websocket_connect("/ws", headers={"Origin": ORIGIN}) as w:
        w.send_json({"csrf": cu})
        recv_until(w, "shows")
        w.send_json({"t": "chat", "text": "lost"})           # no show, no photo: dropped
        w.send_json({"t": "chat", "photo": 1, "text": "Kommentar"})
        m = recv_until(w, "chat")
        assert m["photo"] == 1 and m["show"] is None and m["text"] == "Kommentar"
    assert state.db.q1("SELECT count(*) FROM chat_msg")[0] == 1


def test_presenter_disconnect_allows_takeover(app, state):
    ute, cu = ws_client(app, state, "ute@example.org")
    bea, cb = ws_client(app, state, "bea@example.org")
    with bea.websocket_connect("/ws", headers={"Origin": ORIGIN}) as wb:
        wb.send_json({"csrf": cb})
        with ute.websocket_connect("/ws", headers={"Origin": ORIGIN}) as wu:
            wu.send_json({"csrf": cu})
            wu.send_json({"t": "show.start"})
            sid = recv_until(wu, "show.joined")["show"]
            wb.send_json({"t": "show.join", "show": sid})
            recv_until(wb, "show.joined")
        mem = recv_until(wb, "show.members")
        while not mem["presenter_gone"]:
            mem = recv_until(wb, "show.members")
        wb.send_json({"t": "show.takeover"})
        mem = recv_until(wb, "show.members")
        assert mem["presenter"] == "bea@example.org" and not mem["presenter_gone"]


def test_same_person_presents_on_one_device_and_watches_on_another(app, state):
    phone, cp = ws_client(app, state, "ute@example.org")
    tv, ct = ws_client(app, state, "ute@example.org")
    with phone.websocket_connect("/ws", headers={"Origin": ORIGIN}) as wp, \
         tv.websocket_connect("/ws", headers={"Origin": ORIGIN}) as wt:
        wp.send_json({"csrf": cp})
        wt.send_json({"csrf": ct})
        phone_conn = recv_until(wp, "hello")["conn"]
        tv_conn = recv_until(wt, "hello")["conn"]
        assert phone_conn != tv_conn
        wp.send_json({"t": "show.start"})
        sid = recv_until(wp, "show.joined")["show"]
        shows = recv_until(wt, "shows")
        while not shows["shows"]:
            shows = recv_until(wt, "shows")
        assert shows["shows"][0]["presenter_conn"] == phone_conn   # the TV is offered to watch
        wt.send_json({"t": "show.join", "show": sid})
        assert recv_until(wt, "show.joined")["role"] == "watcher"
        wt.send_json({"t": "show.state", "view": "photo", "photo": 2})   # the TV cannot steer
        wp.send_json({"t": "show.state", "view": "photo", "photo": 5})
        assert recv_until(wt, "show.state")["photo"] == 5
        # one login, two devices (maybe two guests): chat names get a device number
        wt.send_json({"t": "chat", "text": "vom Fernseher"})
        m = recv_until(wp, "chat")
        assert m["name"] == "Ute (2)" and m["device"] == 2
        wp.send_json({"t": "chat", "text": "vom Handy"})
        m = recv_until(wt, "chat")
        while m["text"] != "vom Handy":   # the TV first gets its own message back
            m = recv_until(wt, "chat")
        assert m["name"] == "Ute (1)"
        com = phone.get("/api/photo/5").json()["comments"]
        assert [c["author_name"] for c in com] == ["Ute (2)", "Ute (1)"]


def test_presenting_device_gets_role_back_after_reconnect(app, state):
    ute, cu = ws_client(app, state, "ute@example.org")
    bea, cb = ws_client(app, state, "bea@example.org")
    with bea.websocket_connect("/ws", headers={"Origin": ORIGIN}) as wb:
        wb.send_json({"csrf": cb})
        with ute.websocket_connect("/ws", headers={"Origin": ORIGIN}) as wu:
            wu.send_json({"csrf": cu})
            wu.send_json({"t": "show.start"})
            sid = recv_until(wu, "show.joined")["show"]
            wb.send_json({"t": "show.join", "show": sid})
            recv_until(wb, "show.joined")
        with ute.websocket_connect("/ws", headers={"Origin": ORIGIN}) as wu2:   # network hiccup
            wu2.send_json({"csrf": cu})
            wu2.send_json({"t": "show.join", "show": sid, "resume": True})
            assert recv_until(wu2, "show.joined")["role"] == "presenter"
            wu2.send_json({"t": "show.state", "view": "photo", "photo": 4})
            assert recv_until(wb, "show.state")["photo"] == 4
