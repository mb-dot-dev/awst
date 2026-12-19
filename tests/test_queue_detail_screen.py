"""Tests for the SQS queue detail screen."""

import contextlib
from datetime import UTC, datetime, timedelta
import threading
from typing import TYPE_CHECKING, Self

import pytest
from textual.app import App
from textual.widgets import Static
from textual.worker import WorkerFailed

from awst.aws.models import AwsError, QueueNotFoundError
from awst.screens.confirm import ConfirmScreen
from awst.screens.queue_detail import QueueDetailScreen
from tests.fakes import FakeSqsGateway, make_queue_detail

if TYPE_CHECKING:
    from textual.pilot import Pilot

URL = "https://sqs.eu-west-1.amazonaws.com/123456789012/orders"


class DetailScreenApp(App[None]):
    """Minimal harness that opens the queue detail screen over a placeholder base screen."""

    def __init__(
        self: Self, gateway: FakeSqsGateway, refresh_interval: float = 3600, clock: FakeClock | None = None
    ) -> None:
        super().__init__()
        self.gateway = gateway
        self.refresh_interval = refresh_interval
        self.clock = clock or FakeClock()

    def on_mount(self: Self) -> None:
        screen = QueueDetailScreen(
            self.gateway, "orders", URL, refresh_interval=self.refresh_interval, clock=self.clock.now
        )
        self.push_screen(screen)


class FakeClock:
    """A clock tests move forward by hand."""

    def __init__(self: Self) -> None:
        self.current = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)

    def now(self: Self) -> datetime:
        return self.current

    def advance(self: Self, seconds: float) -> None:
        self.current += timedelta(seconds=seconds)


async def _settle(app: App[None]) -> None:
    """Wait for the fetch worker and let its messages be processed."""
    await app.workers.wait_for_complete()


def _text(app: App[None], widget_id: str) -> str:
    return str(app.screen.query_one(f"#{widget_id}", Static).content)


def _setting(app: App[None], label: str) -> str:
    lines = [line for line in _text(app, "settings").splitlines() if line.startswith(label)]
    assert lines, f"no {label!r} line in settings"
    return lines[0][len(label) :].strip()


def _record(monkeypatch: pytest.MonkeyPatch, method: str) -> list[str]:
    recorded: list[str] = []

    def record(self: App[None], text: str, **kwargs: object) -> None:
        recorded.append(text)

    monkeypatch.setattr(App, method, record)
    return recorded


async def _loaded(app: App[None], pilot: Pilot[None]) -> None:
    await _settle(app)
    await pilot.pause()


@pytest.mark.asyncio
async def test_counts_and_settings_render() -> None:
    gateway = FakeSqsGateway()
    app = DetailScreenApp(gateway)

    async with app.run_test() as pilot:
        await _loaded(app, pilot)
        counts = _text(app, "counts")
        settings = _text(app, "settings")

        assert "12,408" in counts
        assert "230" in counts
        for expected in (
            "Standard",
            "30s",
            "4 days",
            "20s",
            "256.0 KB",
            "SSE-SQS",
            "orders-dlq (after 5 receives)",
            URL,
        ):
            assert expected in settings
        assert app.screen.sub_title == "orders"
        assert gateway.get_calls == [URL]


@pytest.mark.asyncio
async def test_standard_queue_shows_dash_for_dedup() -> None:
    app = DetailScreenApp(FakeSqsGateway())

    async with app.run_test() as pilot:
        await _loaded(app, pilot)

        assert _setting(app, "Dedup") == "—"


@pytest.mark.asyncio
async def test_fifo_queue_shows_dedup_on() -> None:
    detail = make_queue_detail("orders.fifo", content_based_dedup=True)
    app = DetailScreenApp(FakeSqsGateway(details=[detail]))

    async with app.run_test() as pilot:
        await _loaded(app, pilot)

        assert _setting(app, "Dedup") == "on"
        assert _setting(app, "Type") == "FIFO"


