"""Tests for the Lambda function detail screen."""

from dataclasses import replace
import threading
from typing import Self

import pytest
from textual.app import App
from textual.widgets import DataTable, Static

from awst.aws.models import AwsError, FunctionNotFoundError
from awst.screens.function_detail import FunctionDetailScreen
from tests.fakes import FakeLambdaGateway, make_function_detail

_MASK = "••••••••"


class DetailScreenApp(App[None]):
    """Minimal harness that opens the function detail screen over a placeholder base screen."""

    def __init__(self: Self, gateway: FakeLambdaGateway) -> None:
        super().__init__()
        self.gateway = gateway

    def on_mount(self: Self) -> None:
        self.push_screen(FunctionDetailScreen(self.gateway, "orders-api"))


async def _settle(app: App[None]) -> None:
    """Wait for the fetch worker and let its messages be processed."""
    await app.workers.wait_for_complete()


def _overview(app: App[None]) -> str:
    return str(app.screen.query_one("#overview-info", Static).content)


def _table(app: App[None]) -> DataTable:
    return app.screen.query_one("#environment", DataTable)


def _keys(app: App[None]) -> list[str]:
    table = _table(app)
    return [str(table.get_row_at(index)[0]) for index in range(table.row_count)]


def _values(app: App[None]) -> list[str]:
    table = _table(app)
    return [str(table.get_row_at(index)[1]) for index in range(table.row_count)]


def _record(monkeypatch: pytest.MonkeyPatch, method: str) -> list[str]:
    recorded: list[str] = []

    def record(self: App[None], text: str, **kwargs: object) -> None:
        recorded.append(text)

    monkeypatch.setattr(App, method, record)
    return recorded


@pytest.mark.asyncio
async def test_overview_shows_runtime_handler_memory_timeout_and_arn() -> None:
    app = DetailScreenApp(FakeLambdaGateway(detail=make_function_detail()))

    async with app.run_test() as pilot:
        await _settle(app)
        await pilot.pause()
        overview = _overview(app)

        for expected in (
            "python3.14",
            "app.handler",
            "512 MB",
            "30s",
            ":function:orders-api",
            "Zip (4.2 MB)",
            "powertools:72",
            "arm64",
            "Active",
            "ago",
        ):
            assert expected in overview
        assert app.screen.sub_title == "orders-api"


@pytest.mark.asyncio
async def test_image_function_overview_shows_dashes_for_runtime_and_handler() -> None:
    app = DetailScreenApp(FakeLambdaGateway(detail=make_function_detail(package_type="Image")))

    async with app.run_test() as pilot:
        await _settle(app)
        await pilot.pause()
        lines = {line.split(maxsplit=1)[0]: line.split(maxsplit=1)[1] for line in _overview(app).splitlines()}

        assert lines["Runtime"] == "—"
        assert lines["Handler"] == "—"
        assert lines["Layers"] == "—"
        assert lines["Package"] == "Image"


@pytest.mark.asyncio
async def test_environment_values_start_masked() -> None:
    app = DetailScreenApp(FakeLambdaGateway(detail=make_function_detail()))

    async with app.run_test() as pilot:
        await _settle(app)
        await pilot.pause()

        assert _keys(app) == ["LOG_LEVEL", "TABLE_NAME"]
        assert _values(app) == [_MASK, _MASK]


@pytest.mark.asyncio
async def test_s_reveals_then_hides_all_values() -> None:
    app = DetailScreenApp(FakeLambdaGateway(detail=make_function_detail()))

    async with app.run_test() as pilot:
        await _settle(app)
        await pilot.pause()

        await pilot.press("s")
        await pilot.pause()
        assert _values(app) == ["info", "orders"]

        await pilot.press("s")
        await pilot.pause()
        assert _values(app) == [_MASK, _MASK]


@pytest.mark.asyncio
async def test_values_with_brackets_render_literally() -> None:
    detail = make_function_detail(environment=(("FMT", "[bold]x[/bold]"),))
    app = DetailScreenApp(FakeLambdaGateway(detail=detail))

    async with app.run_test() as pilot:
        await _settle(app)
        await pilot.pause()
        await pilot.press("s")
        await pilot.pause()

        assert _values(app) == ["[bold]x[/bold]"]


@pytest.mark.asyncio
async def test_no_environment_shows_none_and_hides_table() -> None:
    app = DetailScreenApp(FakeLambdaGateway(detail=make_function_detail(environment=())))

    async with app.run_test() as pilot:
        await _settle(app)
        await pilot.pause()

        assert _table(app).display is False
        assert app.screen.query_one("#environment-none", Static).display is True


