// Resources deployed into the managed resource group of an Azure Marketplace
// Managed Application offer for Cosmos Semantic (ADR 0010). These resources
// live in the *customer's* subscription and are billed to them; the publisher
// (Wiliam Rosa) never runs or pays for this infrastructure.
//
// Compiles to mainTemplate.json with: az bicep build --file main.bicep
//
// A single Container App running the image built from deploy/azure/Dockerfile,
// with Key Vault and a user-assigned managed identity. By default it serves the
// bundled e-commerce demo. With dataSourceMode 'customer' it connects to the
// customer's own database instead: the password is stored as a Key Vault secret
// and reaches the container as a Container Apps Key Vault reference, never as a
// plain environment variable or an output.

@description('Location for all resources. Defaults to the resource group location.')
param location string = resourceGroup().location

@description('Short name used as a prefix for every resource name.')
@minLength(3)
@maxLength(20)
param namePrefix string = 'cosmossem'

@description('Container image reference. Fixed by the publisher; not exposed in the deployment wizard.')
param containerImage string = 'ghcr.io/wiliamrosa/cosmos-semantic-demo:0.8.0'

@description('Private registry login server (e.g. myregistry.azurecr.io), if containerImage is not publicly pullable. Empty by default: a published offer should reference a public image, so no registry credentials are needed in the customer subscription.')
param registryServer string = ''

@description('Full ARM resource ID of the private registry (e.g. an Azure Container Registry), used only to grant AcrPull at its actual scope. Required whenever registryServer is set and the registry is an ACR in this same subscription; leave both empty for a public image.')
param registryResourceId string = ''

@description('Microsoft Entra ID issuer URL for COSMOS_OIDC_ISSUER (e.g. https://login.microsoftonline.com/<tenant-id>/v2.0). Leave empty to deploy the demo in anonymous/test mode; required when dataSourceMode is customer.')
param oidcIssuer string = ''

@description('Microsoft Entra ID application (client) ID or API audience for COSMOS_OIDC_AUDIENCE. Leave empty to deploy the demo in anonymous/test mode; required when dataSourceMode is customer.')
param oidcAudience string = ''

@description('Data the app answers from: demo (the bundled e-commerce sample on DuckDB), databases (several of your own databases, in dataSources; the wizard of package 1.2.0 and later) or customer (a single database in the dataSource* parameters below, as package 1.1.0 deployed it). databases and customer require oidcIssuer and oidcAudience: ARM has no clean way to fail on that here, so the wizard requires them and the container refuses to start without them, never serving a customer database anonymously.')
@allowed([
  'demo'
  'customer'
  'databases'
])
param dataSourceMode string = 'demo'

@description('How many of the dataSources items to use, when dataSourceMode is databases: 1 to 5, as text, as the deployment wizard sends it.')
@allowed([
  '1'
  '2'
  '3'
  '4'
  '5'
])
param dataSourceCount string = '1'

@description('Type of your own database, when dataSourceMode is customer: postgres (PostgreSQL, Azure Database for PostgreSQL) or sqlserver (Azure SQL Database, SQL Server).')
@allowed([
  'postgres'
  'sqlserver'
])
param dataSourceType string = 'postgres'

@description('Host name or IP address of your own database, when dataSourceMode is customer.')
param dataSourceHost string = ''

@description('Port of your own database. Empty means the default of the type: 5432 for postgres, 1433 for sqlserver.')
param dataSourcePort string = ''

@description('Name of the database to read, when dataSourceMode is customer.')
param dataSourceDatabase string = ''

@description('Login used to read your own database, when dataSourceMode is customer. A read-only login is recommended.')
param dataSourceUser string = ''

@description('Password of that login. Stored only as a Key Vault secret; never an environment variable or an output.')
@secure()
param dataSourcePassword string = ''

@description('Schema whose tables to model, for the suggested cosmos bootstrap command. Empty means public for postgres, dbo for sqlserver.')
param dataSourceSchema string = ''