@pytest.mark.asyncio
async def test_no_dead_letter_shows_dash() -> None:
    detail = make_queue_detail(dead_letter_arn=None, max_receive_count=None)
    app = DetailScreenApp(FakeSqsGateway(details=[detail]))

    async with app.run_test() as pilot:
        await _loaded(app, pilot)

        assert _setting(app, "Dead-letter") == "—"


@pytest.mark.asyncio
async def test_unencrypted_queue_shows_dash() -> None:
    app = DetailScreenApp(FakeSqsGateway(details=[make_queue_detail(encryption="")]))

    async with app.run_test() as pilot:
        await _loaded(app, pilot)

        assert _setting(app, "Encryption") == "—"


@pytest.mark.asyncio
async def test_first_load_shows_no_delta() -> None:
    app = DetailScreenApp(FakeSqsGateway())

    async with app.run_test() as pilot:
        await _loaded(app, pilot)
        counts = _text(app, "counts")

        assert "(+" not in counts
        assert "(\u2212" not in counts


@pytest.mark.asyncio
async def test_c_copies_url(monkeypatch: pytest.MonkeyPatch) -> None:
    copied = _record(monkeypatch, "copy_to_clipboard")
    _record(monkeypatch, "notify")
    app = DetailScreenApp(FakeSqsGateway())

    async with app.run_test() as pilot:
        await _loaded(app, pilot)
        await pilot.press("c")
        await pilot.pause()

        assert copied == [URL]


@pytest.mark.asyncio
async def test_c_before_load_does_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    copied = _record(monkeypatch, "copy_to_clipboard")
    app = DetailScreenApp(FakeSqsGateway(get_error=AwsError("Access denied.")))

    async with app.run_test() as pilot:
        await _loaded(app, pilot)
        await pilot.press("c")
        await pilot.pause()

        assert copied == []


@pytest.mark.asyncio
async def test_error_before_load_shows_error_panel() -> None:
    app = DetailScreenApp(FakeSqsGateway(get_error=AwsError("Access denied.", hint="Check permissions")))

    async with app.run_test() as pilot:
        await _loaded(app, pilot)
        panel = app.screen.query_one("#error", Static)

        assert panel.display is True
        assert "Access denied." in str(panel.content)
        assert "Check permissions" in str(panel.content)
        assert app.screen.query_one("#body").display is False


@pytest.mark.asyncio
async def test_r_after_error_panel_loads(monkeypatch: pytest.MonkeyPatch) -> None:
    gateway = FakeSqsGateway(get_error=AwsError("Access denied."))
    app = DetailScreenApp(gateway)

    async with app.run_test() as pilot:
        await _loaded(app, pilot)
        gateway.get_error = None
        await pilot.press("r")
        await _loaded(app, pilot)

        assert app.screen.query_one("#error", Static).display is False
        assert "12,408" in _text(app, "counts")


@pytest.mark.asyncio
async def test_manual_refresh_error_after_load_notifies(monkeypatch: pytest.MonkeyPatch) -> None:
    toasts = _record(monkeypatch, "notify")
    gateway = FakeSqsGateway()
    app = DetailScreenApp(gateway)

    async with app.run_test() as pilot:
        await _loaded(app, pilot)
        gateway.get_error = AwsError("boom")
        await pilot.press("r")
        await _loaded(app, pilot)

        assert toasts == ["boom"]
        assert "12,408" in _text(app, "counts")
        assert app.screen.query_one("#error", Static).display is False


@pytest.mark.asyncio
async def test_queue_deleted_after_load_notifies_and_pops(monkeypatch: pytest.MonkeyPatch) -> None:
    toasts = _record(monkeypatch, "notify")
    gateway = FakeSqsGateway()
    app = DetailScreenApp(gateway)

    async with app.run_test() as pilot:
        await _loaded(app, pilot)
        gateway.get_error = QueueNotFoundError("Queue orders does not exist.")
        await pilot.press("r")
        await _loaded(app, pilot)

        assert toasts == ["Queue orders no longer exists."]
        assert not isinstance(app.screen, QueueDetailScreen)


