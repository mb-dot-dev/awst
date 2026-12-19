"""SQS queue detail screen."""

from datetime import UTC, datetime
from typing import TYPE_CHECKING, ClassVar, Protocol, Self

from rich.text import Text
from textual import events, work  # events: Textual resolves handler annotations at runtime
from textual.containers import VerticalScroll
from textual.screen import Screen
from textual.widgets import Footer, Static
from textual.worker import Worker, WorkerState

from awst.aws.models import AwsError, QueueNotFoundError
from awst.screens.confirm import ConfirmScreen
from awst.screens.formatting import count_with_delta, human_duration, human_size, seconds_ago

if TYPE_CHECKING:
    from collections.abc import Callable

    from textual.app import ComposeResult
    from textual.binding import BindingType
    from textual.timer import Timer

    from awst.aws.models import QueueDetail

_NONE = "—"
_PURGE_REQUESTED = "Purge requested — counts may take up to a minute to drop."
_LABEL_WIDTH = 16


class QueueInspector(Protocol):
    """The slice of the SQS gateway the detail screen needs."""

    def get_queue(self: Self, url: str) -> QueueDetail: ...

    def purge_queue(self: Self, url: str) -> None: ...


class QueueDetailScreen(Screen[None]):
    """One page for an SQS queue: message counts (with the change since the last poll), then its settings."""

    TITLE = "SQS queue"

    BINDINGS: ClassVar[list[BindingType]] = [
        ("escape", "back", "Back"),
        ("r", "refresh", "Refresh"),
        ("c", "copy", "Copy URL"),
        ("p", "purge", "Purge"),
    ]

    DEFAULT_CSS = """
    #counts { height: auto; padding: 1 2 0 2; }
    #status { height: 1; padding: 0 2; color: $text-muted; }
    #status.failed { color: $text-error; }
    .heading { height: 1; padding: 0 2; margin-top: 1; text-style: bold; }
    #settings { height: auto; padding: 0 2; }
    #error { display: none; padding: 1 2; color: $text-error; }
    """

    def __init__(
        self: Self,
        gateway: QueueInspector,
        name: str,
        url: str,
        refresh_interval: float = 5.0,
        clock: Callable[[], datetime] = lambda: datetime.now(tz=UTC),
    ) -> None:
        super().__init__()
        self._clock = clock
        self._gateway = gateway
        self._queue_name = name
        self._url = url
        self._refresh_interval = refresh_interval
        self._detail: QueueDetail | None = None
        self._previous: QueueDetail | None = None
        self._updated_at: datetime | None = None
        self._loaded = False
        self._fetching = False
        self._manual = True
        self._timer: Timer | None = None
        self._fetch_worker: Worker[QueueDetail] | None = None

    def compose(self: Self) -> ComposeResult:
        with VerticalScroll(id="body"):
            yield Static(id="counts")
            yield Static(id="status")
            yield Static("Settings", classes="heading")
            yield Static(id="settings")
        yield Static(id="error")
        yield Footer()

    def on_mount(self: Self) -> None:
        self.sub_title = self._queue_name
        self.query_one("#body", VerticalScroll).loading = True
        # Paused until the first successful load; see _on_loaded.
        self._timer = self.set_interval(self._refresh_interval, self.poll, pause=True)
        self._start_fetch(manual=True)

    def on_screen_suspend(self: Self, _event: events.ScreenSuspend) -> None:
        if self._timer is not None:
            self._timer.pause()

    def on_screen_resume(self: Self, _event: events.ScreenResume) -> None:
        # The first resume arrives during the initial push, before anything has loaded: on_mount already fetches.
        if self._loaded and self._timer is not None:
            self._timer.reset()
            self._timer.resume()
            self._start_fetch(manual=False)

    def poll(self: Self) -> None:
        """Timer callback: fetch in the background unless a fetch is still running.

        Skipping (rather than letting the exclusive worker cancel the running fetch) matters when a call takes
        longer than the interval: cancelling every tick would mean the counts never update.
        """
        self._render_status()  # keep the age honest while a slow fetch is still running
        if not self._fetching:
            self._start_fetch(manual=False)

    def _start_fetch(self: Self, *, manual: bool) -> None:
        self._manual = manual
        self._fetching = True
        self._fetch_worker = self._fetch_detail()

    @work(thread=True, exclusive=True, exit_on_error=False)
    def _fetch_detail(self: Self) -> QueueDetail:
        return self._gateway.get_queue(self._url)

    @work(thread=True, exclusive=True, group="purge", exit_on_error=False)
    def _purge(self: Self) -> None:
        self._gateway.purge_queue(self._url)

    def on_worker_state_changed(self: Self, event: Worker.StateChanged) -> None:
        if event.worker.name == "_purge":
            self._on_purge_state(event.worker)
            return
        # Starting a fetch cancels the previous one, whose CANCELLED event (and, since its thread runs on, any later
        # result) must not be mistaken for the current fetch's: only the latest worker's events count.
        if event.worker.name != "_fetch_detail" or event.worker is not self._fetch_worker:
            return
        if event.state in {WorkerState.SUCCESS, WorkerState.ERROR, WorkerState.CANCELLED}:
            self._fetching = False
        if event.state == WorkerState.SUCCESS and event.worker.result is not None:
            self._on_loaded(event.worker.result)
        elif event.state == WorkerState.ERROR:
            error = event.worker.error
            if isinstance(error, QueueNotFoundError) and self._loaded:
                self.notify(f"Queue {self._queue_name} no longer exists.", title="Queue deleted")
                if self.app.screen is self:
                    self.app.pop_screen()
            elif isinstance(error, AwsError):
                self._show_error(error)
            elif error is not None:
                raise error

    def _on_purge_state(self: Self, worker: Worker[None]) -> None:
        if worker.state == WorkerState.SUCCESS:
            self.notify(_PURGE_REQUESTED, title=self._queue_name)
        elif worker.state == WorkerState.ERROR:
            error = worker.error
            if isinstance(error, AwsError):
                self.notify(error.message, title="Purge failed", severity="error")
            elif error is not None:
                raise error

    def _on_loaded(self: Self, detail: QueueDetail) -> None:
        if not self._loaded and self._timer is not None:
            self._timer.reset()
            self._timer.resume()
        self._loaded = True
        self.query_one("#body", VerticalScroll).loading = False
        self._previous = self._detail
        self._detail = detail
        self._updated_at = self._clock()
        self.query_one("#status", Static).remove_class("failed")
        self._render_detail()

    def _show_error(self: Self, error: AwsError) -> None:
        body = self.query_one("#body", VerticalScroll)
        body.loading = False
        if self._loaded and not self._manual:
            status = self.query_one("#status", Static)
            status.update(Text(f"refresh failed: {error.message}, retrying"))
            status.add_class("failed")
            return
        if self._loaded:
            message = error.message if error.hint is None else f"{error.message} ({error.hint})"
            self.notify(message, title="Refresh failed", severity="error")
            return
        body.display = False
        panel = self.query_one("#error", Static)
        panel.update(Text(error.message if error.hint is None else f"{error.message}\n{error.hint}"))
        panel.display = True

    def _render_detail(self: Self) -> None:
        if self._detail is None:
            return
        self.query_one("#counts", Static).update(_counts_text(self._detail, self._previous))
        self.query_one("#settings", Static).update(_settings_text(self._detail))
        self._render_status()

    def _render_status(self: Self) -> None:
        status = self.query_one("#status", Static)
        if self._updated_at is None or status.has_class("failed"):
            return  # a failure line stays until the next success replaces it
        status.update(f"Updated {seconds_ago(self._updated_at, self._clock())}")

    def action_back(self: Self) -> None:
        self.app.pop_screen()

    def action_refresh(self: Self) -> None:
        self.query_one("#error", Static).display = False
        body = self.query_one("#body", VerticalScroll)
        body.display = True
        if not self._loaded:
            body.loading = True
        if self._timer is not None and self._loaded:
            self._timer.reset()
        self._start_fetch(manual=True)

    def action_purge(self: Self) -> None:
        if self._detail is None:
            return
        question = f"Purge all messages from {self._queue_name}? This cannot be undone."
        self.app.push_screen(ConfirmScreen(question), self._on_purge_confirmed)

    def _on_purge_confirmed(self: Self, confirmed: bool | None) -> None:  # noqa: FBT001
        if confirmed:
            self._purge()

    def action_copy(self: Self) -> None:
        if self._detail is None:
            return
        self.app.copy_to_clipboard(self._detail.url)
        self.notify("Queue URL copied to clipboard.", title=self._queue_name)


