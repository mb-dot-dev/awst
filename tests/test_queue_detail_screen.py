"""Tests for the SQS queue detail screen."""

from typing import TYPE_CHECKING, Self

import pytest
from textual.app import App
from textual.widgets import Static

from awst.aws.models import AwsError, QueueNotFoundError
from awst.screens.queue_detail import QueueDetailScreen
from tests.fakes import FakeSqsGateway, make_queue_detail

if TYPE_CHECKING:
    from textual.pilot import Pilot

URL = "https://sqs.eu-west-1.amazonaws.com/123456789012/orders"


class DetailScreenApp(App[None]):
    """Minimal harness that opens the queue detail screen over a placeholder base screen."""

    def __init__(self: Self, gateway: FakeSqsGateway, refresh_interval: float = 3600) -> None:
        super().__init__()
        self.gateway = gateway
        self.refresh_interval = refresh_interval

    def on_mount(self: Self) -> None:
        self.push_screen(QueueDetailScreen(self.gateway, "orders", URL, refresh_interval=self.refresh_interval))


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
