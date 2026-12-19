# SQS Queue Detail Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Enter on an SQS queue opens a detail screen whose message counts auto-refresh every 5 seconds with the
change since the last poll, plus settings, dead-letter target, copy-URL, and purge.

**Architecture:** `SqsGateway.get_queue(url)` makes one `get_queue_attributes(All)` call and returns a frozen
`QueueDetail`; `purge_queue(url)` wraps `purge_queue`. `QueueDetailScreen` follows `FunctionDetailScreen` (thread
worker fetch, loading state, error panel before first load) and adds a `set_interval` timer that calls the same
exclusive worker, paused on screen suspend. `QueueListScreen` pushes it on row selection, passing the URL that
`QueueSummary` now keeps.

**Tech Stack:** Python 3.14, Textual, boto3/botocore, pytest + pytest-asyncio, moto, botocore Stubber.

**Spec:** `docs/superpowers/specs/2026-12-19-sqs-queue-detail-design.md`

## Global Constraints

- The list screen still makes only its `list_queues` call; no per-queue calls from the list.
- Exactly one `get_queue_attributes(AttributeNames=["All"])` per detail fetch (initial, timer tick, or `r`).
- Auto-refresh interval: 5 seconds. No polling while another screen is on top or after the screen is left.
- Background refresh failures never notify; only the status line changes.
- Screens never import boto3/botocore. AWS-supplied text is rendered via `Text(...)`, never as Rich markup.
- Purge confirmation copy: `Purge all messages from <name>? This cannot be undone.`
- Purge success copy: `Purge requested — counts may take up to a minute to drop.`
- Purge-in-progress error copy: `A purge already ran on this queue in the last 60 seconds.`
- `make test` (ruff, ruff format, ty, pytest) passes after every task; coverage stays ≥ 75%.
- Work on a feature branch in a worktree at `../awst.worktrees/sqs-queue-detail` (user's GitLens convention).

## Review Focus

1. A malformed or missing `RedrivePolicy` must not crash the fetch — dead-letter shows `—`. Test in Task 1.
2. Leaving the screen (escape) stops polling: further ticks make no `get_queue` calls. Test in Task 4.
3. A background failure followed by a success clears the red status line, and the delta is computed against the last
   *successful* poll, not reset. Test in Task 4.
4. While the purge confirmation is open, the timer makes no fetches; on return it fetches once immediately. Test in
   Task 5.
5. Standard queues show `—` for content-based dedup; FIFO shows `on`/`off`. Test in Task 3.

---

### Task 1: Model and gateway

**Files:**
- Modify: `src/awst/aws/models.py` (`QueueSummary` gains `url`; add `QueueDetail`, `QueueNotFoundError`)
- Modify: `src/awst/aws/sqs.py`
- Modify: `tests/fakes.py` (`make_queue` builds a URL)
- Test: `tests/test_sqs_gateway.py`

**Interfaces:**
- Produces:
  - `QueueSummary(name: str, is_fifo: bool, url: str)`
  - `QueueNotFoundError(AwsError)` (next to `FunctionNotFoundError`)
  - `QueueDetail` frozen slotted dataclass: `name: str, url: str, arn: str, is_fifo: bool, available: int,
    in_flight: int, delayed: int, visibility_timeout_s: int, retention_s: int, delay_s: int, receive_wait_s: int,
    max_message_size: int, encryption: str` (`"SSE-KMS (<key id>)"`, `"SSE-SQS"`, or `""`),
    `content_based_dedup: bool | None` (None for standard), `dead_letter_arn: str | None`,
    `max_receive_count: int | None`
  - `SqsGateway.get_queue(self, url: str) -> QueueDetail`
  - `SqsGateway.purge_queue(self, url: str) -> None`
  - `make_queue(name)` in fakes returns `url=f"https://sqs.eu-west-1.amazonaws.com/123456789012/{name}"`

- [ ] **Step 1: Write the failing tests** in `tests/test_sqs_gateway.py` (moto unless noted):
  - `test_list_queues_keeps_queue_url` — created queue's summary `url` equals the `QueueUrl` from `create_queue`.
  - `test_get_queue_reads_counts_and_settings` — standard queue created with `VisibilityTimeout="45"`,
    `MessageRetentionPeriod="345600"`, `DelaySeconds="0"`, `ReceiveMessageWaitTimeSeconds="20"`; send 3 messages;
    assert `available == 3`, `in_flight == 0`, `delayed == 0`, `visibility_timeout_s == 45`,
    `retention_s == 345600`, `receive_wait_s == 20`, `arn.endswith(":orders")`, `name == "orders"`,
    `is_fifo is False`, `content_based_dedup is None`.
  - `test_get_queue_fifo_reads_content_based_dedup` — `orders.fifo` with `ContentBasedDeduplication="true"` →
    `is_fifo is True`, `content_based_dedup is True`.
  - `test_get_queue_reads_redrive_policy` — `orders` with `RedrivePolicy` JSON
    `{"deadLetterTargetArn": <dlq arn>, "maxReceiveCount": 5}` → `dead_letter_arn == <dlq arn>`,
    `max_receive_count == 5`.
  - `test_get_queue_without_redrive_policy_has_no_dead_letter` → both `None`.
  - `test_get_queue_malformed_redrive_policy_has_no_dead_letter` — Stubber returning
    `{"Attributes": {..., "RedrivePolicy": "not json"}}` → both `None`, no exception.
  - `test_get_queue_kms_encryption_label` — `KmsMasterKeyId="alias/aws/sqs"` → `encryption == "SSE-KMS (alias/aws/sqs)"`.
  - `test_get_queue_sse_sqs_encryption_label` — Stubber with `SqsManagedSseEnabled: "true"` → `"SSE-SQS"`.
  - `test_get_queue_missing_queue_raises_not_found` — URL of a never-created queue → `QueueNotFoundError`.
  - `test_purge_queue_empties_queue` — send 2, purge, `get_queue().available == 0`.
  - `test_purge_in_progress_maps_to_friendly_error` — Stubber `add_client_error("purge_queue",
    service_error_code="AWS.SimpleQueueService.PurgeQueueInProgress")` → `AwsError` whose `message` equals the
    purge-in-progress copy.

- [ ] **Step 2: Run and confirm they fail**

Run: `uv run --frozen pytest tests/test_sqs_gateway.py -v`
Expected: FAIL (`url` missing, `get_queue` undefined).

- [ ] **Step 3: Implement**

`_to_summary` keeps the URL. `get_queue` calls `get_queue_attributes(QueueUrl=url, AttributeNames=["All"])`, name
from the URL's last segment, ints from the `Approximate*` and setting attributes (missing → 0). Redrive policy:
`json.loads` inside `try`, any `ValueError`/`KeyError`/`TypeError` → both `None`. Not found: a `ClientError` whose
code is `AWS.SimpleQueueService.NonExistentQueue` or `QueueDoesNotExist` → `QueueNotFoundError(f"Queue {name} does
not exist.")`; codes `AWS.SimpleQueueService.PurgeQueueInProgress` / `PurgeQueueInProgress` from `purge_queue` →
`AwsError` with the purge-in-progress copy; everything else via `map_botocore_error`. Update `make_queue` in fakes.

- [ ] **Step 4: Run the full suite**

Run: `make test`
Expected: PASS (list-screen tests still pass with the new `make_queue`).

- [ ] **Step 5: Commit**

```bash
git add src/awst/aws/models.py src/awst/aws/sqs.py tests/fakes.py tests/test_sqs_gateway.py
git commit -m "Add SQS get_queue and purge_queue to the gateway"
```

### Task 2: Formatting helpers

**Files:**
- Modify: `src/awst/screens/formatting.py`
- Test: `tests/test_formatting.py`

**Interfaces:**
- Produces:
  - `human_duration(seconds: int) -> str`
  - `count_with_delta(current: int, previous: int | None) -> str`

- [ ] **Step 1: Write the failing tests**
  - `test_human_duration` parametrized: `0 → "0s"`, `30 → "30s"`, `90 → "90s"`, `300 → "5 min"`,
    `3600 → "1 hour"`, `7200 → "2 hours"`, `86400 → "1 day"`, `345600 → "4 days"`, `1209600 → "14 days"`.
    Rule: largest of day/hour/min that divides evenly (and ≥ 1 of that unit), otherwise seconds.
  - `test_count_with_delta` parametrized: `(12408, None) → "12,408"`, `(12408, 12408) → "12,408"`,
    `(12408, 12096) → "12,408 (+312)"`, `(12368, 12408) → "12,368 (−40)"` (U+2212 minus), `(0, 5) → "0 (−5)"`.

- [ ] **Step 2: Run and confirm they fail**

Run: `uv run --frozen pytest tests/test_formatting.py -v`
Expected: FAIL (ImportError).

- [ ] **Step 3: Implement both helpers** in `formatting.py`, reusing `_MINUTE`/`_HOUR`/`_DAY`.

- [ ] **Step 4: Run tests**

Run: `make test`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/awst/screens/formatting.py tests/test_formatting.py
git commit -m "Add duration and count-delta formatting helpers"
```

### Task 3: Queue detail screen (load, render, copy, refresh, errors)

**Files:**
- Create: `src/awst/screens/queue_detail.py`
- Modify: `tests/fakes.py` (`FakeSqsGateway` grows `get_queue`/`purge_queue`; add `make_queue_detail`)
- Test: `tests/test_queue_detail_screen.py`

**Interfaces:**
- Consumes: `QueueDetail`, `QueueNotFoundError` (Task 1); `human_duration`, `count_with_delta` (Task 2);
  `human_size`, `relative_age`.
- Produces:
  - `QueueInspector(Protocol)` with `get_queue(self, url: str) -> QueueDetail` and `purge_queue(self, url: str) -> None`
  - `QueueDetailScreen(Screen[None])`, `__init__(self, gateway: QueueInspector, name: str, url: str,
    refresh_interval: float = 5.0)`
  - Widget ids: `#counts` (Static), `#status` (Static, the "Updated …" line), `#settings` (Static), `#error` (Static)
  - Bindings: escape Back, `r` Refresh, `c` Copy URL, `p` Purge (Task 5 implements purge; add the binding there)
  - `FakeSqsGateway(..., details: list[QueueDetail] | None = None, get_error: AwsError | None = None,
    purge_error: AwsError | None = None)`; `get_queue` records the URL in `self.get_calls: list[str]`, raises
    `get_error` if set, else returns the next item of `details` (repeating the last once exhausted);
    `purge_queue` records into `self.purged: list[str]` and raises `purge_error` if set. `get_error` and `details`
    are plain attributes so tests can change them between polls.
  - `make_queue_detail(name: str = "orders", **overrides: object) -> QueueDetail` — standard queue, available 12408,
    in_flight 230, delayed 0, visibility 30, retention 345600, delay 0, wait 20, max size 262144, encryption
    `"SSE-SQS"`, DLQ `arn:aws:sqs:eu-west-1:123456789012:orders-dlq` with max receive 5.

Layout (labels are the builder's call, values are not):

```
Available       12,408
In flight          230
Delayed              0
Updated just now

Settings
Type            Standard
Visibility      30s
Retention       4 days
Delivery delay  0s
Receive wait    20s
Max size        256.0 KB
Encryption      SSE-SQS
Dedup           —
Dead-letter     orders-dlq (after 5 receives)
ARN             arn:aws:sqs:…:orders
URL             https://sqs.…/orders
```

The dead-letter line shows the DLQ's name (ARN's last `:` segment); `—` when absent.

- [ ] **Step 1: Write the failing tests** (harness app like `tests/test_function_detail_screen.py`'s
  `DetailScreenApp`, pushing `QueueDetailScreen(gateway, "orders", URL)`; settle with
  `app.workers.wait_for_complete()` + `pilot.pause()`):
  - `test_counts_and_settings_render` — `#counts` contains `"12,408"`, `"230"`; `#settings` contains `"Standard"`,
    `"30s"`, `"4 days"`, `"20s"`, `"256.0 KB"`, `"SSE-SQS"`, `"orders-dlq (after 5 receives)"`, the URL;
    `sub_title == "orders"`; `gateway.get_calls == [URL]`.
  - `test_standard_queue_shows_dash_for_dedup` / `test_fifo_queue_shows_dedup_on` — Dedup line `—` vs `on`.
  - `test_no_dead_letter_shows_dash`.
  - `test_first_load_shows_no_delta` — `"(+"` and `"(−"` not in `#counts`.
  - `test_c_copies_url` — monkeypatch `App.copy_to_clipboard` (as `_record` does) → recorded `[URL]`.
  - `test_c_before_load_does_nothing`.
  - `test_error_before_load_shows_error_panel` — `get_error` set → `#error` visible with the message.
  - `test_manual_refresh_error_after_load_notifies` — load, set `get_error`, press `r` → one notification with the
    message; last counts still shown.
  - `test_queue_deleted_after_load_notifies_and_pops` — load, set `get_error=QueueNotFoundError(...)`, press `r` →
    notification and the screen is popped.

- [ ] **Step 2: Run and confirm they fail**

Run: `uv run --frozen pytest tests/test_queue_detail_screen.py -v`
Expected: FAIL (module missing).

- [ ] **Step 3: Implement `QueueDetailScreen`** following `FunctionDetailScreen`: `_fetch_detail` thread worker
  (`exclusive=True, exit_on_error=False`), `on_worker_state_changed` filtered on worker name, `_loaded` flag,
  `_show_error` panel before first load, notify after (for a manual `r` only — Task 4 adds the background path).
  Keep `self._previous: QueueDetail | None` (last successful detail) and `self._updated_at: datetime | None`;
  render counts via `count_with_delta(current, previous_value_or_None)`.

- [ ] **Step 4: Run tests**

Run: `make test`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/awst/screens/queue_detail.py tests/fakes.py tests/test_queue_detail_screen.py
git commit -m "Add SQS queue detail screen"
```

### Task 4: Auto-refresh with delta and quiet background failures

**Files:**
- Modify: `src/awst/screens/queue_detail.py`
- Test: `tests/test_queue_detail_screen.py`

**Interfaces:**
- Consumes: Task 3's screen and fake.
- Produces: `QueueDetailScreen.poll(self) -> None` — public timer callback: re-renders `#status` and starts a
  background fetch. Tests call it directly instead of waiting on the interval; the harness passes
  `refresh_interval=3600` so the real timer never fires during tests.

Behaviour:
- `on_mount` creates the timer with `self.set_interval(refresh_interval, self.poll, pause=True)`; it is resumed
  after the first successful load.
- `on_screen_suspend` pauses the timer; `on_screen_resume` resumes it and, if `_loaded`, fetches immediately (the
  first resume, during the initial push, must not cause a second fetch).
- `r` calls `timer.reset()` then fetches (manual).
- Each fetch is tagged manual or background (an instance flag set before starting the worker). On error after first
  load: manual → notify (Task 3); background → no notify, `#status` shows
  `refresh failed: <message>, retrying` with error styling. Any later success restores `Updated <relative_age>`.
- Delta compares against the last *successful* detail.

- [ ] **Step 1: Write the failing tests**
  - `test_poll_fetches_again_and_shows_delta` — `details=[detail(available=100), detail(available=412)]`; load,
    call `app.screen.poll()`, settle → `#counts` contains `"412 (+312)"`; `len(get_calls) == 2`.
  - `test_unchanged_count_shows_no_delta` — two identical details → no `"(+"`/`"(−"`.
  - `test_background_failure_keeps_values_and_does_not_notify` — load, set `get_error`, `poll()` → `#counts` still
    shows the first values, `#status` contains `"refresh failed"` and the message, zero notifications.
  - `test_recovery_clears_failure_and_deltas_against_last_success` — `details=[100, 150]`: load (100), set
    `get_error`, `poll()`, clear `get_error`, `poll()` → `#status` lacks `"refresh failed"`, `#counts` has
    `"150 (+50)"`.
  - `test_leaving_screen_stops_polling` — load, press escape, assert the timer is stopped (screen unmounted) and that
    `len(get_calls)` does not grow after `pilot.pause(0.2)` with a harness using `refresh_interval=0.05`.
  - `test_timer_fires_on_interval` — harness with `refresh_interval=0.05`; after `pilot.pause(0.3)`,
    `len(get_calls) >= 2`.

- [ ] **Step 2: Run and confirm they fail**

Run: `uv run --frozen pytest tests/test_queue_detail_screen.py -v`
Expected: the new tests FAIL.

- [ ] **Step 3: Implement** the timer, `poll`, suspend/resume handlers, manual/background flag, and status line.

- [ ] **Step 4: Run tests**

Run: `make test`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/awst/screens/queue_detail.py tests/test_queue_detail_screen.py
git commit -m "Auto-refresh SQS queue counts every 5 seconds with deltas"
```

### Task 5: Purge

**Files:**
- Modify: `src/awst/screens/queue_detail.py`
- Test: `tests/test_queue_detail_screen.py`

**Interfaces:**
- Consumes: `ConfirmScreen` (`src/awst/screens/confirm.py`), `QueueInspector.purge_queue`.
- Produces: binding `("p", "purge", "Purge")`; `_purge` thread worker in `group="purge"`, `exit_on_error=False`.

- [ ] **Step 1: Write the failing tests**
  - `test_p_then_y_purges_and_notifies` — load, press `p`, `y`, settle → `gateway.purged == [URL]`; one notification
    equal to the purge-success copy.
  - `test_p_then_n_does_not_purge` → `purged == []`.
  - `test_confirm_question_names_queue` — after `p`, the modal's `#question` text equals the confirmation copy with
    `orders`.
  - `test_purge_error_notifies` — `purge_error=AwsError(<purge-in-progress copy>)` → notification with that copy,
    severity error.
  - `test_no_polling_while_confirm_open_and_fetch_on_return` — harness `refresh_interval=0.05`; load, press `p`,
    record `len(get_calls)`, `pilot.pause(0.3)` → unchanged; press `n`, settle → grew by exactly 1.

- [ ] **Step 2: Run and confirm they fail**

Run: `uv run --frozen pytest tests/test_queue_detail_screen.py -v`
Expected: the new tests FAIL.

- [ ] **Step 3: Implement** `action_purge` (push `ConfirmScreen`, callback starts `_purge` on yes), worker result
  handling in `on_worker_state_changed` keyed on worker name `_purge`.

- [ ] **Step 4: Run tests**

Run: `make test`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/awst/screens/queue_detail.py tests/test_queue_detail_screen.py
git commit -m "Purge an SQS queue from its detail screen"
```

### Task 6: Wire into the list and app, update docs

**Files:**
- Modify: `src/awst/screens/queues.py`
- Modify: `src/awst/app.py` (`sqs_gateway` type and constructor parameter)
- Modify: `CLAUDE.md`, `README.md`
- Test: `tests/test_queue_list_screen.py`, `tests/test_app.py`

**Interfaces:**
- Consumes: `QueueInspector`, `QueueDetailScreen` (Tasks 3–5).
- Produces: `QueueGateway(QueueLister, QueueInspector, Protocol)` in `queues.py` (mirrors `FunctionGateway`);
  `QueueListScreen.__init__(self, gateway: QueueGateway)`; `AwstApp.sqs_gateway -> QueueGateway`.

- [ ] **Step 1: Write the failing tests**
  - `test_enter_opens_queue_detail` (list screen) — list with `make_queue("orders")` and a detail; press enter →
    `isinstance(app.screen, QueueDetailScreen)`, `gateway.get_calls == [make_queue("orders").url]`.
  - `test_list_makes_no_get_queue_calls` — after loading 3 queues, `gateway.get_calls == []`.

- [ ] **Step 2: Run and confirm they fail**

Run: `uv run --frozen pytest tests/test_queue_list_screen.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement** `on_data_table_row_selected` as in `functions.py:70`, pushing
  `QueueDetailScreen(self._gateway, summary.name, summary.url)`; update the protocol and `AwstApp` types. Update the
  SQS line in `README.md` and the SQS description in `CLAUDE.md` (Enter opens a detail with auto-refreshing counts
  and deltas every 5s, settings, dead-letter target; `r` refreshes, `c` copies the URL, `p` purges after y/n) and add
  `queue_detail.py` to the screens list in the Architecture section.

- [ ] **Step 4: Run the full check**

Run: `make test && make coverage`
Expected: PASS, coverage ≥ 75%.

- [ ] **Step 5: Commit**

```bash
git add src/awst/screens/queues.py src/awst/app.py CLAUDE.md README.md tests/test_queue_list_screen.py tests/test_app.py
git commit -m "Open SQS queue detail from the queue list"
```
