# Checking a model in CI

A semantic model is code: a pull request that renames a column, removes a measure or changes a
business rule can break a metric that someone else depends on. Run `cosmos validate` and
`cosmos check` on every pull request of your model repository, and a broken reference or a
failing rule test shows on the line of the YAML file that caused it.

> `--json` and `--github` are new and not yet in a published release (see the
> [changelog](../CHANGELOG.md)). Until the next release, install from the repository:
> `pip install "git+https://github.com/WiliamRosa/cosmos-semantic-platform"`.

## The commands

| Command | Checks | Exits with 1 when |
| --- | --- | --- |
| `cosmos validate -m semantic` | References, entities, join paths, row filters, the glossary and business rules | Any issue is an error (warnings do not fail) |
| `cosmos check -m semantic` | The business rules' tests, on DuckDB, without touching a data source | A rule test fails, or the model is invalid |
| `cosmos check -m semantic -c connections.yml --cases reconciliations.yml` | Also the reconciliation cases against the legacy reports | A case fails or cannot run |

Both commands take two output formats for CI. The exit codes are the same in every format.

- **`--github`** prints each error and warning as a
  [GitHub Actions annotation](https://docs.github.com/en/actions/reference/workflow-commands-for-github-actions#setting-an-error-message),
  such as `::error file=semantic/ontology.yml,line=40,title=glossary.customer_region::...`.
  GitHub shows it on that line of the pull request's changed files and in the run summary. The
  rest of the output (the `ok:` summary, the `rule tests` count) stays as in the text mode.
  For `cosmos check`, a failing rule test points at its rule, a failing reconciliation case at
  the case in the cases file, and a risky data source setting is a warning on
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
