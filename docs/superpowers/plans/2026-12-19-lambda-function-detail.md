# Lambda Function Detail Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Enter on a Lambda function opens a one-page detail screen: configuration overview plus a masked Environment table.

**Architecture:** `LambdaGateway.get_function` makes one `get_function_configuration` call and returns a frozen
`FunctionDetail`. `FunctionDetailScreen` mirrors `ParameterDetailScreen` (thread-worker fetch, loading state, error
panel before first load, notify after) and adds an Environment `DataTable`. `FunctionListScreen` pushes it on row
selection.

**Tech Stack:** Python 3.14, Textual, boto3/botocore, pytest + pytest-asyncio, moto, botocore Stubber.

**Spec:** `docs/superpowers/specs/2026-12-19-lambda-function-detail-design.md`

## Global Constraints

- No logs: no CloudWatch Logs client, gateway, or tab.
- The list screen's fetch is unchanged; exactly one API call (`get_function_configuration`) when the detail opens.
- Every environment value is masked until `s`; the mask is fixed-width (`"•" * 8`) regardless of value length.
- `r` re-masks immediately (before the fetch returns), then re-fetches.
- Screens never import boto3/botocore. User-supplied text is rendered via `Text(...)`, never as Rich markup.
- `make test` (ruff, ruff format, ty, pytest) passes after every task; coverage stays ≥ 75%.

## Review Focus

1. Environment values containing `[bold]`-style brackets render literally (not as markup) — test in Task 3.
2. Function with no environment variables: table hidden, "none" shown, `c` does nothing and raises nothing — Task 3.
3. `c` / `s` pressed before the fetch completes: no crash, nothing copied — Task 3.
4. Container-image function (no runtime/handler/layers): overview shows `—` rather than blank labels — Tasks 1 and 3.
5. Function deleted after the screen loaded, then `r`: notify "Function <name> no longer exists." and pop — Task 3.

---

### Task 1: `FunctionDetail` model and `LambdaGateway.get_function`

**Files:**
- Modify: `src/awst/aws/models.py` (add `FunctionNotFoundError` next to `StackNotFoundError`; add `FunctionDetail` after `FunctionSummary`)
- Modify: `src/awst/aws/lambda_.py`
- Test: `tests/test_lambda_gateway.py`

**Interfaces:**
- Produces:
  - `class FunctionNotFoundError(AwsError)` — "The named function does not exist."
  - `@dataclass(frozen=True, slots=True) class FunctionDetail` with fields, in order:
    `name: str`, `arn: str`, `runtime: str` (`""` for images), `handler: str` (`""` for images),
    `package_type: str` (`"Zip"`/`"Image"`), `code_size: int` (bytes), `memory_mb: int`, `timeout_s: int`,
    `architectures: tuple[str, ...]`, `state: str` (`""` if absent), `role: str`, `layers: tuple[str, ...]` (layer
    version ARNs), `modified: datetime`, `environment: tuple[tuple[str, str], ...]` (sorted by key).
    Docstring states it may hold secrets (environment values), like `ParameterDetail`.
  - `LambdaGateway.get_function(self, name: str) -> FunctionDetail` — raises `FunctionNotFoundError` on
    `ResourceNotFoundException`, `AwsError` (via `map_botocore_error`) otherwise; `ValueError` from date parsing is
    mapped like `list_functions` does.
  - Module-level `_to_detail(function: FunctionConfigurationTypeDef) -> FunctionDetail` (tested directly).

- [ ] **Step 1: Write the failing tests**