def _counts_text(detail: QueueDetail, previous: QueueDetail | None) -> Text:
    rows = (
        ("Available", detail.available, None if previous is None else previous.available),
        ("In flight", detail.in_flight, None if previous is None else previous.in_flight),
        ("Delayed", detail.delayed, None if previous is None else previous.delayed),
    )
    return Text("\n".join(f"{label:<{_LABEL_WIDTH}}{count_with_delta(now, before)}" for label, now, before in rows))


def _settings_text(detail: QueueDetail) -> Text:
    # Text(), not a bare str: Static.update() parses a bare str as Rich console markup.
    dedup = {None: _NONE, True: "on", False: "off"}[detail.content_based_dedup]
    dead_letter = _NONE
    if detail.dead_letter_arn is not None:
        dead_letter = f"{detail.dead_letter_arn.rsplit(':', 1)[-1]} (after {detail.max_receive_count} receives)"
    rows = (
        ("Type", "FIFO" if detail.is_fifo else "Standard"),
        ("Visibility", human_duration(detail.visibility_timeout_s)),
        ("Retention", human_duration(detail.retention_s)),
        ("Delivery delay", human_duration(detail.delay_s)),
        ("Receive wait", human_duration(detail.receive_wait_s)),
        ("Max size", human_size(detail.max_message_size)),
        ("Encryption", detail.encryption),
        ("Dedup", dedup),
        ("Dead-letter", dead_letter),
        ("ARN", detail.arn),
        ("URL", detail.url),
    )
    return Text("\n".join(f"{label:<{_LABEL_WIDTH}}{value or _NONE}" for label, value in rows))
