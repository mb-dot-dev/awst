"""Tests for the SQS queue list screen."""

from typing import Self

import pytest
from textual.app import App
from textual.widgets import DataTable, Static

from awst.aws.models import AwsError, Page
from awst.screens.queue_detail import QueueDetailScreen
from awst.screens.queues import QueueListScreen
from tests.fakes import FakeSqsGateway, make_queue


class QueueScreenApp(App[None]):
    """Minimal harness that opens the queue list screen directly."""

    def __init__(self: Self, gateway: FakeSqsGateway) -> None:
        super().__init__()
        self.gateway = gateway

    def on_mount(self: Self) -> None:
        self.push_screen(QueueListScreen(self.gateway))


async def _settle(app: App[None]) -> None:
    """Wait for the fetch worker and let its messages be processed."""
    await app.workers.wait_for_complete()


@pytest.mark.asyncio
async def test_renders_one_row_per_queue_with_name_and_type() -> None:
    gateway = FakeSqsGateway(queues=[make_queue("orders"), make_queue("orders.fifo")])
    app = QueueScreenApp(gateway)

    async with app.run_test() as pilot:
        await _settle(app)
        await pilot.pause()
        table = app.screen.query_one(DataTable)

        assert table.row_count == 2
        assert table.get_row_at(0)[0] == "orders"
        assert table.get_row_at(0)[1] == "Standard"
        assert table.get_row_at(1)[0] == "orders.fifo"
        assert table.get_row_at(1)[1] == "FIFO"


@pytest.mark.asyncio
async def test_empty_region_renders_zero_rows_with_queue_noun() -> None:
    gateway = FakeSqsGateway(queues=[])
    app = QueueScreenApp(gateway)

    async with app.run_test() as pilot:
        await _settle(app)
        await pilot.pause()

        assert app.screen.query_one(DataTable).row_count == 0
        assert "0 queues" in str(app.screen.query_one("#count", Static).content)


@pytest.mark.asyncio
async def test_filter_narrows_rows_live() -> None:
    gateway = FakeSqsGateway(
        queues=[make_queue("prod-orders"), make_queue("prod-mail"), make_queue("staging-orders")],
    )
    app = QueueScreenApp(gateway)

    async with app.run_test() as pilot:
        await _settle(app)
        await pilot.pause()

        await pilot.press("slash")
        await pilot.press(*"prod")
        await pilot.pause()

        assert app.screen.query_one(DataTable).row_count == 2
        assert "2 of 3 queues" in str(app.screen.query_one("#count", Static).content)


@pytest.mark.asyncio
async def test_initial_load_failure_shows_error_panel() -> None:
    gateway = FakeSqsGateway(error=AwsError("no credentials", hint="run `aws sso login`"))
    app = QueueScreenApp(gateway)

    async with app.run_test() as pilot:
        await _settle(app)
        await pilot.pause()
        panel = app.screen.query_one("#error", Static)

        assert panel.display is True
        assert "no credentials" in str(panel.content)
        assert app.screen.query_one(DataTable).display is False


@pytest.mark.asyncio
async def test_renders_rows_sorted_by_name_even_when_gateway_order_differs() -> None:
    gateway = FakeSqsGateway(queues=[make_queue("prod-orders"), make_queue("prod-mail")])
    app = QueueScreenApp(gateway)

    async with app.run_test() as pilot:
        await _settle(app)
        await pilot.pause()
        table = app.screen.query_one(DataTable)

        assert table.get_row_at(0)[0] == "prod-mail"
        assert table.get_row_at(1)[0] == "prod-orders"


@pytest.mark.asyncio
async def test_m_appends_and_resorts_the_next_page() -> None:
    first = Page(items=(make_queue("prod-orders"),), next_token="t1")
    second = Page(items=(make_queue("prod-mail"),), next_token=None)
    gateway = FakeSqsGateway(pages={None: first, "t1": second})
    app = QueueScreenApp(gateway)

    async with app.run_test() as pilot:
        await _settle(app)
        await pilot.pause()
        assert str(app.screen.query_one("#count", Static).content) == "1+ queue"

        await pilot.press("m")
        await _settle(app)
        await pilot.pause()
        table = app.screen.query_one(DataTable)

        assert gateway.next_tokens == [None, "t1"]
        assert table.row_count == 2
        assert table.get_row_at(0)[0] == "prod-mail"
        assert table.get_row_at(1)[0] == "prod-orders"


@pytest.mark.asyncio
async def test_filter_fetches_remaining_pages_to_find_matches_beyond_the_first_page() -> None:
    first = Page(items=(make_queue("prod-orders"),), next_token="t1")
    second = Page(items=(make_queue("prod-mail"),), next_token=None)
    gateway = FakeSqsGateway(pages={None: first, "t1": second})
    app = QueueScreenApp(gateway)

    async with app.run_test() as pilot:
        await _settle(app)
        await pilot.pause()

        await pilot.press("slash")
        await pilot.press(*"mail")
        await _settle(app)
        await pilot.pause()
        table = app.screen.query_one(DataTable)

        assert gateway.next_tokens == [None, "t1"]
        assert table.row_count == 1
        assert table.get_row_at(0)[0] == "prod-mail"


@pytest.mark.asyncio
async def test_enter_opens_queue_detail() -> None:
    gateway = FakeSqsGateway(queues=[make_queue("orders")])
    app = QueueScreenApp(gateway)

    async with app.run_test() as pilot:
        await _settle(app)
        await pilot.pause()
        await pilot.press("enter")
        await _settle(app)
        await pilot.pause()

        assert isinstance(app.screen, QueueDetailScreen)
        assert gateway.get_calls == [make_queue("orders").url]


@pytest.mark.asyncio
async def test_list_makes_no_get_queue_calls() -> None:
    gateway = FakeSqsGateway(queues=[make_queue("a"), make_queue("b"), make_queue("c")])
    app = QueueScreenApp(gateway)

    async with app.run_test() as pilot:
        await _settle(app)
        await pilot.pause()

        assert app.screen.query_one(DataTable).row_count == 3
        assert gateway.get_calls == []
