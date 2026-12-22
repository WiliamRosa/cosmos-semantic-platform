# Checking a model in CI

A semantic model is code: a pull request that renames a column, removes a measure or changes a
business rule can break a metric that someone else depends on. Run `cosmos validate` and
`cosmos check` on every pull request of your model repository, and a broken reference or a
failing rule test shows on the line of the YAML file that caused it.

> `cosmos diff` is new and not yet in a published release (see the
> [changelog](../CHANGELOG.md)). Until the next release, install from the repository:
> `pip install "git+https://github.com/WiliamRosa/cosmos-semantic-platform"`.

## The commands

| Command | Checks | Exits with 1 when |
| --- | --- | --- |
| `cosmos validate -m semantic` | References, entities, join paths, row filters, the glossary and business rules | Any issue is an error (warnings do not fail) |
| `cosmos validate -m semantic -c connections.yml` | The same, with each threshold alert read in the SQL dialect of its data source. Only each source's `type` is read, so no credentials are needed | Any issue is an error |
| `cosmos check -m semantic` | The business rules' tests, on DuckDB, and the verified questions, planned as an agent asks them, without touching a data source | A rule test fails, a verified question cannot be asked, or the model is invalid |
| `cosmos check -m semantic -c connections.yml --run-questions` | Also runs the verified questions on the data source and compares their `expect` rows | A verified question fails or cannot run |
| `cosmos check -m semantic -c connections.yml --cases reconciliations.yml` | Also the reconciliation cases against the legacy reports | A case fails or cannot run |
| `cosmos check -m semantic -c connections.yml --freshness fail` | Also the freshness of each model that declares `freshness` (done anyway with `--cases` or `--run-questions`) | A model is stale or its freshness cannot be checked; with `--freshness warn`, never |
| `cosmos check -m semantic -c connections.yml --alerts warn` | Also the threshold alerts the model declares, with an optional webhook or email. On by default in `warn` mode whenever the check opens the data source (with `--cases`, `--run-questions` or `--freshness`); `--alerts off` turns them off | Never with `--alerts warn` (the default); with `--alerts fail`, an alert fires or cannot be checked |

Both commands take two output formats for CI. The exit codes are the same in every format.