@description('Your own databases, when dataSourceMode is databases: {items}, as the deployment wizard builds it. Each item has name, type (postgres, sqlserver, mysql, oracle, snowflake, databricks or trino), mode (fields or connectionString), host, port, database, user, password and schema for fields, or connectionString (a JDBC URL, an ADO.NET string or the native URI) with the optional csUser and csPassword. The first item is the default source. Every password and connection string is stored only as a Key Vault secret.')
@secure()
param dataSources object = {}

var uniqueSuffix = uniqueString(resourceGroup().id)
var logAnalyticsName = '${namePrefix}-logs-${uniqueSuffix}'
var envName = '${namePrefix}-env-${uniqueSuffix}'
var appName = '${namePrefix}-app-${uniqueSuffix}'
var keyVaultName = take('${namePrefix}kv${uniqueSuffix}', 24)
var identityName = '${namePrefix}-identity-${uniqueSuffix}'
var customerDatabase = dataSourceMode == 'customer'
var multiDatabase = dataSourceMode == 'databases'
// The wizard leaves out hidden fields and sends the count as text, hence .? and int().
var dsItems = multiDatabase ? take(dataSources.?items ?? [], int(dataSourceCount)) : []
var dsFieldTypes = [
  'postgres'
  'sqlserver'
  'mysql'
  'oracle'
]
// Snowflake, Databricks and Trino always connect with a connection string.
var dsByString = [for item in dsItems: !contains(dsFieldTypes, item.?type ?? '') || (item.?mode ?? 'fields') == 'connectionString']
var dsHasPassword = [for (item, i) in dsItems: dsByString[i] && !empty(item.?csPassword ?? '')]
var keyVaultUri = 'https://${keyVaultName}${environment().suffixes.keyvaultDns}'
// Key Vault secret and Container Apps secret names: lowercase letters, digits and hyphens.
var dataSourcePasswordSecretName = 'data-source-password'

resource identity 'Microsoft.ManagedIdentity/userAssignedIdentities@2024-11-30' = {
  name: identityName
  location: location
}

// Customer usage attribution (Partner Center "PID tracking"): a no-op nested
// deployment Microsoft uses to count deployments of this specific Marketplace
// offer. Partner Center normally injects this automatically, but can't when
// the template already has its own Microsoft.Resources/deployments resources
// (the acr-pull-role module below), so it has to be declared explicitly here
// with the exact ID Partner Center assigned to this offer's "Free" plan.
resource customerUsageAttribution 'Microsoft.Resources/deployments@2021-04-01' = {
  name: 'pid-dc977a1e-3a10-4764-a48d-aac14416cd0d-partnercenter'
  properties: {
    mode: 'Incremental'
    template: {
      '$schema': 'https://schema.management.azure.com/schemas/2019-04-01/deploymentTemplate.json#'
      contentVersion: '1.0.0.0'
      resources: []
    }
  }
}

resource logAnalytics 'Microsoft.OperationalInsights/workspaces@2025-02-01' = {
  name: logAnalyticsName
  location: location
  properties: {
    sku: {
      name: 'PerGB2018'
    }
    retentionInDays: 30
  }
}

resource keyVault 'Microsoft.KeyVault/vaults@2025-05-01' = {
  name: keyVaultName
  location: location
  properties: {
    sku: {
      family: 'A'
      name: 'standard'
    }
    tenantId: subscription().tenantId
    enableRbacAuthorization: true
  }
}

