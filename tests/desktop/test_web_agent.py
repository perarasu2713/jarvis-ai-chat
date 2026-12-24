# ruff: noqa: E501
"""Web agent: ordering flow, payment confirmation, secrets, cancel, rate limits; routing."""

from __future__ import annotations

import json
import threading

import pytest

from openjarvis.desktop.brain import CloudError
from openjarvis.desktop.router import parse_rules
from openjarvis.desktop.web_agent import (
    TaskIO,
    WebAgent,
    is_secret_field,
    needs_confirmation,
    site_from_text,
)


def el(i, text, tag="button", **kw):
    return {
        "id": i,
        "tag": tag,
        "role": "",
        "type": kw.get("type", ""),
        "text": text,
        "value": "",
        "hint": kw.get("hint", ""),
        "inview": True,
    }


PAGES = {
    "home": {
        "url": "https://www.swiggy.com",
        "title": "Swiggy",
        "text": "Order food online",
        "elements": [
            el(1, "Search for restaurant and food", tag="input"),
            el(2, "Sign in"),
        ],
    },
    "results": {
        "url": "https://www.swiggy.com/search?q=biryani",
        "title": "Search",
        "text": "Biryani Blues 4.3",
        "elements": [
            el(5, "Biryani Blues - Chicken Biryani ₹320", tag="a"),
            el(6, "Paradise Biryani ₹350", tag="a"),
        ],
    },
    "menu": {
        "url": "https://www.swiggy.com/restaurants/biryani-blues",
        "title": "Biryani Blues",
        "text": "Chicken Biryani 320",
        "elements": [el(8, "ADD"), el(9, "Checkout")],
    },
    "cart": {
        "url": "https://www.swiggy.com/checkout",
        "title": "Checkout",
        "text": "Chicken Biryani x1 Item total ₹320 To pay ₹352",
        "elements": [
            el(12, "Proceed to Pay"),
            el(13, "Card number", tag="input", hint="cc-number"),
        ],
    },
    "pay": {
        "url": "https://www.swiggy.com/payments",
        "title": "Payment",
        "text": "Pay using UPI",
        "elements": [el(20, "UPI ID", tag="input")],
    },
}
NEXT = {
    ("home", 1): "results",
    ("results", 5): "menu",
    ("menu", 9): "cart",
    ("cart", 12): "pay",
}


class FakeDriver:
    def __init__(self):
        self.page = "home"
        self.clicks, self.typed, self.started = [], [], False

    def start(self):
        self.started = True

    def goto(self, url):
        self.page = "home"

    def observe(self):
        return json.loads(json.dumps(PAGES[self.page]))

    def click(self, i):
        self.clicks.append((self.page, i))
        self.page = NEXT.get((self.page, i), self.page)

    def type(self, i, text, enter=False):
        self.typed.append((self.page, i, text))
        if enter:
            self.page = NEXT.get((self.page, i), self.page)

    def press(self, key):
        pass

    def scroll(self, d):
        pass

    def back(self):
        pass

    def wait(self, s):
        pass


class ScriptBrain:
    def __init__(self, steps):
        self.steps = list(steps)
        self.prompts = []
        self.cloud = [object()]

    def think_json(self, system, user, local=True):
        assert local is False  # the web agent never uses the weak local model
        self.prompts.append(user)
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return json.dumps(step)


def make_io(answers=(), confirms=()):
    answers, confirms = list(answers), list(confirms)
    log = {"asked": [], "confirmed": [], "said": [], "notes": []}

    def ask(q):
        log["asked"].append(q)
        return answers.pop(0) if answers else None

    def confirm(summary):
        log["confirmed"].append(summary)
        return confirms.pop(0) if confirms else False

    io = TaskIO(
        say=log["said"].append, ask=ask, confirm=confirm, note=log["notes"].append
    )
    return io, log


ORDER_STEPS = [
    {"action": "ask", "question": "What would you like to order?"},
    {"action": "type", "id": 1, "text": "chicken biryani", "enter": True},
    {"action": "click", "id": 5},
    {"action": "click", "id": 8},
    {"action": "click", "id": 9},  # Checkout -> code forces a confirmation
    {
        "action": "confirm",
        "summary": "One chicken biryani from Biryani Blues, total 352 rupees.",
        "id": 12,
    },
    {"action": "user_action", "say": "Please approve the UPI payment on your phone."},
    {
        "action": "done",
        "say": "Your biryani is ordered. It should arrive in about 35 minutes.",
    },
]


