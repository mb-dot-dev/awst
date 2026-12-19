# SQS queue detail screen — design

## Intent

The SQS list shows only name and type, and Enter does nothing. The reason to look at a queue is to check whether
messages are piling up — and that is a trend, not a single number. Enter on a queue should open a detail screen that
shows the message counts and keeps them fresh, with the change since the last poll, so a growing or draining backlog
is visible at a glance without leaving the terminal.

## Goals

- Enter on a row in the SQS queue list opens a detail screen for that queue.
- Message counts (available, in flight, delayed) at the top, auto-refreshed every 5 seconds, each with the change
  since the previous successful poll (e.g. `12,408 (+312)`), plus an "Updated Xs ago" line.
- Below the counts: settings that explain a pile-up (type, visibility timeout, retention, delivery delay, receive wait
  time, max message size, encryption, content-based deduplication for FIFO), the dead-letter target with its max
  receive count, then ARN and URL.
- `r` refreshes now and restarts the 5-second countdown; `c` copies the queue URL; `p` purges after the y/n
  confirmation; escape goes back.

## Non-goals

- Queues that use this one as their dead-letter queue (`ListDeadLetterSourceQueues`): an extra paginated call that
  doesn't answer "is it backing up?".
- Age of oldest message (CloudWatch metric, not an SQS attribute), peeking/sending/deleting messages, editing
  attributes, redrive.
- Any change to what the list screen fetches beyond keeping the queue URL it already receives.

## Anti-goals

- Per-queue API calls from the list screen.
- A notification pop-up every 5 seconds when background refreshes keep failing.
- Requests piling up behind a slow call, or polling continuing after the screen is left.
- A purge that looks like it did nothing: the counts can lag for up to a minute and the screen must say so.

## Approaches

- **A. Screen timer — chosen.** `set_interval(5, …)` triggers the same exclusive thread worker `r` uses, so a new
  fetch cancels a stale one. Paused while another screen is on top (screen suspend/resume), stopped on leave. One
  `GetQueueAttributes(All)` per tick, so counts and settings always agree.
- **B. Long-running worker loop** (fetch, sleep, repeat). Less code up front, but cancelling on leave, pausing for the
  confirm modal, and restarting on `r` are all manual and race-prone. Rejected.
- **C. Timer polling only the count attributes**, settings fetched once. Same number of calls, a second code path for
  a few bytes. Rejected.

## Design

- **Model:** `QueueSummary` gains `url: str` (the list already receives it; `_to_summary` stops discarding it).
  New frozen `QueueDetail` in `models.py`: name, url, arn, is_fifo, available, in_flight, delayed (ints),
  visibility_timeout_s, retention_s, delay_s, receive_wait_s, max_message_size, encryption label (`SSE-SQS`,
  `SSE-KMS (<key id>)`, or none), content_based_dedup (bool | None — None for standard), dead-letter target ARN and
  max receive count (both optional, parsed from the `RedrivePolicy` JSON). New `QueueNotFoundError(AwsError)`.
- **Gateway:** `SqsGateway.get_queue(url) -> QueueDetail` — one `get_queue_attributes(AttributeNames=["All"])` call;
  `QueueDoesNotExist` / `AWS.SimpleQueueService.NonExistentQueue` map to `QueueNotFoundError`, everything else via
  `map_botocore_error`. `SqsGateway.purge_queue(url)` — `purge_queue`; `PurgeQueueInProgress` maps to an `AwsError`
  saying a purge already ran in the last 60 seconds.
- **Screen:** `screens/queue_detail.py`, `QueueDetailScreen`, structured like `FunctionDetailScreen` (thread worker,
  loading state, full-page error panel before the first load). Counts block on top, then a "Settings" heading and
  the settings text, rendered as `Text` (not markup). Durations shown human-readable (`30s`, `4 days`), sizes via
  `human_size`, counts with thousands separators.
  - Auto-refresh: an interval timer started on mount, paused on screen suspend and resumed on resume (resume also
    fetches immediately), stopped on unmount. `r` resets the timer and fetches now.
  - Delta: compares each count against the previous successful poll; shown as `(+n)` / `(−n)`, omitted on the first
    load and when unchanged.
  - Background failure after the first load: last values stay, the "Updated" line turns error-coloured and reads
    `refresh failed: <message>, retrying`; no notification. A manual `r` failure still notifies.
  - Queue deleted while open (`QueueNotFoundError` after first load): notify and pop the screen, as the Lambda screen
    does.
  - Purge: `p` pushes `ConfirmScreen("Purge all messages from <name>? This cannot be undone.")`; on yes, a worker
    in its own group calls `purge_queue`, then notifies "Purge requested — counts may take up to a minute to drop."
    Failure notifies with the error.
- **List screen:** `QueueListScreen` handles row selection and pushes the detail screen with the summary's URL; its
  gateway protocol grows `get_queue` and `purge_queue`, and `AwstApp.sqs_gateway`'s type follows.
- **Tests:** gateway tests with moto (attributes incl. FIFO + redrive policy + KMS, not found, purge, purge in
  progress via Stubber if moto doesn't raise it); screen tests with `FakeSqsGateway` (counts and settings render,
  delta after a second poll, timer-driven refresh, background-failure line, `r` resets, purge confirm yes/no,
  not-found pops, copy URL, Enter from the list). Timer tests drive refresh by calling the tick directly or with a
  short interval injected via the constructor, not by sleeping 5 seconds.
- **Docs:** update the SQS entry in `CLAUDE.md` and README.

## Left to the builder

Exact labels and field order within Settings, duration formatting helper shape, and whether the interval is a
constructor parameter or a class attribute overridden in tests.
