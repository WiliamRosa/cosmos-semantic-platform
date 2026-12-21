# Azure Marketplace Managed Application (first slice)

See [ADR 0015](../../docs/decisions/0015-azure-marketplace-managed-application.md) for why this is a Managed Application offer, not a SaaS offer, and what the first slice does and does not cover.

Everything here was validated end-to-end in a real subscription on 2026-11-21 (see the dated update in ADR 0015): image build, ACR push, Bicep deploy, and the actual Marketplace-style wizard and overview chrome via a private Service Catalog Managed Application. What is **not** done, since it needs the maintainer's own accounts and explicit approval each time: publishing the image anywhere public, and any Partner Center step (account enrollment, offer listing, certification, pricing).

## 1. Build the image

From the repository root:

```bash
docker build -f deploy/azure/Dockerfile -t cosmos-semantic-demo:local .
```

Smoke test locally:

```bash
docker run -d --name cosmos-demo -p 8080:8080 cosmos-semantic-demo:local
curl http://localhost:8080/healthz
curl -X POST http://localhost:8080/v1/query -H "Content-Type: application/json" -d '{"metrics":["revenue"]}'
# Console at http://localhost:8080/console
docker rm -f cosmos-demo
```

## 2. Push to a registry you control

`main.bicep`'s `containerImage` parameter defaults to a versioned public image, `ghcr.io/wiliamrosa/cosmos-semantic-demo:<version>` (0.7.0 today): a published offer should use a public image, since the customer's subscription needs no registry credentials to pull it, and a versioned tag, so a package always deploys the image it was certified with. Push a new tag for each release and update the default before building the package:

```bash
docker tag cosmos-semantic-demo:local ghcr.io/wiliamrosa/cosmos-semantic-demo:0.7.0
echo "$GITHUB_TOKEN" | docker login ghcr.io -u WiliamRosa --password-stdin
docker push ghcr.io/wiliamrosa/cosmos-semantic-demo:0.7.0
```

(Needs a GitHub token with `write:packages`.)

