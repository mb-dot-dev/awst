# Lambda function detail screen — design

## Intent

The Lambda list shows only name, runtime, memory, timeout, and age. To see how a function is configured, or to grab
an environment variable, you currently have to leave the terminal for the console. Enter on a function should open a
detail screen that answers "how is this configured?" without that trip.

## Goals

- Enter on a row in the Lambda function list opens a detail screen for that function.
- One scrolling page (like the SSM parameter detail screen): a configuration overview, then an Environment table.
- Environment values are masked by default; `s` reveals/hides all of them, `c` copies the highlighted variable's value.
- `r` re-masks and re-fetches; escape goes back.

## Non-goals

- **Logs.** Logs are checked in New Relic; no CloudWatch Logs gateway, client, or tab.
- Tabs, triggers, aliases, versions, concurrency, invoking, or editing the function.
- Any change to what the list screen fetches.

## Anti-goals

- Environment values visible without an explicit `s` — not all are secrets, but there is no reliable way to tell.
- A mask whose width leaks a value's length.
- Per-function API calls from the list screen (one call happens only when the detail screen opens).

## Approaches

- **A. One scrolling page — chosen.** Overview text followed by an Environment `DataTable`, all visible at once; the
  table takes focus so `c` acts on the highlighted row. Matches `parameter_detail.py`. Trade-off: many variables
  push below the fold (the page scrolls).
- **B. Two tabs (Overview | Environment)** like `stack_detail.py`. Room for future tabs, but an extra keypress and a
  near-empty Overview tab today. Rejected.
- **C. Overview only.** Rejected: environment variables are the main reason to open the screen.

## Design

- **Gateway:** `LambdaGateway.get_function(name) -> FunctionDetail`, one `get_function_configuration` call, botocore
  errors mapped via `map_botocore_error`; a missing function maps to a not-found error so the screen can say so.
- **Model:** frozen `FunctionDetail` in `models.py` with name, ARN, runtime (`""` for images), handler (`""` for
  images), package type, code size, memory, timeout, architecture(s), state, role, layer ARNs, last modified, and
  `environment: tuple[tuple[str, str], ...]` (sorted by key). Its docstring notes it holds secrets, as
  `ParameterDetail` does.
- **Screen:** `screens/function_detail.py`, `FunctionDetailScreen`, structured like `ParameterDetailScreen`
  (thread worker fetch, loading state, full-page error before first load, notify on refresh failure after it).
  Overview rendered as `Text` (not markup); layer ARNs shown by their short `name:version`. Environment section shows
  "none" when there are no variables. Bindings: escape Back, `r` Refresh, `s` Reveal/hide, `c` Copy value.
- **Masking:** a fixed-width mask for every environment value until revealed, reusing the constant mask from
  `formatting.py` (generalise the helper rather than duplicating it). Refresh re-masks immediately.
- **List screen:** `FunctionListScreen` handles row selection and pushes the detail screen; its gateway protocol grows
  `get_function`, and `AwstApp.lambda_gateway`'s type follows.
- **Tests:** gateway tests with moto (env vars, image function, not found); screen tests with `FakeLambdaGateway`
  (overview text, masked by default, reveal/hide, copy, refresh re-masks, error panel, Enter from the list).
- **Docs:** update the Lambda entry in `CLAUDE.md` and README.

## Left to the builder

Exact overview field order and labels, how "none" is shown, and the not-found wording.