- **`--github`** prints each error and warning as a
  [GitHub Actions annotation](https://docs.github.com/en/actions/reference/workflow-commands-for-github-actions#setting-an-error-message),
  such as `::error file=semantic/ontology.yml,line=40,title=glossary.customer_region::...`.
  GitHub shows it on that line of the pull request's changed files and in the run summary. The
  rest of the output (the `ok:` summary, the `rule tests` count) stays as in the text mode.
  For `cosmos check`, a failing rule test points at its rule, a failing reconciliation case at
  the case in the cases file, a failing verified question at the question, a stale model at
  the time dimension that declares its `freshness` (a warning under `--freshness warn`), and a
  risky data source setting is a warning on `connections.yml`.
  A failing verified question's annotation carries the full detail, as the terminal does: the
  values that differ (`got {...}, expected {...}`, when the row counts match) or, for a question that cannot run, the
  whole error message. Annotations and job logs of a public repository are public, so run
  `--run-questions --github` only in a job whose logs the people allowed to see those values
  can read.
- **`--json`** (`cosmos validate`) prints a report for other tools:

  ```json
  {
    "ok": false,
    "models": 6,
    "measures": 15,
    "metrics": 20,
    "issues": [
      {
        "severity": "error",
        "member": "glossary.customer_region",
        "message": "`maps_to` points to `dimension:customers.nowhere`, which does not exist",
        "file": "semantic/ontology.yml",
        "line": 40
      }
    ]
  }
  ```

  `severity` is `error` or `warning`; `member` is the location the text mode prints. `file`
  (relative to the working directory when the file is under it) and `line` (where the member is
  declared) are present only when a model file declares the member: an issue about the model as
  a whole, such as a duplicate glossary concept, has neither. When a file cannot be read as a
  model, `ok` is false, the counts are null and the single issue names the file.
  `cosmos check --json` already prints the whole check run.

`--json` and `--github` cannot be combined.

## Stale data

A model can declare how old its data may be (`freshness: {max_age: 1 day}` on one time
dimension, see [the semantic model](semantic-model.md)). Every answer that reads it already
reports `data_through` and a `stale_data` warning (DEC-64). With a data source, `cosmos check`
runs the same query for each such model (DEC-90): the latest day with rows, in the project's
time zone, under the model's own row filters, with no day after today. It prints one line per
model and records it in the run (`freshness`), so the console's Checks page shows it next to
the reconciliations:

```text
freshness        0/1 fresh
orders               stale   data through 2026-12-08, age 3 days, max_age 1 day
```

> **Existing jobs change.** A `cosmos check --cases` or `--run-questions` job against a data
> source now measures freshness too and, by default, fails when a model is stale. Add
> `--freshness warn` (report only) or `--freshness off` to keep its previous exit code.

- **`--freshness fail`** (the default whenever the check opens the data source): a stale model
  fails the check, and so does one whose freshness query fails, or that has no row left after
  its row filters: it counts as `error`.
- **`--freshness warn`**: the same lines and annotations as warnings; the exit code ignores
  freshness.
- **`--freshness off`**: freshness is not checked.

`--freshness fail` or `warn` alone opens the data source for freshness only: the verified
questions stay planned and no case runs. The check runs as an operator, with no user: a model
whose row filters need a user attribute (`$user.region`) is `skipped`
(`reason: row_filters_need_user`), since its latest day differs per user; a personal or
sensitive time dimension is `skipped` (`reason: sensitive`); a model the planner refuses for
another reason, such as a row filter on an undeclared `$user` field, is an `error`
(`reason: model_error`); and a model on another data source than the check's is `skipped`.
On the console's Checks page, an older record of a model now skipped for its row filters keeps
the status it measured, with the day and the age withheld ([Data freshness on the Checks
page](console.md#data-freshness-on-the-checks-page)). The run keeps the day, the age, `max_age`
and the status, never a value, the SQL or a database message.
An error's full message is printed in the terminal only; a `--github` annotation carries the
error type, since annotations are public on a public repository.

The console's Fresh trust badge reads the latest measured entry of each model from the runs log
(DEC-116), so the catalog runs no data query. It says unknown once that entry is older than the
model's `max_age`: schedule the check at least that often (for `max_age: 1 day`, daily), with
`--freshness warn` if stale data should not fail the job.

## Threshold alerts

A model can declare threshold alerts on its metrics, such as "daily net revenue below 5,000 for
3 days" (`alerts`, DEC-110, see [the semantic model](semantic-model.md#threshold-alerts)). With
a data source, `cosmos check` evaluates each one through the same planner and evidence as any
answer, prints one line per alert with its values per period and the answer's `result_hash`,
and records it in the run (`alerts`):

```text
alerts           1/2 firing (alerts only warn)
daily_net_revenue_low    firing  net_revenue below 5000 for 3 days: 2026-12-09 4,210.5, 2026-12-10 3,880.74, 2026-12-11 4,117.43; result_hash 7423ba271af7
weekly_orders_spike      ok      order_count above 200 for 2 weeks: 2026-11-23 91, 2026-11-30 67; result_hash b514a1314165
```

Alerts notify; they never act on another system.

> **The values reach the CI log.** `cosmos check` prints each alert's values per period in the
> terminal, so in CI they are in the job log: anyone who can read the repository's Actions logs
> sees them, which on a public repository is everyone. Run alerts in a job whose logs only
> people allowed to see those numbers can read (a private repository, or a scheduled job in a
> private one), or use `--alerts off` in jobs with public logs.
>
> **Keep the webhook URL away from forks.** Store it as a repository or environment secret and
> pass it as `COSMOS_ALERTS_WEBHOOK` only to jobs that run trusted code: a scheduled job, or a
> `push` to the default branch. Never expose it to `pull_request` jobs from forks (and never use
> `pull_request_target` to run a fork's code with it): a fork's change could read the secret or
> send fabricated alerts with it.

- **`--alerts warn`** (the default): a firing alert is printed (with `--github`, a warning
  annotation) and sent to the webhook and the email; the exit code ignores alerts, so existing jobs do not
  start failing.
- **`--alerts fail`**: a firing alert, or one that cannot be checked, also fails the check.
- **`--alerts off`**: alerts are not evaluated.

**On by default.** You do not need `--alerts` for them to run: whenever `cosmos check` opens
the data source (`--cases`, `--run-questions`, `--freshness fail|warn`), it also evaluates the
model's alerts in `warn` mode. The exit code does not change, but the values per period are
printed and, with a webhook set, sent. Pass `--alerts off` to turn this off, for example in a
job whose logs are public. `--alerts fail` or `warn` alone opens the data source for the alerts
only. The
check runs as an operator, with no user: an alert whose metric reads a model with row filters
that need a user attribute is `skipped` (`reason: row_filters_need_user`), and an alert on a
metric of another data source than the check's is `skipped`.

**The runs log keeps no value.** An entry keeps the alert, its condition, the periods checked,
how many of the latest ones in a row meet the condition (`periods_met`), the status (`firing`,
`ok`, `skipped` or `error`) and the evidence hashes of the answer (`query_id`, `model_hash`,
`sql_hash`, `result_hash`). The values per period appear only in the terminal, in
`cosmos check --json` (`values`), in the webhook's payload and in the email. A `--github` annotation names the
alert and its condition, never a value.

### The webhook

`--alerts-webhook URL` (or `COSMOS_ALERTS_WEBHOOK`) sends one HTTP POST of a JSON payload when
at least one alert fires; nothing is sent otherwise.

```json
{
  "event": "cosmos.alerts.firing",
  "run_id": "run_3f2a9c1d0b7e4a65",
  "at": "2026-12-12T21:00:03+00:00",
  "model_hash": "23560f56…",
  "data_source": "local",
  "alerts": [
    {
      "name": "daily_net_revenue_low",
      "summary": "net_revenue below 5000 for 3 days",
      "description": "Net revenue of completed orders below 5,000 a day for 3 days in a row",
      "owner": "controllership",
      "metric": "net_revenue",
      "time_dimension": "orders.ordered_at",
      "grain": "day",
      "filters": ["{orders.status} = 'completed'"],
      "condition": "below",
      "threshold": 5000.0,
      "for": 3,
      "as_of": "2026-12-12",
      "periods": [
        {"period": "2026-12-09", "value": 4210.5, "met": true},
        {"period": "2026-12-10", "value": 3880.74, "met": true},
        {"period": "2026-12-11", "value": 4117.43, "met": true}
      ],
      "evidence": {"query_id": "q_…", "model_hash": "…", "sql_hash": "…", "result_hash": "…"}
    }
  ]
}
```

- **https only.** An `http` URL is refused, except to `localhost` or a loopback address with
  `--alerts-webhook-allow-local-http` (for testing).
- **No redirect is followed**, so the payload never reaches a host nobody configured; the
  request times out after 10 seconds.
- **The URL is never printed or recorded in full**, since it often carries a secret token: the
  terminal, the annotations and the runs log (`alerts_webhook`) show its scheme and host only.
  Keep it in a CI secret and pass it as `COSMOS_ALERTS_WEBHOOK`.
- **A failed delivery is a warning**, recorded in the run as `alerts_webhook.status: failed`
  with the HTTP status or the kind of connection error; it never changes the exit code.
- The payload carries the metric values: send it only to a receiver allowed to see them.
- **The request honours `HTTP_PROXY`, `HTTPS_PROXY` and `NO_PROXY`**, as Python's `urllib`
  does, also in the local-http test mode: with a proxy set, add `localhost,127.0.0.1` to
  `NO_PROXY` to reach a local receiver directly.

### The email

`--alerts-email TO[,TO...]` (or `COSMOS_ALERTS_EMAIL`) sends one plain-text email over SMTP when
at least one alert fires; nothing is sent otherwise. It can go with the webhook or alone. The
subject names how many alerts fire and the project (`[cosmos] 1 alert firing in shop`, from the
model folder, or the folder that holds it when the model folder is `semantic`); the body lists
each firing alert with its values per period and its `result_hash`, followed by the webhook's
JSON payload.

| Option | Environment variable | Default |
|---|---|---|
| `--alerts-email TO[,TO...]` | `COSMOS_ALERTS_EMAIL` | none: no email |
| `--alerts-smtp-host` | `COSMOS_SMTP_HOST` | required |
| `--alerts-smtp-port` | `COSMOS_SMTP_PORT` | 587 with STARTTLS, 465 with TLS |
| `--alerts-smtp-from` | `COSMOS_SMTP_FROM` | required |
| `--alerts-smtp-user` | `COSMOS_SMTP_USER` | none: no login |
| `--alerts-smtp-security starttls\|tls` | `COSMOS_SMTP_SECURITY` | `tls` on port 465, `starttls` otherwise |
| none | `COSMOS_SMTP_PASSWORD` | required with a user |

```yaml
      - run: cosmos check -m semantic -c connections.yml --alerts warn
        env:
          COSMOS_ALERTS_EMAIL: controllership@example.com
          COSMOS_SMTP_HOST: smtp.example.com
          COSMOS_SMTP_FROM: cosmos@example.com
          COSMOS_SMTP_USER: ${{ secrets.COSMOS_SMTP_USER }}
          COSMOS_SMTP_PASSWORD: ${{ secrets.COSMOS_SMTP_PASSWORD }}
```

- **TLS is required.** With `starttls` the message and the login go out only after STARTTLS
  succeeds; a server that does not offer it is a failed delivery, never a fallback to
  plaintext. With `tls` the connection is TLS from the start (SMTPS). The server's certificate
  and host name are verified. Plaintext is accepted only to `localhost` or a loopback address
  with `--alerts-email-allow-local-plaintext` (for testing, such as a local mail catcher).
- **The password has no option.** It is read from `COSMOS_SMTP_PASSWORD` only, so it never
  appears in a command line or a shell history. Keep it, and the user, in CI secrets, and
  away from fork pull requests as for the webhook.
- **No address and no secret is printed or recorded.** The terminal, the annotations and the
  runs log (`alerts_email`) show the server, the mode and the number of recipients only
  (`smtp+starttls://smtp.example.com:587 (2 recipients)`), never a recipient, the user or the
  password.
- **Recipients and sender are plain addresses** (`name@example.com`, comma separated); a
  display name, a line break or anything else is refused before connecting.
- **A failed delivery is a warning**, recorded in the run as `alerts_email.status: failed`
  with the SMTP status code or the kind of error, never the server's message (it may quote the
  user or an address); it never changes the exit code. When the server refuses only some
  recipients, the delivery is `sent` with the number `refused`. The connection times out after
  10 seconds.
- The email carries the metric values, the alert's filters, owner and description, and the
  webhook's JSON. Mail is stored and forwarded: send it only to an internal list of people
  allowed to see those values. Its values read as on the terminal (`1,234,567.5`).

## A workflow for a model repository

Save this as `.github/workflows/cosmos.yml` in the repository that holds your `semantic/`
folder. It needs no credentials: validation and rule tests read only the YAML.

```yaml
name: cosmos

on:
  pull_request:
  push:
    branches: [main]

permissions:
  contents: read

jobs:
  model:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v6
      - name: Validate the model
        run: uvx --from cosmos-semantic cosmos validate -m semantic --github
      - name: Run the business rules' tests
        run: uvx --from cosmos-semantic cosmos check -m semantic --github
```

Without uv, replace the two `uvx` steps with `pip install cosmos-semantic` (after
`actions/setup-python`) and plain `cosmos ...` commands. Pin `cosmos-semantic` to a version
(`uvx --from cosmos-semantic==X.Y.Z`), and the actions to a commit SHA if your organization
requires it, so a new release does not change the result of an old pull request.

Run the commands from the repository root, as above: annotation paths are relative to the
working directory, and GitHub places an annotation only when its path is relative to the root.

Reconciliation cases query the data sources, so they need the connection's credentials as
repository secrets, passed as environment variables that `connections.yml` reads. Run them on
`push` to `main` or on a schedule rather than on pull requests from forks, which do not receive
secrets:

```yaml
      - name: Reconcile with the legacy reports
        if: github.event_name != 'pull_request'
        env:
          COSMOS_PG_URI: ${{ secrets.COSMOS_PG_URI }}
        run: >
          uvx --from "cosmos-semantic[postgres]" cosmos check -m semantic
          -c connections.yml --cases reconciliations.yml --github
```

To keep the report as a build artifact, write it with `--json` to a file and upload it:
`cosmos validate -m semantic --json > validate.json`.

## What a change does: `cosmos diff`

`cosmos validate` says whether the new model is correct; `cosmos diff` says what it changes, so a
reviewer sees the effect of a pull request before approving it. It compares two versions of a
model:

```bash
cosmos diff old/semantic new/semantic                 # two folders (or files)
cosmos diff --base origin/main -m semantic            # the model against its version at a Git reference
cosmos diff --base origin/main -m semantic --cases reference/queries.yml --cases reconciliations.yml
```

It reports:

- **Members** added, removed or changed. For metrics, measures, dimensions and business rules it
  shows the fields that changed and the definition before and after: for metrics and measures
  the formula expanded down to aggregations over model columns, as the evidence envelope shows
  it (`SUM(orders.amount) WHERE {status} = 'completed'`). Changed concepts, systems, processes
  and models are listed by name.
- **Requests** whose generated SQL changes. Each `--cases` file (any file with a `cases:` list
  whose items have an `id` and a `request`, such as the reference queries or the reconciliation
  cases of `cosmos check`) is planned on both versions, and a request is listed when its
  `sql_hash` differs (`sql_changed`), when it no longer plans (`now_fails`, with the error) or
  when it plans only on the new version (`now_plans`). The SQL is generated for `--dialect`
  (a data source type, default `duckdb`); requests without `as_of` use `--as-of` or today on
  both versions.
- **Impact**: the metrics, measures, rules, concepts and processes the changed members reach,
  and the owners of each, as `cosmos impact --changes-from` computes them.

Nothing runs on a data source, so it needs no credentials. The exit code is 0 whether or not
the versions differ: a model change is not an error. It is 1 when a version cannot be read or
compiled (run `cosmos validate` first for the details), when `--base` is not a Git reference
or a cases file cannot be read, and 2 for invalid arguments.

The three outputs:

- **text** (default): one line per change, with `before:` and `after:` under each member, then
  the affected members and owners. An unchanged model prints
  `no changes between the two model versions`.
- **`--github`**: each changed member as a `notice` annotation on its line in the new version
  (a removed member has no line), each request whose SQL changes as a `warning` on its case,
  and one `notice` per affected owner, then the one-line summary.
- **`--json`**:

  ```json
  {
    "changed": true,
    "dialect": "duckdb",
    "members": [
      {
        "kind": "metric",
        "name": "completed_revenue",
        "change": "changed",
        "fields": ["filter"],
        "before": {"spec": {"...": "..."}, "formula": "SUM(orders.amount) WHERE {status} = 'completed'"},
        "after": {"spec": {"...": "..."}, "formula": "SUM(orders.amount) WHERE {status} IN ('completed', 'pending')"}
      }
    ],
    "requests": {
      "compared": 18,
      "changed": [
        {
          "file": "reference/queries.yml",
          "id": "R14",
          "title": "...",
          "change": "sql_changed",
          "before": {"sql_hash": "96ddae31...", "error": null},
          "after": {"sql_hash": "e4df20e2...", "error": null}
        }
      ]
    },
    "impact": {
      "affected": {"metrics": ["completed_revenue"], "...": []},
      "owners": {"sales-leadership": ["metric:completed_revenue"]},
      "removed": []
    }
  }
  ```

  `change` is `added`, `removed` or `changed`; `before` is null for an added member and `after`
  for a removed one. `impact` is null when no member changed.

In a workflow, `--base` needs the base commit in the checkout: fetch the full history
(`actions/checkout` with `fetch-depth: 0`) and compare with the pull request's base branch:

```yaml
      - name: What the change does
        if: github.event_name == 'pull_request'
        run: >
          uvx --from cosmos-semantic cosmos diff -m semantic --github
          --base origin/${{ github.base_ref }}
```

`--json` and `--github` cannot be combined. With several data sources, the SQL of every
request is generated in the one `--dialect`.