```python
@mock_aws
def test_get_function_returns_configuration_and_sorted_environment() -> None:
    role_arn = _role_arn()
    boto3.client("lambda", region_name="eu-west-1").create_function(
        FunctionName="orders-api", Runtime="python3.12", Role=role_arn, Handler="handler.handler",
        Code={"ZipFile": _zip_bytes()}, Timeout=30, MemorySize=512,
        Environment={"Variables": {"TABLE_NAME": "orders", "LOG_LEVEL": "info"}},
    )
    detail = _gateway().get_function("orders-api")
    assert detail.name == "orders-api"
    assert detail.runtime == "python3.12"
    assert detail.handler == "handler.handler"
    assert detail.memory_mb == 512
    assert detail.timeout_s == 30
    assert detail.role == role_arn
    assert detail.arn.endswith(":function:orders-api")
    assert detail.environment == (("LOG_LEVEL", "info"), ("TABLE_NAME", "orders"))

@mock_aws
def test_get_function_without_environment_has_empty_tuple() -> None: ...
    # create via _create_function; assert detail.environment == ()

@mock_aws
def test_get_function_missing_raises_function_not_found() -> None:
    _role_arn()
    with pytest.raises(FunctionNotFoundError):
        _gateway().get_function("nope")

def test_get_function_maps_other_errors_to_aws_error() -> None:
    # Stubber: add_client_error("get_function_configuration", "AccessDeniedException")
    # assert raises AwsError and not FunctionNotFoundError

def test_to_detail_handles_container_image_function() -> None:
    detail = _to_detail({
        "FunctionName": "img", "FunctionArn": "arn:aws:lambda:eu-west-1:123456789012:function:img",
        "PackageType": "Image", "CodeSize": 0, "MemorySize": 1024, "Timeout": 60,
        "Role": "arn:aws:iam::123456789012:role/r", "LastModified": "2026-01-01T12:00:00.000+0000",
    })
    assert detail.runtime == ""
    assert detail.handler == ""
    assert detail.layers == ()
    assert detail.architectures == ("x86_64",)  # API default when absent
    assert detail.package_type == "Image"

def test_to_detail_keeps_layer_arns() -> None:
    # "Layers": [{"Arn": "arn:aws:lambda:eu-west-1:123456789012:layer:powertools:72", "CodeSize": 1}]
    # assert detail.layers == ("arn:aws:lambda:eu-west-1:123456789012:layer:powertools:72",)
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run --frozen pytest tests/test_lambda_gateway.py -v`
Expected: FAIL — `ImportError` for `FunctionNotFoundError` / `_to_detail`.

- [ ] **Step 3: Implement** the model, error, `get_function` and `_to_detail`. Defaults when keys are absent:
  `Runtime`/`Handler`/`State` → `""`, `PackageType` → `"Zip"`, `Architectures` → `("x86_64",)`, `Layers` → `()`,
  `Environment.Variables` → `()`. Detect not-found by `error.response["Error"]["Code"] == "ResourceNotFoundException"`.

- [ ] **Step 4: Run to verify they pass**

Run: `uv run --frozen pytest tests/test_lambda_gateway.py -v` → all PASS; then `make lint`.

- [ ] **Step 5: Commit** — `git commit -m "Add Lambda get_function returning FunctionDetail"`

---

### Task 2: Generalise the mask helper

**Files:**
- Modify: `src/awst/screens/formatting.py`
- Test: `tests/test_formatting.py`

**Interfaces:**
- Produces: `mask(value: str, *, revealed: bool) -> str` — returns `_MASK` unless revealed. `mask_value` keeps its
  signature and behaviour and delegates to `mask` for `SecureString`.
- Also produces: `layer_label(arn: str) -> str` — `"arn:aws:lambda:…:layer:powertools:72"` → `"powertools:72"`
  (last two `:`-separated parts); an unparseable string is returned unchanged.

- [ ] **Step 1: Write the failing tests**

```python
def test_mask_hides_any_value_when_not_revealed() -> None:
    assert mask("orders", revealed=False) == "••••••••"
    assert mask("", revealed=False) == "••••••••"

def test_mask_shows_value_when_revealed() -> None:
    assert mask("orders", revealed=True) == "orders"

def test_mask_width_does_not_depend_on_value_length() -> None:
    assert mask("x", revealed=False) == mask("x" * 200, revealed=False)

def test_layer_label_is_name_and_version() -> None:
    assert layer_label("arn:aws:lambda:eu-west-1:123456789012:layer:powertools:72") == "powertools:72"

def test_layer_label_returns_unparseable_input_unchanged() -> None:
    assert layer_label("weird") == "weird"
```