@pytest.mark.asyncio
async def test_c_copies_highlighted_value_while_masked(monkeypatch: pytest.MonkeyPatch) -> None:
    copied = _record(monkeypatch, "copy_to_clipboard")
    toasts = _record(monkeypatch, "notify")
    app = DetailScreenApp(FakeLambdaGateway(detail=make_function_detail()))

    async with app.run_test() as pilot:
        await _settle(app)
        await pilot.pause()

        await pilot.press("down", "c")
        await pilot.pause()

        assert copied == ["orders"]
        assert toasts == ["Value of TABLE_NAME copied to clipboard."]
        assert _values(app) == [_MASK, _MASK]


@pytest.mark.asyncio
async def test_c_and_s_before_load_do_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    copied = _record(monkeypatch, "copy_to_clipboard")
    gate = threading.Event()
    app = DetailScreenApp(FakeLambdaGateway(detail=make_function_detail(), detail_gate=gate))

    async with app.run_test() as pilot:
        await pilot.press("c", "s")
        await pilot.pause()
        gate.set()
        await _settle(app)
        await pilot.pause()

        assert copied == []
        assert _values(app) == [_MASK, _MASK]


@pytest.mark.asyncio
async def test_c_with_no_environment_does_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    copied = _record(monkeypatch, "copy_to_clipboard")
    app = DetailScreenApp(FakeLambdaGateway(detail=make_function_detail(environment=())))

    async with app.run_test() as pilot:
        await _settle(app)
        await pilot.pause()

        await pilot.press("c")
        await pilot.pause()

        assert copied == []


@pytest.mark.asyncio
async def test_r_remasks_before_refetch_completes() -> None:
    gateway = FakeLambdaGateway(detail=make_function_detail())
    app = DetailScreenApp(gateway)

    async with app.run_test() as pilot:
        await _settle(app)
        await pilot.pause()
        await pilot.press("s")
        await pilot.pause()
        assert _values(app) == ["info", "orders"]

        gate = threading.Event()
        gateway.detail_gate = gate
        await pilot.press("r")
        await pilot.pause()
        assert _values(app) == [_MASK, _MASK]

        gate.set()
        await _settle(app)
        await pilot.pause()

        assert gateway.detail_calls == ["orders-api", "orders-api"]
        assert _values(app) == [_MASK, _MASK]


@pytest.mark.asyncio
async def test_error_before_load_shows_error_panel() -> None:
    app = DetailScreenApp(FakeLambdaGateway(detail_error=AwsError("Access denied.", hint="Check permissions")))

    async with app.run_test() as pilot:
        await _settle(app)
        await pilot.pause()
        panel = app.screen.query_one("#error", Static)

        assert panel.display is True
        assert "Access denied." in str(panel.content)
        assert "Check permissions" in str(panel.content)
        assert app.screen.query_one("#body").display is False


@pytest.mark.asyncio
async def test_refresh_error_after_load_notifies(monkeypatch: pytest.MonkeyPatch) -> None:
    toasts = _record(monkeypatch, "notify")
    gateway = FakeLambdaGateway(detail=make_function_detail())
    app = DetailScreenApp(gateway)

    async with app.run_test() as pilot:
        await _settle(app)
        await pilot.pause()

        gateway.detail_error = AwsError("boom")
        await pilot.press("r")
        await _settle(app)
        await pilot.pause()

        assert any("boom" in toast for toast in toasts)
        assert app.screen.query_one("#error", Static).display is False


@pytest.mark.asyncio
async def test_function_deleted_after_load_notifies_and_pops(monkeypatch: pytest.MonkeyPatch) -> None:
    toasts = _record(monkeypatch, "notify")
    gateway = FakeLambdaGateway(detail=make_function_detail())
    app = DetailScreenApp(gateway)

    async with app.run_test() as pilot:
        await _settle(app)
        await pilot.pause()

        gateway.detail_error = FunctionNotFoundError("Function orders-api does not exist.")
        await pilot.press("r")
        await _settle(app)
        await pilot.pause()

        assert toasts == ["Function orders-api no longer exists."]
        assert not isinstance(app.screen, FunctionDetailScreen)


@pytest.mark.asyncio
async def test_environment_error_is_shown_instead_of_none() -> None:
    detail = replace(make_function_detail(environment=()), environment_error="KMS access denied")
    app = DetailScreenApp(FakeLambdaGateway(detail=detail))

    async with app.run_test() as pilot:
        await _settle(app)
        await pilot.pause()
        label = app.screen.query_one("#environment-none", Static)

        assert label.display is True
        assert str(label.content) == "unavailable: KMS access denied"


@pytest.mark.asyncio
async def test_r_keeps_the_cursor_on_the_same_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    copied = _record(monkeypatch, "copy_to_clipboard")
    _record(monkeypatch, "notify")
    app = DetailScreenApp(FakeLambdaGateway(detail=make_function_detail()))

    async with app.run_test() as pilot:
        await _settle(app)
        await pilot.pause()
        await pilot.press("down", "r")
        await _settle(app)
        await pilot.pause()

        await pilot.press("c")
        await pilot.pause()

        assert copied == ["orders"]