// "Key Vault Secrets User" built-in role, scoped to this vault, granted to the
// Container App's identity so it can read the data source password (a Key
// Vault reference below) without ever holding vault-wide access.
resource keyVaultSecretsUserRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(keyVault.id, identity.id, 'Key Vault Secrets User')
  scope: keyVault
  properties: {
    roleDefinitionId: subscriptionResourceId(
      'Microsoft.Authorization/roleDefinitions',
      '4633458b-17de-408a-b874-0445c86b69e6'
    )
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

// The password of the customer's own database, only when dataSourceMode is
// customer. Rotating it is a new version of this secret; see README.md.
resource dataSourcePasswordSecret 'Microsoft.KeyVault/vaults/secrets@2025-05-01' = if (customerDatabase) {
  parent: keyVault
  name: dataSourcePasswordSecretName
  properties: {
    value: dataSourcePassword
    contentType: 'Password of the Cosmos Semantic data source login'
  }
}

// The password or connection string of each of your own databases, when dataSourceMode is
// databases; and the password given next to a connection string that has none.
resource dsSecrets 'Microsoft.KeyVault/vaults/secrets@2025-05-01' = [for (item, i) in dsItems: {
  parent: keyVault
  name: 'ds-${i}-secret'
  properties: {
    value: dsByString[i] ? (item.?connectionString ?? '') : (item.?password ?? '')
    contentType: dsByString[i] ? 'Connection string of a Cosmos Semantic data source' : 'Password of a Cosmos Semantic data source login'
  }
}]

resource dsPasswords 'Microsoft.KeyVault/vaults/secrets@2025-05-01' = [for (item, i) in dsItems: if (dsHasPassword[i]) {
  parent: keyVault
  name: 'ds-${i}-password'
  properties: {
    value: item.?csPassword ?? ''
    contentType: 'Password of a Cosmos Semantic data source login'
  }
}]

// AcrPull, granted to the Container App's identity only when registryResourceId
// is set, so a private registry (e.g. an ACR used while testing) can be
// pulled from without storing a registry password anywhere. A module because
// the registry usually lives in a different resource group than this
// deployment; a role assignment declared inline with no explicit `scope`
// defaults to the resource group being deployed into, which would grant
// AcrPull somewhere useless.
module acrPullRole 'acr-pull-role.bicep' = if (!empty(registryResourceId)) {
  name: 'acr-pull-role'
  // ARM evaluates `scope` even when the module's `if` condition is false, so
  // this falls back to the current resource group (harmless; the module
  // itself still never deploys) instead of indexing into split('', '/'),
  // which is only 1 element long and would throw "index out of bounds".
  scope: resourceGroup(empty(registryResourceId) ? resourceGroup().name : split(registryResourceId, '/')[4])
  params: {
    registryName: last(split(registryResourceId, '/'))
    principalId: identity.properties.principalId
  }
}

resource containerAppEnv 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: envName
  location: location
  properties: {
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: logAnalytics.properties.customerId
        sharedKey: logAnalytics.listKeys().primarySharedKey
      }
    }
  }
}

var appConfiguration = {
  ingress: {
    external: true
    targetPort: 8080
    transport: 'http'
  }
  registries: empty(registryServer) ? [] : [
    {
      server: registryServer
      identity: identity.id
    }
  ]
}

// Only for the customer's database, so the demo deployment stays exactly what
// it was. A Key Vault reference without a version: Container Apps reads the
// latest version of the secret with the user-assigned identity.
// Key Vault references for each of your own databases (dataSourceMode databases).
var dsSecretRefs = [for (item, i) in dsItems: {
  name: 'ds-${i}-secret'
  keyVaultUrl: '${keyVaultUri}/secrets/ds-${i}-secret'
  identity: identity.id
}]
var dsPasswordRefs = [for (item, i) in dsItems: dsHasPassword[i] ? [
  {
    name: 'ds-${i}-password'
    keyVaultUrl: '${keyVaultUri}/secrets/ds-${i}-password'
    identity: identity.id
  }
] : []]

var dataSourceConfiguration = customerDatabase ? {
  secrets: [
    {
      name: dataSourcePasswordSecretName
      keyVaultUrl: 'https://${keyVaultName}${environment().suffixes.keyvaultDns}/secrets/${dataSourcePasswordSecretName}'
      identity: identity.id
    }
  ]
} : multiDatabase ? {
  secrets: concat(dsSecretRefs, flatten(dsPasswordRefs))
} : {}

var identityEnv = [
  {
    name: 'COSMOS_OIDC_ISSUER'
    value: oidcIssuer
  }
  {
    name: 'COSMOS_OIDC_AUDIENCE'
    value: oidcAudience
  }
]