async def _poll(app: App[None], pilot: Pilot[None]) -> None:
    screen = app.screen
    assert isinstance(screen, QueueDetailScreen)
    screen.poll()
    # Waiting on a worker that is still running re-raises its error; the screen handles that error itself.
    with contextlib.suppress(WorkerFailed):
        await _settle(app)
    await pilot.pause()


@pytest.mark.asyncio
async def test_poll_fetches_again_and_shows_delta() -> None:
    gateway = FakeSqsGateway(details=[make_queue_detail(available=100), make_queue_detail(available=412)])
    app = DetailScreenApp(gateway)

    async with app.run_test() as pilot:
        await _loaded(app, pilot)
        await _poll(app, pilot)

        assert "412 (+312)" in _text(app, "counts")
        assert len(gateway.get_calls) == 2


@pytest.mark.asyncio
async def test_unchanged_count_shows_no_delta() -> None:
    gateway = FakeSqsGateway(details=[make_queue_detail(), make_queue_detail()])
    app = DetailScreenApp(gateway)

    async with app.run_test() as pilot:
        await _loaded(app, pilot)
        await _poll(app, pilot)
        counts = _text(app, "counts")

        assert "(+" not in counts
        assert "(\u2212" not in counts
        assert len(gateway.get_calls) == 2


@pytest.mark.asyncio
async def test_background_failure_keeps_values_and_does_not_notify(monkeypatch: pytest.MonkeyPatch) -> None:
    toasts = _record(monkeypatch, "notify")
    gateway = FakeSqsGateway()
    app = DetailScreenApp(gateway)

    async with app.run_test() as pilot:
        await _loaded(app, pilot)
        gateway.get_error = AwsError("throttled")
        await _poll(app, pilot)
        status = app.screen.query_one("#status", Static)

        assert "12,408" in _text(app, "counts")
        assert "refresh failed: throttled, retrying" in _text(app, "status")
        assert status.has_class("failed")
        assert toasts == []


@pytest.mark.asyncio
async def test_recovery_clears_failure_and_deltas_against_last_success() -> None:
    gateway = FakeSqsGateway(details=[make_queue_detail(available=100), make_queue_detail(available=150)])
    app = DetailScreenApp(gateway)

    async with app.run_test() as pilot:
        await _loaded(app, pilot)
        gateway.get_error = AwsError("throttled")
        await _poll(app, pilot)
        gateway.get_error = None
        await _poll(app, pilot)

        assert "refresh failed" not in _text(app, "status")
        assert not app.screen.query_one("#status", Static).has_class("failed")
        assert "150 (+50)" in _text(app, "counts")


@pytest.mark.asyncio
async def test_timer_fires_on_interval() -> None:
    gateway = FakeSqsGateway()
    app = DetailScreenApp(gateway, refresh_interval=0.05)

    async with app.run_test() as pilot:
        await _loaded(app, pilot)
        await pilot.pause(0.3)
        await _settle(app)

        assert len(gateway.get_calls) >= 3


@pytest.mark.asyncio
async def test_leaving_screen_stops_polling() -> None:
    gateway = FakeSqsGateway()
    app = DetailScreenApp(gateway, refresh_interval=0.05)

    async with app.run_test() as pilot:
        await _loaded(app, pilot)
        await pilot.press("escape")
        await _settle(app)
        calls = len(gateway.get_calls)
        await pilot.pause(0.3)
        await _settle(app)

        assert not isinstance(app.screen, QueueDetailScreen)
        assert len(gateway.get_calls) == calls


