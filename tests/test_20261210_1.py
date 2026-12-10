"""2026.12.10.1: a click answers only the question it was shown for (labt .24's panel body; ADOPTING_LABT.md 5.3,
6.1, 10.3). From 2026.12.10.4 through labt's goahead (white paper 11): each question has an id (question.json, and in
state.json for the panels); an answer names it (answer.json) and one for another question is refused, or, written
behind the check's back, never taken for the question waiting. The session window, the browser panels, the Tk panel
and the chat's confirm send the id they showed."""
import http.client
import json
import threading
import time

import pytest

from phenom_translator import api, config, facility_session, fake, runner, store, webpanel

_SEEN: dict = {}
IMG = {"kind": "image", "acquire": {"size_px": [128, 128], "frames": 1}}


def _asked(f, n, timeout=20, seen=None):
    """The n-th question asked (its state), each with a new id."""
    seen = seen if seen is not None else _SEEN.setdefault(str(f), [])
    st = {}
    end = time.time() + timeout
    while time.time() < end:
        st = store.read_json(f / "state.json")
        qid = st.get("question_id")
        if st.get("state") == "awaiting_confirmation" and qid:
            if qid not in seen:
                seen.append(qid)
            if len(seen) >= n and seen[n - 1] == qid:
                return st
        if st.get("state") in runner.FINAL:
            break
        time.sleep(0.05)
    raise AssertionError(st)


def _final(f, timeout=30):
    end = time.time() + timeout
    st = {}
    while time.time() < end:
        st = store.read_json(f / "state.json")
        if st.get("state") in runner.FINAL:
            return st
        time.sleep(0.05)
    raise AssertionError(st)


@pytest.fixture
def req(monkeypatch):
    """A request of two studies, each asked for (PHNT_CONFIRM=study), run in a thread."""
    monkeypatch.setenv("PHNT_CONFIRM", "never")
    v = api.validate({"a": IMG, "b": IMG})
    assert v["a"]["ok"] and v["b"]["ok"], v
    monkeypatch.setenv("PHNT_CONFIRM", "study")
    fake.set_state(acq_time_s=0.05)
    out = api.run_studies({"a": IMG, "b": IMG})
    assert out["ok"], out
    f = config.out_dir() / out["request"]
    yield f
    api.cancel(f.name, by="test")


def test_an_answer_for_another_question_is_refused_and_the_right_one_runs(req):
    st = _asked(req, 1)
    q1 = st["question_id"]
    assert store.read_json(req / "question.json")["id"] == q1          # labt's question file
    r = api.confirm(req.name, "yes", by="panel", question_id="000000")
    assert not r["ok"] and "the question changed since it was shown" in r["error"]
    assert not (req / "answer.json").exists()
    assert api.confirm(req.name, "yes", by="panel", question_id=q1)["ok"]
    q2 = _asked(req, 2)["question_id"]
    assert q2 != q1
    assert not api.confirm(req.name, "yes", by="panel", question_id=q1)["ok"]     # the first one's id: refused
    assert api.confirm(req.name, "yes", by="chat")["ok"]          # the chat without an id: the question waiting
    st = _final(req)
    assert st["state"] == "done", st
    c = store.read_json(req / "results.json")["confirmations"]
    assert [x["answer"] for x in c] == ["yes", "yes"] and [x["by"] for x in c] == ["the panel", "the chat"]
    assert [x["question"] for x in c] == [q1, q2]


def test_the_runner_never_takes_an_answer_given_for_the_question_before(req):
    q1 = _asked(req, 1)["question_id"]
    assert api.confirm(req.name, "yes", question_id=q1)["ok"]
    q2 = _asked(req, 2)["question_id"]
    store.write_json(req / "answer.json", {"id": q1, "answer": "yes", "answered_in": "a late click"})
    time.sleep(1.0)
    st = store.read_json(req / "state.json")
    assert st["state"] == "awaiting_confirmation" and st["question_id"] == q2      # not taken for question 2
    assert api.confirm(req.name, "no", question_id=q2)["ok"]
    st = _final(req)
    assert st["state"] == "not_confirmed" and "answered No" in json.dumps(st), st      # No: nothing ran


def test_the_session_window_and_its_browser_panel_send_the_question_shown(req):
    p = facility_session.Panel(0.2)
    try:
        q1 = _asked(req, 1)["question_id"]
        rv = {}
        for _ in range(100):
            rv = p.view()["request"]
            if rv.get("question_id") == q1:
                break
            time.sleep(0.05)
        assert rv["question_id"] == q1 and rv["can_answer"]
        stale = dict(rv, question_id="000000")
        r = p.answer(req.name, True, stale)                       # labt: the request it showed, as body
        assert r and not r["ok"] and "the question changed" in r["error"]
        assert p.answer(req.name, True, rv) is None               # None: answered
        q2 = _asked(req, 2)["question_id"]
        assert p.answer(req.name, False, {"request": req.name, "yes": False, "question_id": q2}) is None
        assert _final(req)["state"] == "not_confirmed"
    finally:
        p.close()


def test_the_local_page_gets_the_refusal(req):
    from phenom_translator import panel
    src = panel.Local(0.2)
    httpd = webpanel.make_server(src, 0)
    threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    try:
        q1 = _asked(req, 1)["question_id"]
        port = httpd.server_address[1]
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        h = {"Host": f"127.0.0.1:{port}", "Origin": f"http://127.0.0.1:{port}", "X-Phnt": "1",
             "Content-Type": "application/json"}
        c.request("POST", f"/answer?k={httpd.key}", body=json.dumps({"request": req.name, "yes": True,
                                                                     "question_id": "000000"}), headers=h)
        r = c.getresponse()
        a = json.loads(r.read())
        assert r.status == 200 and a["ok"] is False and "the question changed" in a["error"]
        c.request("POST", f"/answer?k={httpd.key}", body=json.dumps({"request": req.name, "yes": True,
                                                                     "question_id": q1}), headers=h)
        r = c.getresponse()
        assert json.loads(r.read())["ok"] is True
        _asked(req, 2)
        c.close()
    finally:
        httpd.shutdown()
        httpd.server_close()
        src.close()


def test_the_page_and_the_tk_panel_send_the_number():
    assert "question_id: questionId" in webpanel.PAGE and "questionId = q.question_id" in webpanel.PAGE
    from pathlib import Path
    src = (Path(webpanel.__file__).parent / "panel.py").read_text(encoding="utf-8")
    assert 'src.answer(state["request"], yes, state.get("question_id"))' in src