// entrypoint.sh builds connections.yml from these. The password comes only
// through secretRef (the Key Vault reference above), never as a plain value.
var dataSourceEnv = customerDatabase ? [
  {
    name: 'COSMOS_DATA_SOURCE_TYPE'
    value: dataSourceType
  }
  {
    name: 'COSMOS_DATA_SOURCE_HOST'
    value: dataSourceHost
  }
  {
    name: 'COSMOS_DATA_SOURCE_PORT'
    value: dataSourcePort
  }
  {
    name: 'COSMOS_DATA_SOURCE_DATABASE'
    value: dataSourceDatabase
  }
  {
    name: 'COSMOS_DATA_SOURCE_USER'
    value: dataSourceUser
  }
  {
    name: 'COSMOS_DATA_SOURCE_SCHEMA'
    value: dataSourceSchema
  }
  {
    name: 'COSMOS_DATA_SOURCE_PASSWORD'
    secretRef: dataSourcePasswordSecretName
  }
] : []

// cosmos_semantic.azure_runtime builds connections.yml from these: COSMOS_DATA_SOURCES holds only
// the non-secret settings; each password or connection string comes through secretRef.
var dsPublic = [for (item, i) in dsItems: {
  name: item.?name ?? ''
  type: item.?type ?? ''
  mode: dsByString[i] ? 'connectionString' : 'fields'
  host: dsByString[i] ? '' : (item.?host ?? '')
  port: dsByString[i] ? '' : (item.?port ?? '')
  database: dsByString[i] ? '' : (item.?database ?? '')
  user: dsByString[i] ? (item.?csUser ?? '') : (item.?user ?? '')
  schema: dsByString[i] ? '' : (item.?schema ?? '')
}]

var dsSecretEnv = [for (item, i) in dsItems: {
  name: 'COSMOS_DS_SECRET_${i}'
  secretRef: 'ds-${i}-secret'
}]
var dsPasswordEnv = [for (item, i) in dsItems: dsHasPassword[i] ? [
  {
    name: 'COSMOS_DS_PASSWORD_${i}'
    secretRef: 'ds-${i}-password'
  }
] : []]

var dsEnv = multiDatabase ? concat(
  [
    {
      name: 'COSMOS_DATA_SOURCES'
      value: string(dsPublic)
    }
  ],
  dsSecretEnv,
  flatten(dsPasswordEnv)
) : []

resource containerApp 'Microsoft.App/containerApps@2024-03-01' = {
  name: appName
  location: location
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${identity.id}': {}
    }
  }
  properties: {
    managedEnvironmentId: containerAppEnv.id
    configuration: union(appConfiguration, dataSourceConfiguration)
    template: {
      containers: [
        {
          name: 'cosmos-semantic'
          image: containerImage
          resources: {
            cpu: json('0.5')
            memory: '1Gi'
          }
          env: concat(identityEnv, dataSourceEnv, dsEnv)
          probes: [
            {
              type: 'Liveness'
              httpGet: {
                path: '/healthz'
                port: 8080
              }
              initialDelaySeconds: 10
              periodSeconds: 30
            }
          ]
        }
      ]
      scale: {
        minReplicas: 0
        maxReplicas: 1
      }
    }
  }
  // The Key Vault reference is resolved when the revision starts, so the
  // secret and the identity's role on the vault must exist first. acrPullRole
  // is a module reference; Bicep allows depending on a conditional module the
  // same way it allows depending on a conditional resource.
  dependsOn: empty(registryResourceId) ? [keyVaultSecretsUserRole, dataSourcePasswordSecret, dsSecrets, dsPasswords] : [keyVaultSecretsUserRole, dataSourcePasswordSecret, dsSecrets, dsPasswords, acrPullRole]
}

@description('The public URL of the deployed Cosmos Semantic instance (REST API, MCP server and read-only console).')
output appUrl string = 'https://${containerApp.properties.configuration.ingress.fqdn}'

@description('The console URL, for people who decide rather than build.')
output consoleUrl string = 'https://${containerApp.properties.configuration.ingress.fqdn}/console'