- [ ] **Step 2: Run** `uv run --frozen pytest tests/test_formatting.py -v` → FAIL (ImportError).
- [ ] **Step 3: Implement** `mask` and `layer_label`; existing `mask_value` tests must stay green.
- [ ] **Step 4: Run** `uv run --frozen pytest tests/test_formatting.py -v` → PASS; `make lint`.
- [ ] **Step 5: Commit** — `git commit -m "Generalise value mask and add layer label helper"`

---

### Task 3: `FunctionDetailScreen`

**Files:**
- Create: `src/awst/screens/function_detail.py`
- Modify: `tests/fakes.py` (`make_function_detail`, extend `FakeLambdaGateway`)
- Test: `tests/test_function_detail_screen.py`

**Interfaces:**
- Consumes: `FunctionDetail`, `FunctionNotFoundError` (Task 1); `mask`, `layer_label`, `relative_age`, `human_size` (Task 2 / existing).
- Produces:
  - `class FunctionInspector(Protocol)`: `def get_function(self, name: str) -> FunctionDetail: ...`
  - `class FunctionDetailScreen(Screen[None])`, `__init__(self, gateway: FunctionInspector, function_name: str)`;
    `TITLE = "Lambda function"`, `sub_title` = function name.
  - Widget ids: `#body` (VerticalScroll), `#overview-info` (Static), `#environment` (DataTable, columns
    `("Key", "Value")`, row cursor, row keys = variable names), `#environment-none` (Static `"none"`), `#error` (Static).
  - Bindings: `("escape","back","Back")`, `("r","refresh","Refresh")`, `("s","toggle_reveal","Reveal/hide")`,
    `("c","copy","Copy value")`.
- Fake additions (`tests/fakes.py`):
  - `make_function_detail(name="orders-api", environment=(("LOG_LEVEL","info"),("TABLE_NAME","orders")), package_type="Zip") -> FunctionDetail`
    (runtime `python3.14`, handler `app.handler`, memory 512, timeout 30, `("arm64",)`, state `Active`, one layer
    `…:layer:powertools:72`, code size 4_404_019; for `package_type="Image"`: runtime/handler `""`, no layers).
  - `FakeLambdaGateway.__init__` gains `detail: FunctionDetail | None = None`, `detail_error: AwsError | None = None`,
    `detail_gate: threading.Event | None = None`; `get_function(name)` records `detail_calls`, honours the gate and
    error, returns `detail` or `make_function_detail(name)` — same shape as `FakeSsmGateway.get_parameter`.

Overview labels (left-aligned, padded to one column), rendered with `Text`:
`Runtime`, `Handler`, `Package` (`"Zip (4.2 MB)"` / `"Image"`), `Memory` (`"512 MB"`), `Timeout` (`"30s"`),
`Architecture` (comma-joined), `State`, `Modified` (relative age), `Role`, `Layers` (comma-joined `layer_label`s),
`ARN`. Empty runtime/handler/state/layers render as `"—"`.

Behaviour:
- Before load: loading indicator on `#body`. Fetch error before first load → hide body, show `#error`
  (message + hint), as `ParameterDetailScreen._show_error`.
- After load, refresh error → `notify(..., title="Refresh failed", severity="error")`; if the error is
  `FunctionNotFoundError` → `notify(f"Function {name} no longer exists.", title="Function deleted")` and pop the
  screen if it is current (as `StackDetailScreen`).
- Environment cells: `Text(mask(value, revealed=self._revealed))`. Empty environment → table hidden, `#environment-none` shown.
- `s` toggles all values; `r` re-masks immediately then re-fetches; `c` copies the highlighted row's real value and
  notifies `"Value of <KEY> copied to clipboard."`; `c` with no detail or no rows does nothing.
- The Environment table receives focus after the first successful load.

- [ ] **Step 1: Write the failing tests** (harness `DetailScreenApp` pushing `FunctionDetailScreen(gateway, "orders-api")`, `_settle` as in `test_parameter_detail_screen.py`)