def test_full_order_asks_what_confirms_checkout_and_payment():
    driver = FakeDriver()
    io, log = make_io(answers=["Chicken biryani please", "done"], confirms=[True, True])
    out = WebAgent(
        ScriptBrain(ORDER_STEPS), driver, user_name="Perarasu", sleep=lambda s: None
    ).run("order biryani on swiggy", io, "https://www.swiggy.com")
    assert out.status == "done", out
    assert "biryani is ordered" in out.message
    assert log["asked"][0] == "What would you like to order?"
    assert driver.typed == [("home", 1, "chicken biryani")]
    assert ("menu", 9) in driver.clicks and ("cart", 12) in driver.clicks
    assert len(log["confirmed"]) == 2 and "352 rupees" in log["confirmed"][1]
    assert "UPI" in log["asked"][1]


def test_saying_no_never_clicks_pay():
    driver = FakeDriver()
    driver.page = "cart"
    steps = [
        {
            "action": "click",
            "id": 12,
            "summary": "Pay 352 rupees for one chicken biryani.",
        }
    ]
    io, log = make_io(confirms=[False])
    out = WebAgent(ScriptBrain(steps), driver, sleep=lambda s: None).run(
        "order biryani", io
    )
    assert out.status == "cancelled" and "Nothing was ordered" in out.message
    assert driver.clicks == []
    assert "352 rupees" in log["confirmed"][0]


def test_never_types_card_numbers_or_passwords():
    driver = FakeDriver()
    driver.page = "cart"
    steps = [
        {"action": "type", "id": 13, "text": "4111 1111 1111 1111"},
        {"action": "fail", "say": "stopped"},
    ]
    io, log = make_io(answers=["okay done"])
    WebAgent(ScriptBrain(steps), driver, sleep=lambda s: None).run("pay", io)
    assert driver.typed == []
    assert "card number" in log["asked"][0] and "yourself" in log["asked"][0]


def test_cancel_during_a_question():
    io, _ = make_io(answers=["cancel it"])
    out = WebAgent(
        ScriptBrain([{"action": "ask", "question": "Which restaurant?"}]),
        FakeDriver(),
        sleep=lambda s: None,
    ).run("order food", io)
    assert out.status == "cancelled"


def test_hud_stop_cancels_the_task():
    io, _ = make_io()
    io.cancelled.set()
    out = WebAgent(ScriptBrain([]), FakeDriver(), sleep=lambda s: None).run(
        "order food", io
    )
    assert out.status == "cancelled"


def test_when_nothing_changes_it_tells_the_model_then_asks_for_help():
    driver = FakeDriver()
    steps = [{"action": "scroll", "direction": "down"}] * 9
    brain = ScriptBrain(steps)
    io, log = make_io()
    out = WebAgent(brain, driver, sleep=lambda s: None).run("find something", io)
    assert "(NO visible change)" in brain.prompts[2]
    assert any("changed nothing" in p for p in brain.prompts)
    assert out.status == "cancelled" and "trouble" in log["asked"][0]


def test_waits_on_rate_limit_then_continues():
    waits = []
    steps = [
        CloudError("gemini HTTP 429 quota"),
        CloudError("gemini HTTP 429 quota"),
        {"action": "done", "say": "All done."},
    ]
    io, _ = make_io()
    out = WebAgent(ScriptBrain(steps), FakeDriver(), sleep=waits.append).run("x", io)
    assert out.status == "done" and waits == [4.0, 8.0]


def test_brain_offline_fails_politely():
    io, _ = make_io()
    out = WebAgent(
        ScriptBrain([CloudError("gemini unreachable")]),
        FakeDriver(),
        sleep=lambda s: None,
    ).run("x", io)
    assert out.status == "failed" and "online brain" in out.message


def test_page_text_is_described_as_data():
    brain = ScriptBrain([{"action": "done", "say": "ok"}])
    io, _ = make_io()
    WebAgent(brain, FakeDriver(), sleep=lambda s: None).run(
        "order biryani", io, "https://www.swiggy.com"
    )
    prompt = brain.prompts[0]
    assert (
        "[1] input" in prompt
        and "Search for restaurant and food" in prompt
        and "Task: order biryani" in prompt
    )


def test_brain_cloud_only_mode():
    from openjarvis.core.config import DesktopConfig
    from openjarvis.desktop.brain import Brain

    brain = Brain(DesktopConfig(), local_json=lambda p: "{}", env={})
    with pytest.raises(CloudError):
        brain.think_json("s", "u", local=False)
    assert brain.think_json("s", "u") == "{}"


