import numpy as np
import pytest

from openjarvis.desktop.vision import Detection, Vision, main_object

cv2 = pytest.importorskip("cv2")


class FakeCamera:
    def __init__(self):
        self.closed = 0

    def snapshot(self):
        frame = np.zeros((480, 640, 3), dtype=np.uint8)
        frame[150:350, 250:400] = (0, 140, 255)  # an orange "bottle"
        return frame

    def close(self):
        self.closed += 1


class FakeDetector:
    def detect(self, frame):
        return [
            Detection("person", 0.9, (0, 0, 640, 480)),
            Detection("bottle", 0.8, (250, 150, 400, 350)),
        ]


class FakeBrain:
    def __init__(self, fail=False):
        self.fail = fail
        self.prompts = []

    def see(self, prompt, jpeg, *, system=""):
        self.prompts.append(prompt)
        assert jpeg[:2] == b"\xff\xd8"  # a real JPEG goes to the model
        if self.fail:
            raise RuntimeError("offline")
        return "That's a Milton steel water bottle."


def test_main_object_ignores_the_person():
    dets = FakeDetector().detect(None)
    assert main_object(dets, 640, 480).label == "bottle"


def test_identify_shows_the_object_in_the_hud_and_answers():
    events = []
    brain = FakeBrain()
    vision = Vision(
        brain, camera=FakeCamera(), detector=FakeDetector(), show=events.append
    )
    answer = vision.identify("Jarvis, what is this?")
    assert answer == "That's a Milton steel water bottle."
    assert "local detector thinks it is: bottle" in brain.prompts[0]
    shown = [e for e in events if e.get("phase") == "answer"][-1]
    assert shown["label"] == "bottle" and shown["image"].startswith(
        "data:image/jpeg;base64,"
    )
    assert "person" in shown["others"]
    # follow-up uses the same picture
    vision.ask("what is it used for?")
    assert "what is it used for?" in brain.prompts[-1]
    assert vision.recent()


def test_offline_falls_back_to_the_local_name():
    vision = Vision(FakeBrain(fail=True), camera=FakeCamera(), detector=FakeDetector())
    assert vision.identify().startswith("That looks like a bottle")


def test_voice_routes():
    from openjarvis.desktop.router import parse_rules

    for heard in [
        "Jarvis, what is this?",
        "what am I holding",
        "which fruit is this",
        "identify this object",
    ]:
        intent = parse_rules(heard)
        assert intent.action.name == "vision", heard
    assert (
        parse_rules("what is this error on my screen").action is None
        or parse_rules("what is this error on my screen").action.name != "vision"
    )
