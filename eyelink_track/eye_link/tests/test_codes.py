"""Start and end codes on the calibration trigger port, without display or port."""

import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from .. import EyeLink as eyelink_module
from ..EyeLink import Eyelink
from ..EyeLinkCoreGraphicsPsychoPy import EyeLinkCoreGraphicsPsychoPy
from ..mock import TimingLog


class _PulseTrigger:
    """Like stimuli's ParallelPortTrigger: a code sent during a pulse is dropped."""

    def __init__(self, delay=0.05):
        self._executor = ThreadPoolExecutor(max_workers=1)
        self._future = None
        self._delay = delay
        self.sent = []

    def signal(self, value):
        if self._future is not None and not self._future.done():
            return  # stimuli warns and ignores it
        self.sent.append(value)
        self._future = self._executor.submit(time.sleep, self._delay)


def test_send_code_waits_for_previous_pulse():
    """A code right after another one (e.g. the --loopback TTL) is not dropped."""
    genv = EyeLinkCoreGraphicsPsychoPy.__new__(EyeLinkCoreGraphicsPsychoPy)
    genv._trigger = _PulseTrigger()
    genv._trigger.signal(1)
    genv.sendCode(5)
    assert genv._trigger.sent == [1, 5]


@pytest.mark.parametrize("start_code", [None, 7])
def test_start_code(monkeypatch, start_code):
    """The start code is sent right after the start trigger and logged in the EDF."""
    messages, sent = [], []
    timing = TimingLog()
    eye_link = Eyelink.__new__(Eyelink)
    eye_link._timing = timing
    eye_link.t0 = None
    eye_link.el_tracker = SimpleNamespace(sendMessage=messages.append)
    eye_link.genv = SimpleNamespace(
        sendCode=lambda code: sent.append(code) or time.perf_counter(),
        setTimeZero=lambda t0: None,
        setIgnoredKeys=lambda keys: None,
        flashPhotodiode=lambda: None,
    )
    monkeypatch.setattr(eyelink_module, "wait_for_start", lambda **kwargs: "key")
    monkeypatch.setattr(eyelink_module, "clearEvents", lambda: None)
    assert eye_link.wait_for_trigger(ttl_pin=None, start_code=start_code) == "key"
    assert messages[0].startswith("START_TRIGGER KEY T_REL_MS=0.000")
    events = [event for _, event, _ in timing.sorted_rows()]
    if start_code is None:
        assert sent == []
        assert len(messages) == 1
        assert "START_CODE" not in events
        return
    assert sent == [start_code]
    assert messages[1].startswith(f"START_CODE {start_code} T_REL_MS=")
    assert events.index("START_TRIGGER") < events.index("START_CODE")
    # sent on the port before anything else happens after the trigger
    t_rel = float(messages[1].split("T_REL_MS=")[1])
    assert 0 <= t_rel < 50


def test_send_code_logs_event():
    """send_code logs the event and code in the timing log, e.g. END_CODE."""
    timing = TimingLog()
    eye_link = Eyelink.__new__(Eyelink)
    eye_link._timing = timing
    sent = []
    eye_link.genv = SimpleNamespace(
        sendCode=lambda code: sent.append(code) or time.perf_counter()
    )
    eye_link.send_code(9, "END_CODE")
    assert sent == [9]
    assert [(event, fields) for _, event, fields in timing.rows] == [
        ("END_CODE", {"code": 9})
    ]