```python
test_overview_shows_runtime_handler_memory_timeout_and_arn
    # "python3.14", "app.handler", "512 MB", "30s", ":function:orders-api", "Zip (4.2 MB)", "powertools:72", "arm64"
test_image_function_overview_shows_dashes_for_runtime_and_handler
    # make_function_detail(package_type="Image"): "Runtime       —" style line present; "Image" in overview
test_environment_values_start_masked
    # every Value cell == "••••••••"; keys "LOG_LEVEL", "TABLE_NAME" in that order
test_s_reveals_then_hides_all_values
test_values_with_brackets_render_literally
    # environment=(("FMT", "[bold]x[/bold]"),); after "s": cell plain text == "[bold]x[/bold]"
test_no_environment_shows_none_and_hides_table
test_c_copies_highlighted_value_while_masked
    # monkeypatch App.copy_to_clipboard; press "down" then "c" → copied == ["orders"]; toast "Value of TABLE_NAME copied to clipboard."
test_c_and_s_before_load_do_nothing
    # detail_gate unset until after presses → copied == [], no exception
test_c_with_no_environment_does_nothing
test_r_remasks_before_refetch_completes
    # reveal, set gate, press "r" → cells masked while gate blocks; detail_calls == ["orders-api", "orders-api"]
test_error_before_load_shows_error_panel
    # detail_error=AwsError("Access denied.", hint="Check permissions") → #error visible with both lines, #body hidden
test_refresh_error_after_load_notifies
test_function_deleted_after_load_notifies_and_pops
    # load OK, then set detail_error=FunctionNotFoundError(...), press "r" → toast "Function orders-api no longer exists."; screen popped
```

- [ ] **Step 2: Run** `uv run --frozen pytest tests/test_function_detail_screen.py -v` → FAIL (module missing).
- [ ] **Step 3: Implement** `FunctionDetailScreen` and the fake additions per the interfaces above.
- [ ] **Step 4: Run** `uv run --frozen pytest tests/test_function_detail_screen.py -v` → PASS; `make lint`.
- [ ] **Step 5: Commit** — `git commit -m "Add Lambda function detail screen"`

---

### Task 4: Open the detail from the list; docs

**Files:**
- Modify: `src/awst/screens/functions.py`, `src/awst/app.py`, `CLAUDE.md`, `README.md`
- Test: `tests/test_function_list_screen.py`, `tests/test_app.py` (only if it type-checks the gateway)

**Interfaces:**
- Consumes: `FunctionDetailScreen`, `FunctionInspector` (Task 3).
- Produces: `class FunctionGateway(FunctionLister, FunctionInspector, Protocol)` in `functions.py`;
  `FunctionListScreen.__init__(self, gateway: FunctionGateway)`; `AwstApp.__init__(lambda_gateway: FunctionGateway | None)`
  and `AwstApp.lambda_gateway -> FunctionGateway` (mirrors `ParameterGateway`).

- [ ] **Step 1: Write the failing tests**

```python
test_enter_opens_detail_for_highlighted_function
    # functions [alpha, beta]; press "down", "enter"; settle → isinstance(app.screen, FunctionDetailScreen);
    # app.screen.sub_title == "beta"; gateway.detail_calls == ["beta"]
test_escape_from_detail_returns_to_list
test_list_makes_no_get_function_calls
    # after list load: gateway.detail_calls == []
```

- [ ] **Step 2: Run** `uv run --frozen pytest tests/test_function_list_screen.py -v` → FAIL.
- [ ] **Step 3: Implement** `on_data_table_row_selected` like `ParameterListScreen.on_data_table_row_selected`
  (look up by row key in `_all_items`, push `FunctionDetailScreen(self._gateway, item.name)`), the protocol, and the
  app typing.
- [ ] **Step 4: Update docs.** `CLAUDE.md`: Lambda becomes "function list; Enter opens a one-page detail with the
  configuration overview and an Environment table whose values stay masked until `s`, `c` copies the highlighted value,
  `r` re-fetches"; add `function_detail.py` beside `functions.py` in the screens list. `README.md`: Lambda feature
  line ("list functions; open one to see its configuration and environment variables (masked until revealed)") and
  add `s`/`c` to the key table's detail-screen rows as "Function / parameter details".
- [ ] **Step 5: Run** `make test` → all checks and tests PASS.
- [ ] **Step 6: Commit** — `git commit -m "Open Lambda function detail from the list; document it"`