@pytest.mark.asyncio
async def test_r_after_load_restarts_countdown() -> None:
    gateway = FakeSqsGateway()
    app = DetailScreenApp(gateway, refresh_interval=0.2)

    async with app.run_test() as pilot:
        await _loaded(app, pilot)
        await pilot.pause(0.15)
        await pilot.press("r")
        await _settle(app)
        calls = len(gateway.get_calls)
        await pilot.pause(0.1)  # 0.25s since mount, but only 0.1s since r: the reset timer has not fired
        await _settle(app)

        assert len(gateway.get_calls) == calls


@pytest.mark.asyncio
async def test_poll_while_fetch_in_flight_does_not_start_another() -> None:
    gateway = FakeSqsGateway(details=[make_queue_detail(available=100), make_queue_detail(available=412)])
    app = DetailScreenApp(gateway)

    async with app.run_test() as pilot:
        await _loaded(app, pilot)
        screen = app.screen
        assert isinstance(screen, QueueDetailScreen)
        gateway.gate = threading.Event()
        screen.poll()
        await pilot.pause(0.05)
        screen.poll()  # the slow fetch is still running: this tick must neither cancel it nor queue another
        await pilot.pause(0.05)
        gateway.gate.set()
        await _loaded(app, pilot)

        assert len(gateway.get_calls) == 2
        assert "412 (+312)" in _text(app, "counts")


_PURGED = "Purge requested — counts may take up to a minute to drop."
_PURGE_IN_PROGRESS = "A purge already ran on this queue in the last 60 seconds."


@pytest.mark.asyncio
async def test_p_then_y_purges_and_notifies(monkeypatch: pytest.MonkeyPatch) -> None:
    toasts = _record(monkeypatch, "notify")
    gateway = FakeSqsGateway()
    app = DetailScreenApp(gateway)

    async with app.run_test() as pilot:
        await _loaded(app, pilot)
        await pilot.press("p")
        await pilot.pause()
        await pilot.press("y")
        await _loaded(app, pilot)

        assert gateway.purged == [URL]
        assert toasts == [_PURGED]
        assert isinstance(app.screen, QueueDetailScreen)


@pytest.mark.asyncio
async def test_p_then_n_does_not_purge() -> None:
    gateway = FakeSqsGateway()
    app = DetailScreenApp(gateway)

    async with app.run_test() as pilot:
        await _loaded(app, pilot)
        await pilot.press("p")
        await pilot.pause()
        await pilot.press("n")
        await _loaded(app, pilot)

        assert gateway.purged == []
        assert isinstance(app.screen, QueueDetailScreen)


@pytest.mark.asyncio
async def test_confirm_question_names_queue() -> None:
    app = DetailScreenApp(FakeSqsGateway())

    async with app.run_test() as pilot:
        await _loaded(app, pilot)
        await pilot.press("p")
        await pilot.pause()

        assert isinstance(app.screen, ConfirmScreen)
        assert str(app.screen.query_one("#question", Static).content) == (
            "Purge all messages from orders? This cannot be undone."
        )


@pytest.mark.asyncio
async def test_purge_error_notifies(monkeypatch: pytest.MonkeyPatch) -> None:
    severities: list[str] = []
    toasts: list[str] = []

    def record(self: App[None], text: str, **kwargs: object) -> None:
        toasts.append(text)
        severities.append(str(kwargs.get("severity", "information")))

    monkeypatch.setattr(App, "notify", record)
    gateway = FakeSqsGateway(purge_error=AwsError(_PURGE_IN_PROGRESS))
    app = DetailScreenApp(gateway)

    async with app.run_test() as pilot:
        await _loaded(app, pilot)
        await pilot.press("p")
        await pilot.pause()
        await pilot.press("y")
        with contextlib.suppress(WorkerFailed):
            await _settle(app)
        await pilot.pause()

        assert toasts == [_PURGE_IN_PROGRESS]
        assert severities == ["error"]


@pytest.mark.asyncio
async def test_p_before_load_does_nothing() -> None:
    app = DetailScreenApp(FakeSqsGateway(get_error=AwsError("Access denied.")))

    async with app.run_test() as pilot:
        await _loaded(app, pilot)
        await pilot.press("p")
        await pilot.pause()

        assert isinstance(app.screen, QueueDetailScreen)