@pytest.mark.parametrize(
    ("text", "yes"),
    [
        ("Proceed to Pay", True),
        ("Place Order", True),
        ("Pay ₹352", True),
        ("Buy Now", True),
        ("Checkout", True),
        ("Send", True),
        ("Add to cart", False),
        ("ADD", False),
        ("Chicken Biryani", False),
        ("Search", False),
    ],
)
def test_commit_buttons(text, yes):
    assert needs_confirmation({"text": text}) is yes


@pytest.mark.parametrize(
    ("field", "secret"),
    [
        ({"type": "password"}, True),
        ({"hint": "otp-input"}, True),
        ({"hint": "cc-number"}, True),
        ({"text": "Enter UPI PIN"}, True),
        ({"text": "CVV"}, True),
        ({"text": "Search for food"}, False),
        ({"text": "Delivery instructions"}, False),
    ],
)
def test_secret_fields(field, secret):
    assert is_secret_field(field) is secret


@pytest.mark.parametrize(
    ("said", "site"),
    [
        ("Jarvis, open Swiggy and order biryani for me", "swiggy"),
        ("Can you order some coffee for me from Zomato?", "zomato"),
        ("buy a phone case on amazon", "amazon"),
        ("book a movie ticket on bookmyshow", "bookmyshow"),
        ("Can you open Amazon and show some new products?", "amazon"),
        ("order groceries on blinkit", "blinkit"),
        ("order some food", None),
    ],
)
def test_router_sends_website_jobs_to_the_agent(said, site):
    intent = parse_rules(said)
    assert intent.kind == "action" and intent.action.name == "web_task", intent
    assert intent.action.params.get("site") == site
    assert site_from_text(said) == site


@pytest.mark.parametrize(
    "said",
    [
        "create file todo.txt with buy milk",
        "sort the array in ascending order",
        "open swiggy",
        "search google for biryani recipe",
        "remind me to order a cake",
        "play believer on youtube",
    ],
)
def test_router_leaves_other_commands_alone(said):
    intent = parse_rules(said)
    assert not (
        intent.kind == "action" and intent.action and intent.action.name == "web_task"
    ), intent


def test_assistant_hands_tasks_to_the_voice_loop(tmp_path):
    from openjarvis.core.config import DesktopConfig
    from openjarvis.desktop.assistant import DesktopAssistant
    from tests.desktop.test_desktop import Clock, FakeBridge

    desk = DesktopAssistant(
        DesktopConfig(), bridge=FakeBridge(tmp_path / "h"), log_path=None, clock=Clock()
    )
    reply = desk.handle("Jarvis, open Swiggy and order biryani for me")
    assert reply.kind == "task" and reply.action.params["site"] == "swiggy"
    assert "order biryani" in reply.text


def test_threading_event_default_is_per_task():
    a, b = (
        TaskIO(say=print, ask=lambda q: None, confirm=lambda s: False),
        TaskIO(say=print, ask=lambda q: None, confirm=lambda s: False),
    )
    a.cancelled.set()
    assert not b.cancelled.is_set() and isinstance(a.cancelled, type(threading.Event()))


def test_page_total_and_spoken_rupees():
    from openjarvis.cli._voice_chat import _speakable
    from openjarvis.desktop.web_agent import page_total

    assert page_total("Item total ₹320 Delivery ₹25 To pay ₹352") == "to pay 352 rupees"
    assert page_total("Grand Total Rs. 1,299") == "grand total 1299 rupees"
    assert page_total("nothing here") == ""
    assert (
        _speakable("Your total is ₹352, and Rs. 1,299 for the phone.")
        == "Your total is 352 rupees, and 1299 rupees for the phone."
    )


def test_payment_gate_mentions_the_total():
    driver = FakeDriver()
    driver.page = "cart"
    io, log = make_io(confirms=[False])
    WebAgent(
        ScriptBrain([{"action": "click", "id": 12}]), driver, sleep=lambda s: None
    ).run("order", io)
    assert "to pay 352 rupees" in log["confirmed"][0]


# ── v2: progress notes, change detection, follow-ups, switching, profile ──


class ClickCounterDriver(FakeDriver):
    """ADD only works with the alternate click (like some React buttons)."""

    def __init__(self):
        super().__init__()
        self.page = "menu"
        self.alt_clicks = []

    def click_alt(self, i):
        self.alt_clicks.append(i)
        if i == 8:
            PAGES["menu"]["text"] = "Chicken Biryani 320 | - 1 + | 1 item | VIEW CART"

    def click(self, i):
        self.clicks.append((self.page, i))  # normal click: nothing happens


