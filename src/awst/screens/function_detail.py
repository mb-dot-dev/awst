"""Lambda function detail screen."""

from datetime import UTC, datetime
from typing import TYPE_CHECKING, ClassVar, Protocol, Self

from rich.text import Text
from textual import work
from textual.containers import VerticalScroll
from textual.screen import Screen
from textual.widgets import DataTable, Footer, Static
from textual.worker import Worker, WorkerState

from awst.aws.models import AwsError, FunctionNotFoundError
from awst.screens.formatting import human_size, layer_label, mask, relative_age

if TYPE_CHECKING:
    from textual.app import ComposeResult
    from textual.binding import BindingType

    from awst.aws.models import FunctionDetail

_NONE = "—"
_LABEL_WIDTH = 14


class FunctionInspector(Protocol):
    """The slice of the Lambda gateway this screen needs."""

    def get_function(self: Self, name: str) -> FunctionDetail: ...


class FunctionDetailScreen(Screen[None]):
    """One page for a Lambda function: its configuration, then its environment variables (masked until revealed)."""

    TITLE = "Lambda function"

    BINDINGS: ClassVar[list[BindingType]] = [
        ("escape", "back", "Back"),
        ("r", "refresh", "Refresh"),
        ("s", "toggle_reveal", "Reveal/hide"),
        ("c", "copy", "Copy value"),
    ]

    DEFAULT_CSS = """
    #overview-info { height: auto; padding: 1 2 0 2; }
    .heading { height: 1; padding: 0 2; margin-top: 1; text-style: bold; }
    #environment-none { display: none; height: 1; padding: 0 2; color: $text-muted; }
    #environment { height: auto; }
    #error { display: none; padding: 1 2; color: $text-error; }
    """

    def __init__(self: Self, gateway: FunctionInspector, function_name: str) -> None:
        super().__init__()
        self._gateway = gateway
        self._function_name = function_name
        self._detail: FunctionDetail | None = None
        self._revealed = False
        self._loaded = False

    def compose(self: Self) -> ComposeResult:
        with VerticalScroll(id="body"):
            yield Static(id="overview-info")
            yield Static("Environment", classes="heading")
            yield Static("none", id="environment-none")
            yield DataTable(id="environment", cursor_type="row")
        yield Static(id="error")
        yield Footer()

    def on_mount(self: Self) -> None:
        self.sub_title = self._function_name
        table = self.query_one("#environment", DataTable)
        table.add_column("Key", key="key")
        table.add_column("Value", key="value")
        self.query_one("#body", VerticalScroll).loading = True
        self._fetch_detail()

    @work(thread=True, exclusive=True, exit_on_error=False)
    def _fetch_detail(self: Self) -> FunctionDetail:
        return self._gateway.get_function(self._function_name)

    def on_worker_state_changed(self: Self, event: Worker.StateChanged) -> None:
        if event.worker.name != "_fetch_detail":
            return
        if event.state == WorkerState.SUCCESS:
            first_load = not self._loaded
            self._loaded = True
            self.query_one("#body", VerticalScroll).loading = False
            detail = event.worker.result
            if detail is not None:
                self._detail = detail
                self._render_detail(detail)
            if first_load:
                self.query_one("#environment", DataTable).focus()
        elif event.state == WorkerState.ERROR:
            error = event.worker.error
            if isinstance(error, FunctionNotFoundError) and self._loaded:
                self.notify(f"Function {self._function_name} no longer exists.", title="Function deleted")
                if self.app.screen is self:
                    self.app.pop_screen()
            elif isinstance(error, AwsError):
                self._show_error(error)
            elif error is not None:
                raise error

    def _show_error(self: Self, error: AwsError) -> None:
        body = self.query_one("#body", VerticalScroll)
        body.loading = False
        if self._loaded:
            message = error.message if error.hint is None else f"{error.message} ({error.hint})"
            self.notify(message, title="Refresh failed", severity="error")
            return
        body.display = False
        self.set_focus(None)
        panel = self.query_one("#error", Static)
        panel.update(error.message if error.hint is None else f"{error.message}\n{error.hint}")
        panel.display = True

    def _render_detail(self: Self, detail: FunctionDetail) -> None:
        self.query_one("#overview-info", Static).update(_overview_text(detail, datetime.now(tz=UTC)))
        table = self.query_one("#environment", DataTable)
        previous = self._cursor_key(table)
        table.clear()
        for key, value in detail.environment:
            # Text(), not a bare str: values may contain square brackets Rich would parse as markup.
            table.add_row(Text(key), Text(mask(value, revealed=self._revealed)), key=key)
        keys = [key for key, _ in detail.environment]
        if previous in keys:
            table.move_cursor(row=keys.index(previous))  # so c after r still copies the variable you were on
        empty = not detail.environment
        table.display = not empty
        none_label = self.query_one("#environment-none", Static)
        unavailable = detail.environment_error
        none_label.update(Text("none" if unavailable is None else f"unavailable: {unavailable}"))
        none_label.display = empty

    def _cursor_key(self: Self, table: DataTable) -> str | None:
        if self._detail is None or not 0 <= table.cursor_row < table.row_count:
            return None
        return str(table.get_row_at(table.cursor_row)[0])

    def _render_values(self: Self) -> None:
        if self._detail is None:
            return
        table = self.query_one("#environment", DataTable)
        for key, value in self._detail.environment:
            table.update_cell(key, "value", Text(mask(value, revealed=self._revealed)))

    def action_back(self: Self) -> None:
        self.app.pop_screen()

    def action_refresh(self: Self) -> None:
        self._revealed = False
        self._render_values()  # mask now, not when (if) the fetch returns
        self.query_one("#error", Static).display = False
        body = self.query_one("#body", VerticalScroll)
        body.display = True
        if not self._loaded:
            body.loading = True
        self._fetch_detail()

    def action_toggle_reveal(self: Self) -> None:
        if self._detail is None:
            return
        self._revealed = not self._revealed
        self._render_values()

    def action_copy(self: Self) -> None:
        if self._detail is None or not self._detail.environment:
            return
        row = self.query_one("#environment", DataTable).cursor_row
        if not 0 <= row < len(self._detail.environment):
            return
        key, value = self._detail.environment[row]
        self.app.copy_to_clipboard(value)
        self.notify(f"Value of {key} copied to clipboard.", title=self._function_name)


def _overview_text(detail: FunctionDetail, now: datetime) -> Text:
    # Text(), not a bare str: Static.update() parses a bare str as Rich console markup.
    package = f"Zip ({human_size(detail.code_size)})" if detail.package_type == "Zip" else detail.package_type
    rows = (
        ("Runtime", detail.runtime),
        ("Handler", detail.handler),
        ("Package", package),
        ("Memory", f"{detail.memory_mb} MB"),
        ("Timeout", f"{detail.timeout_s}s"),
        ("Architecture", ", ".join(detail.architectures)),
        ("State", detail.state),
        ("Modified", relative_age(detail.modified, now)),
        ("Role", detail.role),
        ("Layers", ", ".join(layer_label(layer) for layer in detail.layers)),
        ("ARN", detail.arn),
    )
    return Text("\n".join(f"{label:<{_LABEL_WIDTH}}{value or _NONE}" for label, value in rows))