@pytest.mark.asyncio
async def test_no_polling_while_confirm_open() -> None:
    gateway = FakeSqsGateway()
    app = DetailScreenApp(gateway, refresh_interval=0.05)

    async with app.run_test() as pilot:
        await _loaded(app, pilot)
        await pilot.press("p")
        await pilot.pause()
        await _settle(app)
        calls = len(gateway.get_calls)
        await pilot.pause(0.3)
        await _settle(app)

        assert isinstance(app.screen, ConfirmScreen)
        assert len(gateway.get_calls) == calls


@pytest.mark.asyncio
async def test_returning_from_confirm_fetches_once() -> None:
    gateway = FakeSqsGateway(details=[make_queue_detail(available=100), make_queue_detail(available=40)])
    app = DetailScreenApp(gateway)

    async with app.run_test() as pilot:
        await _loaded(app, pilot)
        await pilot.press("p")
        await pilot.pause()
        await pilot.press("n")
        await pilot.pause()
        await _loaded(app, pilot)

        assert len(gateway.get_calls) == 2
        assert "40 (\u221260)" in _text(app, "counts")


@pytest.mark.asyncio
async def test_r_during_slow_poll_then_tick_does_not_start_another_fetch(monkeypatch: pytest.MonkeyPatch) -> None:
    toasts = _record(monkeypatch, "notify")
    gateway = FakeSqsGateway()
    app = DetailScreenApp(gateway)

    async with app.run_test() as pilot:
        await _loaded(app, pilot)
        screen = app.screen
        assert isinstance(screen, QueueDetailScreen)
        gateway.gate = threading.Event()
        screen.poll()
        await pilot.pause(0.05)
        await pilot.press("r")  # cancels the slow background fetch and starts a manual one
        await pilot.pause(0.05)
        screen.poll()  # the manual fetch is still running: this tick must not start (and cancel) anything
        await pilot.pause(0.05)
        calls = len(gateway.get_calls)
        gateway.get_error = AwsError("boom")
        gateway.gate.set()
        with contextlib.suppress(WorkerFailed):
            await _settle(app)
        await pilot.pause()

        assert calls == 3
        assert toasts == ["boom"]  # the manual refresh's failure still notifies


@pytest.mark.asyncio
async def test_status_shows_seconds_since_last_successful_update() -> None:
    clock = FakeClock()
    gateway = FakeSqsGateway()
    app = DetailScreenApp(gateway, clock=clock)

    async with app.run_test() as pilot:
        await _loaded(app, pilot)
        assert _text(app, "status") == "Updated 0s ago"

        screen = app.screen
        assert isinstance(screen, QueueDetailScreen)
        gateway.gate = threading.Event()
        screen.poll()  # starts a fetch that hangs
        await pilot.pause(0.05)
        clock.advance(7)
        screen.poll()  # the fetch is still running: no new fetch, but the age moves on
        await pilot.pause()

        assert _text(app, "status") == "Updated 7s ago"
        gateway.gate.set()
        await _loaded(app, pilot)
        assert _text(app, "status") == "Updated 0s ago"


@pytest.mark.asyncio
async def test_tick_keeps_failure_line() -> None:
    clock = FakeClock()
    gateway = FakeSqsGateway()
    app = DetailScreenApp(gateway, clock=clock)

    async with app.run_test() as pilot:
        await _loaded(app, pilot)
        gateway.get_error = AwsError("throttled")
        await _poll(app, pilot)
        screen = app.screen
        assert isinstance(screen, QueueDetailScreen)
        gateway.gate = threading.Event()
        clock.advance(5)
        screen.poll()  # the retry hangs: until it resolves, the tick must not replace the failure line
        await pilot.pause(0.05)

        assert "refresh failed: throttled, retrying" in _text(app, "status")
        gateway.gate.set()
        with contextlib.suppress(WorkerFailed):
            await _settle(app)