def test_second_click_on_same_button_uses_another_way():
    old = PAGES["menu"]["text"]
    try:
        driver = ClickCounterDriver()
        brain = ScriptBrain(
            [
                {"action": "click", "id": 8},
                {"action": "click", "id": 8},
                {"action": "done", "say": "Added."},
            ]
        )
        io, _ = make_io()
        WebAgent(brain, driver, sleep=lambda s: None).run("add biryani", io)
        assert driver.clicks == [("menu", 8)] and driver.alt_clicks == [8]
        assert (
            "clicked a different way" in brain.prompts[2]
            and "(page changed)" in brain.prompts[2]
        )
    finally:
        PAGES["menu"]["text"] = old


def test_notes_are_kept_and_fed_back():
    brain = ScriptBrain(
        [
            {
                "action": "scroll",
                "direction": "down",
                "memo": "Added tomato 1kg. Next: onion.",
            },
            {"action": "done", "say": "ok"},
        ]
    )
    io, _ = make_io()
    WebAgent(brain, FakeDriver(), sleep=lambda s: None).run("groceries", io)
    assert "YOUR NOTES: Added tomato 1kg. Next: onion." in brain.prompts[1]


def test_follow_up_continues_on_the_same_page():
    driver = FakeDriver()
    agent = WebAgent(
        ScriptBrain(
            [{"action": "done", "say": "Tomato added.", "memo": "Tomato 1kg in cart."}]
        ),
        driver,
        sleep=lambda s: None,
    )
    io, _ = make_io()
    agent.run("order tomato on blinkit", io, "https://blinkit.com", site="blinkit")
    assert (
        agent.can_continue(None)
        and agent.can_continue("blinkit")
        and not agent.can_continue("swiggy")
    )
    driver.page = "cart"
    brain = ScriptBrain([{"action": "done", "say": "ok"}])
    agent.brain = brain
    agent.run(
        "add onion and go to payment",
        io,
        "https://blinkit.com",
        continue_task=True,
        site="blinkit",
    )
    assert driver.page == "cart"  # did not go back to the home page
    assert "continues an earlier task: order tomato on blinkit" in brain.prompts[0]
    assert "YOUR NOTES: Tomato 1kg in cart." in brain.prompts[0]


def test_answer_naming_another_site_switches_task():
    io, _ = make_io(answers=["No, open Swiggy and order a coffee instead"])
    out = WebAgent(
        ScriptBrain([{"action": "ask", "question": "What should I order on Zomato?"}]),
        FakeDriver(),
        sleep=lambda s: None,
    ).run("order food on zomato", io, site="zomato")
    assert out.status == "switch" and "Swiggy" in out.message


def test_delivery_area_is_remembered(tmp_path):
    from openjarvis.desktop.web_agent import WebProfile

    profile = WebProfile(tmp_path / "web.json", city="Chennai")
    brain = ScriptBrain(
        [
            {"action": "ask", "question": "What is your delivery area or pincode?"},
            {"action": "done", "say": "ok"},
        ]
    )
    io, _ = make_io(answers=["Velachery, Chennai 600042"])
    WebAgent(brain, FakeDriver(), sleep=lambda s: None, profile=profile).run(
        "order food", io
    )
    assert "city: Chennai" in brain.prompts[0]
    again = WebProfile(tmp_path / "web.json")
    assert again.data["delivery_area"] == "Velachery, Chennai 600042"
    assert "saved delivery area: Velachery" in again.describe()


def test_strong_models_first_for_websites():
    from openjarvis.core.config import DesktopConfig
    from openjarvis.desktop.brain import Brain

    used = []

    def opener(req, timeout):
        used.append(json.loads(req.data)["model"])
        import io as _io

        class R(_io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        return R(json.dumps({"choices": [{"message": {"content": "{}"}}]}).encode())

    cfg = DesktopConfig()
    cfg.brain_order = "groq"
    brain = Brain(cfg, env={"GROQ_API_KEY": "k"}, opener=opener)
    brain.cloud[0].model, brain.cloud[1].model = (
        "openai/gpt-oss-20b",
        "openai/gpt-oss-120b",
    )
    brain.think_json("s", "u", local=False, strong=True)
    assert used == ["openai/gpt-oss-120b"]
