# awst
AWS Console Terminal UI - based on [Textual](https://textual.textualize.io/).

Browse and manage AWS resources from the terminal using your existing AWS profiles (including SSO).

## Features

- **Profiles & regions** — pick a profile from `~/.aws/config` at startup; switch region any time with `ctrl+g`. Both pickers filter as you type.
- **SSO login** — when credentials have expired on an SSO profile, press `l` on a list screen to run the device login in-app.
- **CloudFormation** — list stacks; open a stack to see its overview (parameters, outputs), resources and events; delete a stack (with confirmation).
- **S3** — list buckets and empty them; browse objects by folder and permanently delete an object or a whole prefix (all versions).
- **Lambda** — list functions; open one to see its configuration and environment variables (masked until revealed), and copy a variable's value.
- **SQS** — list queues; open one to watch its message counts (auto-refreshed every 5 seconds, with the change since the last refresh), see its settings and dead-letter queue, copy its URL, or purge it.
- **SSM Parameter Store** — list parameters; view a parameter's details, reveal `SecureString` values on demand, and copy values to the clipboard.

## Keys

| Where | Key | Action |
|---|---|---|
| Anywhere | `ctrl+g` | Switch region |
| Home | `q` | Quit |
| List screens | `/` | Filter |
| | `r` | Refresh |
| | `m` | Load more |
| | `l` | SSO login (when credentials fail) |
| | `esc` | Clear filter / back |
| S3 buckets | `e` | Empty bucket |
| S3 objects | `d` | Delete object or prefix |
| Stack details | `d` | Delete stack |
| Function / parameter details | `s` | Reveal / hide values |
| | `c` | Copy value |

## Requirements

Python 3.14+ and [uv](https://docs.astral.sh/uv/).

## Development

```sh
make install-dev   # install dependencies
make test          # lint + type check + tests
uv run awst        # run the app
```