**Testing with a private registry instead** (e.g. your own Azure Container Registry, if you don't have that GitHub token scope handy): build remotely with `az acr build --registry <name> --image cosmos-semantic-demo:test -f deploy/azure/Dockerfile .`, no local push credentials needed. Then pass both `containerImage=<acr-login-server>/cosmos-semantic-demo:test` **and** `registryResourceId=<full ARM resource ID of the registry>` when deploying (step 4); the second parameter is what lets `main.bicep` grant `AcrPull` at the registry's own scope, in `acr-pull-role.bicep`. Expect the first deploy after creating a fresh identity to take a few extra minutes before the role takes effect; a container stuck failing on "unable to pull image using Managed identity" right after a first deploy is this, not a configuration error, retry the deployment once it's had a few minutes.

## 3. Compile the Bicep template

```bash
az bicep build --file deploy/azure/main.bicep --outfile deploy/azure/mainTemplate.json
```

`mainTemplate.json` is git-ignored; regenerate it whenever `main.bicep` changes. Needed both for a direct `az deployment group create` test and for the Partner Center package in step 5.

## 4. Test-deploy it in your own subscription

This is the step that actually spends Azure credit (a small amount: one scale-to-zero Container App, a Key Vault, a Log Analytics workspace). Review `main.bicep`'s resource list before running this.

```bash
az group create --name cosmos-semantic-test --location eastus2
az deployment group create \
  --resource-group cosmos-semantic-test \
  --template-file deploy/azure/mainTemplate.json \
  --parameters containerImage=ghcr.io/wiliamrosa/cosmos-semantic-demo:0.7.0
```

The deployment outputs `appUrl` and `consoleUrl`. Tear it down when done:

```bash
az group delete --name cosmos-semantic-test --yes
```

A plain `az deployment group create` does not show the wizard or the Managed Application overview/side-menu chrome, it is just a flat template deployment. To see that experience without a Partner Center offer, publish a **private Service Catalog Managed Application** in your own tenant instead (validated 2026-11-21):

```bash
az provider register --namespace Microsoft.Solutions   # once per subscription
az group create --name rg-cosmos-semantic-appdef --location eastus2

PRINCIPAL_ID=$(az ad signed-in-user show --query id -o tsv)
az managedapp definition create \
  --resource-group rg-cosmos-semantic-appdef \
  --name cosmos-semantic-demo \
  --location eastus2 \
  --display-name "Cosmos Semantic (demo)" \
  --description "Private test; not published anywhere." \
  --lock-level None \
  --authorizations "$PRINCIPAL_ID:8e3af657-a8ff-443c-a75c-2fe8c4bcb635" \
  --main-template @deploy/azure/mainTemplate.json \
  --create-ui-definition @deploy/azure/createUiDefinition.json
```

(`8e3af657-a8ff-443c-a75c-2fe8c4bcb635` is the built-in "Owner" role, granted here to yourself since you are both publisher and customer in this test.) Then in the Portal, open the definition's resource (**Home → rg-cosmos-semantic-appdef → cosmos-semantic-demo**) and use **Deploy from definition** to see the actual `createUiDefinition.json` wizard, then the resulting `Microsoft.Solutions/applications` resource's Overview blade and side menu. Nothing here is visible to anyone outside your own tenant; it never touches Partner Center.

Tear everything down when done:

```bash
az group delete --name cosmos-semantic-test --yes
az group delete --name rg-cosmos-semantic-appdef --yes
# plus the managed resource group an instance created, named after the instance (rg-cosmos-semantic-demo-<timestamp> or similar)
```

## Connect your own database

The wizard's **Data source** step chooses what the deployed instance answers from:

- **Demo data (e-commerce sample)**, the default: the bundled e-commerce model on the DuckDB file baked into the image, with no database to set up. With this choice the deployment is exactly the demo deployment it has always been: no Key Vault secret, no Container Apps secret, no extra environment variable.
- **My database**: your own **PostgreSQL** (including Azure Database for PostgreSQL) or **Azure SQL Database / SQL Server**. The step asks for the type, host, port (empty means 5432 or 1433), database, user, password and, optionally, the schema to model (empty means `public` or `dbo`).

Use a dedicated read-only login. Cosmos Semantic only runs read-only queries, but the login is what actually limits what it can read. The wizard asks for a password of at least 12 characters (the Marketplace rule for password boxes); if the login you would use has a shorter one, that is one more reason to create a dedicated login.

The database must accept connections from the Container App. It has no virtual network in this slice, so it connects over the public internet from the environment's outbound IP addresses (`az containerapp show -n <app> -g <managed-rg> --query properties.outboundIpAddresses`): add a firewall rule for them, or, on Azure, allow access from Azure services. Private endpoints are not supported yet.

**Your own database requires Microsoft Entra ID sign-in.** The app's ingress is public, so the instance never serves a customer database anonymously:

- the wizard does not let you finish "My database" until the issuer URL and the audience are filled in on the Identity step;
- `entrypoint.sh` refuses to start with a customer database unless `COSMOS_OIDC_ISSUER` and `COSMOS_OIDC_AUDIENCE` are both set (development API keys are not enough), and never passes `--allow-anonymous` in that case;
- ARM has no clean way to fail a deployment on a combination of parameters, so a direct `az deployment group create` with `dataSourceMode=customer` and no OIDC succeeds, but its container stops at start-up with a message saying so.

Anonymous/test mode remains for the demo only.

**The connection is encrypted.** For PostgreSQL the URI carries `sslmode=require` (traffic is encrypted; the server certificate is not verified against a CA). For Azure SQL Database / SQL Server it carries `encryption=require`, which SQLAlchemy passes to `pymssql.connect` (pymssql 2.4 with FreeTDS 1.5 accepts `off`, `request` and `require`; FreeTDS does not verify the server certificate unless a CA file is configured). The deployment always uses these defaults. Outside Azure, `COSMOS_DATA_SOURCE_SSLMODE` (any libpq `sslmode`, such as `verify-full` with a CA available to libpq, or `disable`) and `COSMOS_DATA_SOURCE_ENCRYPTION` (`off`, `request`, `require`) change them explicitly; any other value stops the container.

### What is stored where

| Value | Where it goes |
| --- | --- |
| Password | A secret named `data-source-password` in the deployment's own Key Vault (`<namePrefix>kv<suffix>` in the managed resource group). The Container App reads it through a [Key Vault reference](https://learn.microsoft.com/azure/container-apps/manage-secrets#reference-secret-from-key-vault) with its user-assigned managed identity, which has only "Key Vault Secrets User" on that vault, and passes it to the container as `COSMOS_DATA_SOURCE_PASSWORD` (a `secretRef`). It is a `@secure()` parameter, so it is not kept in the deployment history; it is never a plain environment variable, an output or a log line. |
| Type, host, port, database, user, schema | Plain environment variables of the container: `COSMOS_DATA_SOURCE_TYPE`, `_HOST`, `_PORT`, `_DATABASE`, `_USER`, `_SCHEMA`. |
| `connections.yml` and the model | Written by `entrypoint.sh` at start-up to `/tmp/cosmos-semantic` (`COSMOS_RUNTIME_DIR`), never over the demo files in `/app`. The connection URI, built with every part URL-encoded, lives only in the process environment as `COSMOS_DATA_SOURCE_URI`; the file names it as `${COSMOS_DATA_SOURCE_URI}`, so the password is never written to disk. |

When `COSMOS_DATA_SOURCE_TYPE` is set, the container stops at start-up with a message naming the problem, instead of silently serving the demo, when:

- the host, database, user or password is missing, or the OIDC issuer or audience is;
- the host holds anything but letters, digits, dots and hyphens, the port is not a number of at most 5 digits, or the schema is not letters, digits, `_` and `$`, not starting with a digit (the wizard's own rules);
- the TLS setting is not one of the values above.

Neither the start-up messages nor the connector's errors show the password: a driver error that would contain one of the source's secrets is raised with the secret replaced by `***` and without the original exception chained (`redact_secrets` in `connectors.py`). The PostgreSQL (ADBC/libpq) and SQL Server (pymssql) drivers were checked not to put it in their errors in the first place.

To try the same thing locally, without Azure:

```bash
read -rs COSMOS_DATA_SOURCE_PASSWORD && export COSMOS_DATA_SOURCE_PASSWORD
docker run --rm -p 8080:8080 \
  -e COSMOS_DATA_SOURCE_TYPE=postgres -e COSMOS_DATA_SOURCE_HOST=host.docker.internal \
  -e COSMOS_DATA_SOURCE_DATABASE=sales -e COSMOS_DATA_SOURCE_USER=cosmos_reader \
  -e COSMOS_DATA_SOURCE_PASSWORD \
  -e COSMOS_OIDC_ISSUER=https://login.microsoftonline.com/<tenant-id>/v2.0 \
  -e COSMOS_OIDC_AUDIENCE=<application-client-id> \
  cosmos-semantic-demo:local
```

### Rotate the password

Change the password on the database, then store it as a new version of the same secret and restart the app so the container reads it again. The Key Vault reference names no version, so it always takes the latest one:

```bash
read -rs NEW_PASSWORD   # not on the command line, so not in your shell history
printf '%s' "$NEW_PASSWORD" > /dev/shm/pw && \
  az keyvault secret set --vault-name <vault> --name data-source-password --file /dev/shm/pw; \
  rm -f /dev/shm/pw; unset NEW_PASSWORD
az containerapp revision restart -n <app> -g <managed-rg> \
  --revision "$(az containerapp show -n <app> -g <managed-rg> --query properties.latestRevisionName -o tsv)"
```

Writing the secret needs a data-plane role on the vault, such as "Key Vault Secrets Officer", which the deployment does not grant to anyone. In a Managed Application, whether you can grant it yourself depends on the offer's lock level on the managed resource group.

### From connected to a first model

The bundled e-commerce model does not match your tables, so with **My database** the instance starts with an empty model (one file, `version: 1`). It serves, `/healthz` answers, and the console's overview says that there is no model yet. The next step is to draft one with `cosmos bootstrap` (keys, joins, dimensions and measures from the catalog, without AI), from a machine that reaches the database:

```bash
pip install "cosmos-semantic[postgres]"        # or [sqlserver]
cat > connections.yml <<'EOF'
default: database
data_sources:
  database:
    type: postgres                             # or sqlserver
    uri: ${COSMOS_DATA_SOURCE_URI}
EOF
export COSMOS_DATA_SOURCE_URI='postgresql://cosmos_reader:<url-encoded password>@<host>:5432/<database>?sslmode=require'
cosmos bootstrap --connections connections.yml --schema public --output semantic/model.yml
cosmos validate semantic
cosmos serve --model semantic --connections connections.yml --allow-anonymous   # review it locally
```

For SQL Server the URI is `mssql+pymssql://<user>:<url-encoded password>@<host>:1433/<database>?encryption=require` and the schema is usually `dbo`. The container prints the same `cosmos bootstrap` command, with your schema, in its log at start-up.

Review every inference in the draft before trusting its numbers. Serving the reviewed model from the deployed instance is the next slice: the container image is fixed by the publisher and its file system does not persist, so the model will need a home outside the image (such as a storage share or a Git repository the app reads at start-up).

## Console sign-in with Microsoft Entra ID

The console can sign people in with their Entra ID account (DEC-99): the authorization code flow with PKCE, from the browser, as a public client. See [docs/console.md](../../docs/console.md#sign-in-with-your-organization) for how it works. To turn it on for a deployment that already sets `oidcIssuer` and `oidcAudience`:

1. In Entra ID, **App registrations → New registration** (or reuse the API's registration). Under **Authentication → Add a platform**, choose **Single-page application** and add the redirect URI: the deployment's `consoleUrl` output with the trailing slash, `https://<app>.<region>.azurecontainerapps.io/console/`. Use the SPA platform, not Web: Entra ID then accepts the PKCE token request from the browser (CORS) without a client secret, and issues refresh tokens to it. Leave "Allow public client flows" off; it is for device code and similar flows, not this one.
2. Under **API permissions**, add the API's delegated scope (from **Expose an API** on the API's registration, e.g. `api://cosmos-semantic/Console.Read`) and grant consent, so the access token is issued for `COSMOS_OIDC_AUDIENCE`. Without it, Entra ID issues a token for Microsoft Graph, which the server refuses. Check the token version too: with `accessTokenAcceptedVersion: 2` in the API registration's manifest, Entra ID issues v2 tokens, whose `iss` is `https://login.microsoftonline.com/<tenant>/v2.0` and whose `aud` may be the API's client ID rather than its `api://` URI. The token's `iss` and `aud` must equal `COSMOS_OIDC_ISSUER` and `COSMOS_OIDC_AUDIENCE`, or the server refuses it.
3. Set the two settings on the Container App (they are public values, not secrets: no Key Vault reference is needed):

```bash
az containerapp update --name <app> --resource-group <rg> --set-env-vars \
  COSMOS_OIDC_CONSOLE_CLIENT_ID=<application (client) ID from step 1> \
  "COSMOS_OIDC_CONSOLE_SCOPES=openid profile offline_access api://cosmos-semantic/Console.Read"
```

`main.bicep` and the Marketplace wizard do not ask for these yet. The deployment must set `oidcAudience` (`COSMOS_OIDC_AUDIENCE`): with `COSMOS_OIDC_CONSOLE_CLIENT_ID` and no audience, `cosmos serve` refuses to start and the container stops with a message saying so (DEC-112), because the server would otherwise accept a token the tenant issued for any other application. A demo deployment with `oidcIssuer` but no `oidcAudience` still starts, with a warning in its log. A refresh token issued to a SPA lasts 24 hours in Entra ID; after that the console asks to sign in again.

## Offline checks of the package

`tests/test_azure_package.py` checks the rules Partner Center certification enforced on this package, on every CI build, with no Azure account (DEC-70). Run it alone with:

```bash
uv run pytest tests/test_azure_package.py -q
```

It reads `createUiDefinition.json` as JSON and `main.bicep` as text, and fails when:

- a `Microsoft.Common.TextBox` has no `constraints.validations` entry with a `regex`, even when the box is optional (the failure fixed in #138);
- a TextBox puts `regex` or `validationMessage` directly under `constraints` instead of in `constraints.validations` entries with `regex` and `message` (fixed in #137);
- a validation `message` is missing or empty, or a `regex` is empty, does not compile, uses syntax only Python understands (`(?P<...>)`, `\A`, `\Z`, inline flags), or has a top-level alternative not anchored with `^` and `$`;
- an optional TextBox's `defaultValue` does not match its own regex;
- two elements of the same step share a name;
- a `Microsoft.Common.PasswordBox` has no anchored `constraints.regex` requiring at least 12 characters, or no `validationMessage`;
- a PasswordBox feeds a parameter that is not `@secure()`, or a `@secure()` parameter is fed by anything but a PasswordBox;
- "My database" can be completed without the Identity step's issuer and audience;
- the data source password is used in `main.bicep` anywhere but the Key Vault secret, reaches the container other than as a Key Vault reference and a `secretRef`, or appears in an output; or the demo choice would add a secret or a data source variable;
- a wizard output is not a `param` of `main.bicep`, or refers to a step or element that does not exist;
- a `main.bicep` parameter without a default value is not supplied by a wizard output. Parameters with a default (`containerImage`, `registryServer`, ...) may be left out of the wizard on purpose: the publisher fixes them.

`tests/test_azure_entrypoint.py` runs `entrypoint.sh` with a fake `cosmos` on `PATH` and checks that the demo arguments are unchanged, that with the `COSMOS_DATA_SOURCE_*` variables the generated `connections.yml` and starter model are in `COSMOS_RUNTIME_DIR` with no password in them, that the URI carries `sslmode=require` or `encryption=require`, that a customer database without both OIDC settings stops the container and with them never gets `--allow-anonymous`, and that incomplete or malformed settings stop the container. `tests/test_connector_secrets.py` checks that connection and query errors never show the password, with a fake driver and with the real PostgreSQL and SQL Server drivers against a closed port.

These are offline approximations of the arm-ttk tests, not a replacement for them: a change to the wizard still needs the private Service Catalog test in step 4 before a Partner Center submission.

## 5. Package for Partner Center

A Managed Application package is a `.zip` of exactly these two files at its root:

```bash
cd deploy/azure
zip cosmos-semantic-managed-app.zip mainTemplate.json createUiDefinition.json
```

Uploading that zip to a Partner Center offer, choosing pricing, and submitting for certification are separate, explicit steps for you to take; nothing here does that automatically.
