from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from ..calibration import DEFAULT_LPT_CODE, resolve_codes, run

ENTITIES = ["--subject", "01", "--session", "1", "--run", "1"]


@pytest.mark.parametrize(
    ("start", "end", "no_lpt", "expected"),
    [
        (None, None, False, (DEFAULT_LPT_CODE, DEFAULT_LPT_CODE)),
        (3, None, False, (3, 3)),
        (None, 7, False, (DEFAULT_LPT_CODE, 7)),
        (3, 7, False, (3, 7)),
        (3, 7, True, (None, None)),
        (None, None, True, (None, None)),
    ],
)
def test_resolve_codes(start, end, no_lpt, expected):
    """The end code defaults to the start code, which defaults to 5."""
    assert DEFAULT_LPT_CODE == 5
    assert resolve_codes(start, end, no_lpt) == expected


@pytest.mark.parametrize("option", ["--start-code", "--end-code"])
def test_codes_range(option):
    """Codes are 1 to 255, as for the calibration triggers."""
    result = CliRunner().invoke(run, [*ENTITIES, option, "0"])
    assert result.exit_code != 0
    assert "1<=x<=255" in result.output


@pytest.mark.parametrize("option", ["--start-code", "--end-code"])
def test_codes_require_entities(option):
    """The codes are only sent by the headless calibration, not by the GUI."""
    result = CliRunner().invoke(run, [option, "3"])
    assert result.exit_code != 0
    assert f"{option} requires --subject" in result.output


@pytest.fixture
def fake_eyelink(monkeypatch):
    """Replace Eyelink in the command: no tracker, window or parallel port."""
    pytest.importorskip("pylink")
    pytest.importorskip("psychopy")
    import eyelink_track.eye_link as eye_link_module

    state = SimpleNamespace(calls=[], outcome="ok")

    class FakeEyelink:
        def __init__(self, **kwargs):
            self.t0 = None
            self.win = SimpleNamespace(close=lambda: None)
            self._path = kwargs["pname"] / kwargs["final_fname"]
            state.calls.append(("real_port", kwargs["trigger"] is None))

        def calibrate(self, wait_for_trigger=False, start_code=None):
            state.calls.append(("calibrate", start_code))
            if state.outcome == "abort":  # Escape before the start trigger
                return False
            self.t0 = 0.0  # start trigger received
            if state.outcome == "error":
                raise RuntimeError("Tracker lost.")
            return True

        def start(self):
            state.calls.append(("start",))

        def stop(self):
            state.calls.append(("stop",))
            return self._path

        def close(self):
            state.calls.append(("close",))

        def send_code(self, code, event):
            state.calls.append((event, code))
            return 0.0

    monkeypatch.setattr(eye_link_module, "Eyelink", FakeEyelink)
    return state


@pytest.mark.parametrize(
    ("options", "start", "end"),
    [
        ([], 5, 5),
        (["--start-code", "3"], 3, 3),
        (["--end-code", "7"], 5, 7),
        (["--start-code", "3", "--end-code", "7"], 3, 7),
    ],
)
def test_codes_sent(tmp_path, fake_eyelink, options, start, end):
    """The start code goes with the calibration, the end code when closing."""
    args = [*ENTITIES, "--directory", str(tmp_path), *options]
    result = CliRunner().invoke(run, args, input="\n")
    assert result.exit_code == 0, result.output
    assert f"LPT codes: {start} at the start, {end} at the end." in result.output
    assert fake_eyelink.calls == [
        ("real_port", True),
        ("calibrate", start),
        ("start",),
        ("stop",),
        ("END_CODE", end),
    ]


def test_codes_not_sent_without_lpt(tmp_path, fake_eyelink):
    """With --no-lpt, no code is sent, even if given."""
    args = [*ENTITIES, "--directory", str(tmp_path), "--no-lpt", "--start-code", "3"]
    result = CliRunner().invoke(run, args, input="\n")
    assert result.exit_code == 0, result.output
    assert "not sent with --no-lpt" in result.output
    assert fake_eyelink.calls == [
        ("real_port", False),
        ("calibrate", None),
        ("start",),
        ("stop",),
    ]


def test_no_end_code_if_aborted(tmp_path, fake_eyelink):
    """Aborted before the start trigger: no start code, so no end code either."""
    fake_eyelink.outcome = "abort"
    result = CliRunner().invoke(run, [*ENTITIES, "--directory", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert fake_eyelink.calls == [("real_port", True), ("calibrate", 5), ("close",)]


def test_end_code_on_error(tmp_path, fake_eyelink):
    """The end code is still sent if the program stops on an error."""
    fake_eyelink.outcome = "error"
    result = CliRunner().invoke(run, [*ENTITIES, "--directory", str(tmp_path)])
    assert isinstance(result.exception, RuntimeError)
    assert fake_eyelink.calls[-1] == ("END_CODE", 5)
