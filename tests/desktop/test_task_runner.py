"""M2: website tasks run in the background; what you say meanwhile is triaged."""

import threading
import time

import pytest

from openjarvis.desktop.task_runner import WebTaskRunner, is_yes, triage


@pytest.mark.parametrize(
    "text, kind, busy, question, new, expected",
    [
        ("emergency stop", "emergency", True, True, False, "emergency"),
        ("stop", "stop", True, True, False, "stop"),
        ("cancel the order", "chat", True, False, False, "stop"),
        ("don't order it", "no", True, False, False, "stop"),
        ("the chicken one", "chat", True, True, False, "answer"),
        ("yes", "yes", True, True, False, "answer"),
        ("open youtube", "action", True, True, True, "new"),
        ("add a coke too", "chat", True, False, False, "change"),
        ("make it large", "chat", True, False, False, "change"),
        ("what's the weather", "action", True, False, True, "new"),
        ("tell me a joke", "chat", True, False, False, "new"),
        ("stop", "stop", False, False, False, "new"),  # nothing running: normal stop
    ],
)
def test_priority_triage(text, kind, busy, question, new, expected):
    assert (
        triage(text, kind=kind, web_busy=busy, web_question=question, new_request=new)
        == expected
    )


def test_is_yes():
    assert is_yes("yes, place it") and is_yes("go ahead") and not is_yes("no, don't")
    assert not is_yes("yes but wait")


def _runner(execute):
    said = []
    r = WebTaskRunner(execute, announce=said.append, answer_timeout=5)
    return r, said


def test_task_runs_in_background_and_questions_are_answered_from_outside():
    got = {}

    def execute(job, runner):
        io = runner.io(job, lambda t: False)
        got["choice"] = io.ask("Chicken or veg biryani?")
        got["ok"] = io.confirm("Order 1 chicken biryani for Rs 250.")
        io.say("Ordered.")

    r, said = _runner(execute)
    assert r.start("order biryani", "swiggy") == "started"
    for _ in range(100):  # the caller is free while the task waits
        if r.waiting:
            break
        time.sleep(0.01)
    assert r.waiting.text == "Chicken or veg biryani?" and r.busy
    assert r.answer("chicken")
    for _ in range(100):
        if r.waiting and r.waiting.kind == "confirm":
            break
        time.sleep(0.01)
    assert "Say yes" in r.waiting.text
    r.answer("yes, go ahead")
    assert r.wait_idle(5)
    assert got == {"choice": "chicken", "ok": True}
    assert "Ordered." in said and r.history[-1].status == "done"
    # questions were announced for the voice loop to speak
    assert [a[0] for a in said if isinstance(a, tuple)] == ["web_ask", "web_ask"]


def test_changes_reach_the_running_task_and_stop_cancels_it():
    seen = []
    started = threading.Event()

    def execute(job, runner):
        io = runner.io(job, lambda t: False)
        started.set()
        while not io.cancelled.is_set():
            seen.extend(io.inbox())
            time.sleep(0.01)
        job.status = "cancelled"

    r, _ = _runner(execute)
    r.start("order pizza", "swiggy")
    started.wait(2)
    r.tell("add a coke too")
    time.sleep(0.1)
    assert seen == ["add a coke too"]
    assert r.stop() and r.wait_idle(2)
    assert r.history[-1].status == "cancelled" and not r.busy


def test_second_task_is_queued_and_runs_after_the_first():
    order = []
    release = threading.Event()

    def execute(job, runner):
        order.append(job.goal)
        if job.goal == "first":
            release.wait(2)

    r, _ = _runner(execute)
    assert r.start("first", None) == "started"
    time.sleep(0.05)
    assert r.start("second", None) == "queued" and r.queued() == ["second"]
    assert "Next: second" in r.summary()
    release.set()
    assert r.wait_idle(3) and order == ["first", "second"]


def test_a_crashing_task_does_not_kill_the_worker():
    def execute(job, runner):
        if job.goal == "boom":
            raise RuntimeError("browser crashed")

    r, said = _runner(execute)
    r.start("boom", None)
    assert r.wait_idle(2)
    r.start("fine", None)
    assert r.wait_idle(2)
    assert [j.status for j in r.history] == ["failed", "done"]
    assert any("browser crashed" in s for s in said if isinstance(s, str))
