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
| `cosmos check -m semantic` | The business rules' tests, on DuckDB, and the verified questions, planned as an agent asks them, without touching a data source | A rule test fails, a verified question cannot be asked, or the model is invalid |
| `cosmos check -m semantic -c connections.yml --run-questions` | Also runs the verified questions on the data source and compares their `expect` rows | A verified question fails or cannot run |
| `cosmos check -m semantic -c connections.yml --cases reconciliations.yml` | Also the reconciliation cases against the legacy reports | A case fails or cannot run |
| `cosmos check -m semantic -c connections.yml --freshness` | Also records the freshness of each model that declares it, for the console's Fresh badge; with `--cases` or `--run-questions` it is recorded anyway | Never because of freshness: stale data is recorded, not a failure |

Both commands take two output formats for CI. The exit codes are the same in every format.

- **`--github`** prints each error and warning as a
  [GitHub Actions annotation](https://docs.github.com/en/actions/reference/workflow-commands-for-github-actions#setting-an-error-message),
  such as `::error file=semantic/ontology.yml,line=40,title=glossary.customer_region::...`.
  GitHub shows it on that line of the pull request's changed files and in the run summary. The
  rest of the output (the `ok:` summary, the `rule tests` count) stays as in the text mode.
  For `cosmos check`, a failing rule test points at its rule, a failing reconciliation case at
  the case in the cases file, a failing verified question at the question, and a risky data source setting is a warning on
  `connections.yml`.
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

## Data freshness

With a data source (`--freshness`, `--cases` or `--run-questions`), `cosmos check` measures each
model that declares `freshness` (DEC-116) with the same query an answer's evidence runs (DEC-64):
the latest local day with rows, under the model's own row filters (DEC-91), up to the check's
`as_of` (today in the project's time zone). The run records one `freshness` entry per model:

```json
{"model": "orders", "time_dimension": "orders.ordered_at", "max_age": "1 day",
 "max_age_days": 1, "as_of": "2026-12-08", "data_through": "2026-12-07", "age_days": 1,
 "status": "ok"}
```

`status` is `ok`, `stale` (`age_days` above `max_age`), `error` (the query failed, or no row
passed the row filters) or `skipped`: for a model on another data source than the check's (a
model without `data_source` is read from the default connection, as answers read it, so a check
with `--source` on another connection skips it), and for a model whose row filters need a user
attribute (`reason: row_filters_need_user`: the check runs with no user context, and such a
model's freshness differs per user). Without a data source, the check records and prints no
freshness at all, as before. The entry holds dates and a
status only: no metric value, no SQL, and for an error only its type (the terminal prints the
full message). The console's Fresh badge reads the latest measured entry of each model, and
says unknown once that entry is older than the model's `max_age`: schedule the check at least
that often (for `max_age: 1 day`, daily). Stale data does not change the exit code.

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
