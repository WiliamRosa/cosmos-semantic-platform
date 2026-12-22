"""Offline checks of the Azure Marketplace package in ``deploy/azure/`` (DEC-70).

Partner Center certification runs the arm-ttk "CreateUIDefinition" tests on the
Managed Application package. Two submissions failed on rules these checks now
enforce on every CI build, with no Azure account and no extra dependency:

- #137: the ``oidcIssuer`` TextBox put ``regex`` and ``validationMessage``
  directly under ``constraints``; the schema wants them in a
  ``constraints.validations`` array, each entry with ``regex`` and ``message``.
- #138: the ``oidcAudience`` TextBox had no regex at all. Every TextBox needs a
  working regex, even when it is optional.

The module also checks that the wizard's outputs and the parameters of
``main.bicep`` agree: every output names a parameter, and every parameter
without a default value is supplied by an output. A PasswordBox feeds only an
``@secure()`` parameter and the other way round, and the data source password
reaches the container only as a Key Vault reference, never as a plain value.
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import pytest

AZURE = Path(__file__).resolve().parents[1] / "deploy" / "azure"
UI_DEFINITION = AZURE / "createUiDefinition.json"
MAIN_BICEP = AZURE / "main.bicep"

TEXTBOX = "Microsoft.Common.TextBox"
PASSWORDBOX = "Microsoft.Common.PasswordBox"

# arm-ttk "Password Boxes Must Have Min Length": a PasswordBox regex with a minimum length.
MIN_PASSWORD_LENGTH = 12

# Constructs Python's ``re`` accepts but a JavaScript RegExp (what the portal
# evaluates) does not, or reads differently. A pattern must stay in the subset
# both engines share.
PYTHON_ONLY = [
    (r"\(\?P[<=]", "Python named group (?P<...>); JavaScript uses (?<...>)"),
    (r"\\[AZ]", r"\A or \Z anchors exist only in Python; use ^ and $"),
    (r"\(\?[aiLmsux-]+[:)]", "inline flags such as (?i) are not JavaScript"),
    (r"\(\?#", "(?#...) comments are not JavaScript"),
]

_PARAM = re.compile(r"^[ \t]*param[ \t]+([A-Za-z_]\w*)[ \t]+([^\s=]+)[ \t]*(=)?", re.MULTILINE)
_STEP_REF = re.compile(r"steps\('([^']+)'\)\.([A-Za-z_]\w*)")
_STEP_PATH = re.compile(r"steps\('([^']+)'\)((?:\.[A-Za-z_]\w*)+)")
_BASICS_REF = re.compile(r"basics\('([A-Za-z_]\w*)'\)")
_SECURE_PARAM = re.compile(
    r"^[ \t]*@secure\(\)[ \t]*\n(?:[ \t]*@.*\n)*[ \t]*param[ \t]+([A-Za-z_]\w*)", re.MULTILINE
)
_LENGTH = re.compile(r"\{(\d+),(\d*)\}")


# --------------------------------------------------------------------------- helpers


def load_ui_definition(path: Path = UI_DEFINITION) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def bicep_parameters(text: str) -> dict[str, bool]:
    """Map each ``param`` declared in a Bicep file to whether it has a default."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    return {m.group(1): m.group(3) is not None for m in _PARAM.finditer(text)}


def bicep_secure_parameters(text: str) -> set[str]:
    """The parameters of a Bicep file marked ``@secure()``."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    return set(_SECURE_PARAM.findall(text))


def iter_elements(elements: list[dict]):
    """Yield every element, descending into sections and other nested elements."""
    for element in elements:
        yield element
        yield from iter_elements(element.get("elements", []))


def sibling_groups(ui: dict):
    """(location, elements) for every list of sibling elements: a step's, or a section's."""

    def walk(where: str, elements: list[dict]):
        yield where, elements
        for element in elements:
            if element.get("elements"):
                yield from walk(f"{where}.{element.get('name')}", element["elements"])

    params = ui["parameters"]
    yield from walk("basics", params.get("basics", []))
    for step in params.get("steps", []):
        yield from walk(step["name"], step.get("elements", []))


def resolve(ui: dict, step: str, path: str) -> dict | None:
    """The element ``steps('<step>').a.b`` names, descending into sections; None if missing."""
    steps = {s["name"]: s for s in ui["parameters"].get("steps", [])}
    if step not in steps:
        return None
    elements, element = steps[step].get("elements", []), None
    for name in path.strip(".").split("."):
        element = next((e for e in elements if e.get("name") == name), None)
        if element is None:
            return None
        elements = element.get("elements", [])
    return element


def all_elements(ui: dict) -> dict[str, list[dict]]:
    """Elements by location: ``basics`` and each step name."""
    params = ui["parameters"]
    found = {"basics": list(iter_elements(params.get("basics", [])))}
    for step in params.get("steps", []):
        found[step["name"]] = list(iter_elements(step.get("elements", [])))
    return found


def top_level_alternatives(pattern: str) -> list[str]:
    """Split a pattern on ``|`` outside groups, classes and escapes."""
    parts, depth, in_class, escaped, start = [], 0, False, False, 0
    for i, ch in enumerate(pattern):
        if escaped:
            escaped = False
        elif ch == "\\":
            escaped = True
        elif in_class:
            in_class = ch != "]"
        elif ch == "[":
            in_class = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "|" and depth == 0:
            parts.append(pattern[start:i])
            start = i + 1
    parts.append(pattern[start:])
    return parts


def regex_problems(pattern: object) -> list[str]:
    if not isinstance(pattern, str) or not pattern.strip():
        return ["regex is missing or empty"]
    problems = []
    try:
        re.compile(pattern)
    except re.error as exc:
        problems.append(f"regex does not compile: {exc}")
    for construct, why in PYTHON_ONLY:
        if re.search(construct, pattern):
            problems.append(f"regex is not portable: {why}")
    for alternative in top_level_alternatives(pattern):
        if not alternative.startswith("^") or not (
            alternative.endswith("$") and not alternative.endswith("\\$")
        ):
            problems.append(
                f"regex alternative {alternative!r} is not anchored with ^ and $, "
                "so it accepts any value that merely contains a match"
            )
    return problems


def textbox_problems(element: dict) -> list[str]:
    """What certification would reject in one TextBox, or nothing."""
    name = element.get("name", "<unnamed>")
    constraints = element.get("constraints")
    if not isinstance(constraints, dict):
        return [f"{name}: missing constraints"]
    problems = []
    for key in ("regex", "validationMessage"):
        if key in constraints:
            problems.append(
                f"{name}: constraints.{key} must move into constraints.validations "
                "(entries with 'regex' and 'message'), see #137"
            )
    validations = constraints.get("validations")
    if not isinstance(validations, list) or not validations:
        return [*problems, f"{name}: constraints.validations is missing or empty, see #138"]
    regexes = []
    for i, rule in enumerate(validations):
        where = f"{name}: constraints.validations[{i}]"
        if not isinstance(rule, dict):
            problems.append(f"{where} is not an object")
            continue
        message = rule.get("message")
        if not isinstance(message, str) or not message.strip():
            problems.append(f"{where}.message is missing or empty")
        if "validationMessage" in rule:
            problems.append(f"{where} uses 'validationMessage'; the key is 'message'")
        if "regex" in rule:
            regexes.append(rule["regex"])
            problems += [f"{where}: {p}" for p in regex_problems(rule["regex"])]
        elif "isValid" not in rule:
            problems.append(f"{where} has neither 'regex' nor 'isValid'")
    if not regexes:
        problems.append(f"{name}: no entry in constraints.validations has a regex, see #138")
    # An optional box must accept its own default, or the wizard blocks on it.
    default = element.get("defaultValue", "")
    if constraints.get("required") is not True and isinstance(default, str):
        for pattern in regexes:
            try:
                compiled = re.compile(pattern)
            except (re.error, TypeError):
                continue
            if not compiled.search(default):
                problems.append(f"{name}: defaultValue {default!r} does not match {pattern!r}")
    return problems


def passwordbox_problems(element: dict) -> list[str]:
    """A PasswordBox needs an anchored regex with a minimum length (arm-ttk)."""
    name = element.get("name", "<unnamed>")
    constraints = element.get("constraints")
    if not isinstance(constraints, dict) or not constraints.get("regex"):
        return [f"{name}: a PasswordBox needs constraints.regex with a minimum length"]
    problems = [f"{name}: {p}" for p in regex_problems(constraints["regex"])]
    # arm-ttk CreateUIDefinition_Credential Confirmation Should Not Be Hidden, enforced by
    # Marketplace certification (it failed package 1.2.0 on 2026-12-22).
    if (element.get("options") or {}).get("hideConfirmation"):
        problems.append(f"{name}: options.hideConfirmation must not be true")
    if not str(constraints.get("validationMessage", "")).strip():
        problems.append(f"{name}: constraints.validationMessage is missing or empty")
    length = _LENGTH.search(constraints["regex"])
    if not length or int(length.group(1)) < MIN_PASSWORD_LENGTH:
        problems.append(
            f"{name}: the regex must require at least {MIN_PASSWORD_LENGTH} characters, "
            "such as ^.{12,128}$"
        )
    return problems


def package_problems(ui: dict, bicep_text: str) -> list[str]:
    """Every rule of this module applied to one wizard and one template."""
    problems = []
    elements = all_elements(ui)
    # Names are unique among siblings; two sections may each hold a "name" field.
    for location, siblings in sibling_groups(ui):
        names = [e.get("name") for e in siblings]
        for dup in sorted({n for n in names if names.count(n) > 1}):
            problems.append(f"{location}: element name {dup!r} is used more than once")
    for items in elements.values():
        for element in items:
            if element.get("type") == TEXTBOX:
                problems += textbox_problems(element)
            elif element.get("type") == PASSWORDBOX:
                problems += passwordbox_problems(element)

    params = bicep_parameters(bicep_text)
    secure = bicep_secure_parameters(bicep_text)
    outputs = ui["parameters"].get("outputs", {})
    for key, value in outputs.items():
        if key not in params:
            problems.append(f"wizard output {key!r} is not a parameter of main.bicep")
        refs = _STEP_PATH.findall(json.dumps(value))
        for step, path in refs:
            if step not in elements or step == "basics":
                problems.append(f"output {key!r} refers to unknown step {step!r}")
            elif resolve(ui, step, path) is None:
                problems.append(f"output {key!r} refers to unknown element {step}{path}")
        for field in _BASICS_REF.findall(str(value)):
            if field not in {e.get("name") for e in elements["basics"]}:
                problems.append(f"output {key!r} refers to unknown basics element {field!r}")
        # A password typed in the wizard must land in a @secure() parameter, or the deployment
        # history shows it; and a @secure() parameter is typed in a PasswordBox.
        from_password = any(
            (resolve(ui, step, path) or {}).get("type") == PASSWORDBOX for step, path in refs
        )
        if from_password and key not in secure:
            problems.append(
                f"output {key!r} comes from a PasswordBox; its parameter needs @secure()"
            )
        if key in secure and not from_password:
            problems.append(f"@secure() parameter {key!r} is not typed in a PasswordBox")
    for name, has_default in params.items():
        if not has_default and name not in outputs:
            problems.append(f"main.bicep parameter {name!r} has no default and no wizard output")
    return problems


# --------------------------------------------------------------------------- the package


def test_package_files_exist():
    assert UI_DEFINITION.is_file()
    assert MAIN_BICEP.is_file()


def test_ui_definition_header():
    ui = load_ui_definition()
    assert ui["handler"] == "Microsoft.Azure.CreateUIDef"
    assert ui["version"] == "0.1.2-preview"
    assert ui["$schema"].endswith("CreateUIDefinition.MultiVm.json#")
    assert "outputs" in ui["parameters"]


def test_every_textbox_is_well_formed():
    ui = load_ui_definition()
    textboxes = [
        e for items in all_elements(ui).values() for e in items if e.get("type") == TEXTBOX
    ]
    assert textboxes, "the wizard is expected to have at least one TextBox"
    problems = [p for e in textboxes for p in textbox_problems(e)]
    assert problems == []


def test_bicep_parameters_are_found():
    params = bicep_parameters(MAIN_BICEP.read_text(encoding="utf-8"))
    # A sanity check on the text parser, so a silent miss cannot pass the checks below.
    assert {"location", "oidcIssuer", "oidcAudience", "containerImage"} <= set(params)


def test_outputs_and_bicep_parameters_agree():
    problems = package_problems(load_ui_definition(), MAIN_BICEP.read_text(encoding="utf-8"))
    assert problems == []


# --------------------------------------------------------------------------- the data source step


def _builder():
    """deploy/azure/build_ui_definition.py, which generates the Data source step."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "build_ui_definition", AZURE / "build_ui_definition.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _step(ui: dict, name: str) -> dict:
    return next(s for s in ui["parameters"]["steps"] if s["name"] == name)


def _code() -> str:
    return re.sub(r"//.*", "", MAIN_BICEP.read_text(encoding="utf-8"))


def test_data_source_step_is_generated():
    """createUiDefinition.json is what build_ui_definition.py writes: run it after editing it."""
    builder = _builder()
    ui = load_ui_definition()
    assert UI_DEFINITION.read_text(encoding="utf-8") == builder.render(
        builder.build(copy.deepcopy(ui))
    )


def test_data_source_defaults_to_the_demo():
    builder = _builder()
    ui = load_ui_definition()
    elements = {e["name"]: e for e in _step(ui, "dataSource")["elements"]}
    mode = elements["dataSourceMode"]
    values = {o["label"]: o["value"] for o in mode["constraints"]["allowedValues"]}
    assert values == {"Demo data (e-commerce sample)": "demo", "My databases": "databases"}
    assert values[mode["defaultValue"]] == "demo"
    assert re.search(
        r"param dataSourceMode string = 'demo'", MAIN_BICEP.read_text(encoding="utf-8")
    )
    count = elements["databaseCount"]
    assert [o["value"] for o in count["constraints"]["allowedValues"]] == [
        str(n) for n in range(1, builder.MAX_DATABASES + 1)
    ]
    assert count["visible"] == "[equals(steps('dataSource').dataSourceMode, 'databases')]"
    # Every database section is hidden, and so not validated, in demo mode.
    for i in range(1, builder.MAX_DATABASES + 1):
        section = elements[f"database{i}"]
        assert section["type"] == "Microsoft.Common.Section"
        assert section["visible"].startswith(
            "[and(equals(steps('dataSource').dataSourceMode, 'databases')"
        )
        assert f"databaseCount), {i})" in section["visible"]


def test_each_database_section_has_every_field():
    builder = _builder()
    ui = load_ui_definition()
    elements = {e["name"]: e for e in _step(ui, "dataSource")["elements"]}
    for i in range(1, builder.MAX_DATABASES + 1):
        fields = {e["name"]: e for e in elements[f"database{i}"]["elements"]}
        assert tuple(fields) == builder.ITEM_FIELDS
        types = {o["value"] for o in fields["type"]["constraints"]["allowedValues"]}
        assert types == {
            "postgres",
            "sqlserver",
            "mysql",
            "oracle",
            "snowflake",
            "databricks",
            "trino",
        }
        for secret in ("password", "connectionString", "csPassword"):
            assert fields[secret]["type"] == PASSWORDBOX
            assert passwordbox_problems(fields[secret]) == []
        # A later database cannot reuse an earlier name.
        rules = [
            r["isValid"] for r in fields["name"]["constraints"]["validations"] if "isValid" in r
        ]
        for j in range(1, i):
            assert (
                f"[not(equals(steps('dataSource').database{i}.name, steps('dataSource').database{j}.name))]"
                in rules
            )


def test_own_databases_require_entra_id_in_the_wizard():
    """The ingress is public, so "My databases" cannot go on without an issuer and audience."""
    ui = load_ui_definition()
    steps = [s["name"] for s in ui["parameters"]["steps"]]
    # A step can only refer to the steps before it.
    assert steps.index("identity") < steps.index("dataSource")
    section = next(e for e in _step(ui, "dataSource")["elements"] if e["name"] == "database1")
    name = next(e for e in section["elements"] if e["name"] == "name")
    rules = [r for r in name["constraints"]["validations"] if "isValid" in r]
    assert len(rules) == 1
    assert rules[0]["isValid"].replace(" ", "") == (
        "[and(not(empty(steps('identity').oidcIssuer)),not(empty(steps('identity').oidcAudience)))]"
    )
    assert "Microsoft Entra ID" in rules[0]["message"]


def test_outputs_carry_every_field_of_every_database():
    builder = _builder()
    outputs = load_ui_definition()["parameters"]["outputs"]
    assert outputs["dataSourceMode"] == "[steps('dataSource').dataSourceMode]"
    data = outputs["dataSources"]
    assert outputs["dataSourceCount"] == "[steps('dataSource').databaseCount]"
    assert list(data) == ["items"]
    assert len(data["items"]) == builder.MAX_DATABASES
    for i, item in enumerate(data["items"], start=1):
        assert item == {k: f"[steps('dataSource').database{i}.{k}]" for k in builder.ITEM_FIELDS}
    # The single-database parameters of package 1.1.0 are no longer typed in the wizard.
    assert not [
        k
        for k in outputs
        if k.startswith("dataSource")
        and k not in ("dataSourceMode", "dataSourceCount", "dataSources")
    ]


def test_data_sources_parameter_is_secure_and_optional():
    bicep = MAIN_BICEP.read_text(encoding="utf-8")
    assert "dataSources" in bicep_secure_parameters(bicep)
    # arm-ttk: a secure parameter has no default but an empty one. Not `object?`: a nullable
    # parameter makes Bicep emit languageVersion 2.0, which Partner Center refuses
    # ("Invalid type. Expected Array but got Object", 2026-12-22).
    assert "param dataSources object = {}" in bicep


def test_wizard_dropdowns_fit_the_parameters_they_feed():
    """arm-ttk "Allowed Values Should Actually Be Allowed", enforced by certification (it failed
    package 1.2.0 on 2026-12-22): a top-level control with allowed values feeds an output whose
    parameter's default is one of those values. An object output such as dataSources must not
    name such a control."""
    ui = load_ui_definition()
    params = bicep_parameters(MAIN_BICEP.read_text(encoding="utf-8"))
    bicep = MAIN_BICEP.read_text(encoding="utf-8")
    for step in ui["parameters"]["steps"]:
        for element in step.get("elements", []):
            allowed = (element.get("constraints") or {}).get("allowedValues")
            if not allowed:
                continue
            ref = f"steps('{step['name']}').{element['name']}"
            fed = [k for k, v in ui["parameters"]["outputs"].items() if ref in json.dumps(v)]
            assert len(fed) == 1 and isinstance(ui["parameters"]["outputs"][fed[0]], str), (
                f"{ref} must feed exactly one plain output, not {fed}"
            )
            values = [a["value"] for a in allowed]
            m = re.search(rf"^param {fed[0]} string = '([^']*)'", bicep, re.MULTILINE)
            assert params[fed[0]] and m and m.group(1) in values, (
                f"{fed[0]}: its default must be one of {values}"
            )


def test_template_stays_in_the_classic_language_version():
    """Partner Center refuses languageVersion 2.0 templates; nullable parameters cause it."""
    bicep = re.sub(r"//.*", "", MAIN_BICEP.read_text(encoding="utf-8"))
    assert not re.search(r"^\s*param\s+\w+\s+\w+\?", bicep, re.MULTILINE)


def test_database_secrets_reach_the_container_only_through_key_vault():
    code = _code()
    for resource in ("dsSecrets", "dsPasswords"):
        body = re.search(
            rf"resource {resource} 'Microsoft\.KeyVault/vaults/secrets@[\w-]+' = \[(.*?)\n\}}\]",
            code,
            re.S,
        )
        assert body and "parent: keyVault" in body.group(1)
    # Container Apps secrets are Key Vault references read with the user-assigned identity.
    for var in ("dsSecretRefs", "dsPasswordRefs"):
        body = re.search(rf"var {var} = \[(.*?)\n\]", code, re.S).group(1)
        assert "keyVaultUrl:" in body and "identity: identity.id" in body and "value:" not in body
    # The environment takes each secret by secretRef; the plain settings hold no secret field.
    for var in ("dsSecretEnv", "dsPasswordEnv"):
        body = re.search(rf"var {var} = \[(.*?)\n\]", code, re.S).group(1)
        assert "secretRef:" in body and "value:" not in body
    public = re.search(r"var dsPublic = \[(.*?)\n\}\]", code, re.S).group(1)
    for secret in ("password", "connectionString", "csPassword"):
        assert f"item.?{secret}" not in public
    for output in re.findall(r"^output .*$", code, re.MULTILINE):
        assert "dataSources" not in output and "ds" not in output.split()[1]


def test_single_database_of_package_1_1_0_still_deploys():
    """A managed app deployed by package 1.1.0 keeps its parameters when it is updated."""
    params = bicep_parameters(MAIN_BICEP.read_text(encoding="utf-8"))
    for name in (
        "dataSourceType",
        "dataSourceHost",
        "dataSourcePort",
        "dataSourceDatabase",
        "dataSourceUser",
        "dataSourcePassword",
        "dataSourceSchema",
    ):
        assert params[name] is True, f"{name} needs a default value"
    assert "dataSourcePassword" in bicep_secure_parameters(MAIN_BICEP.read_text(encoding="utf-8"))
    assert "'customer'" in _code().split("param dataSourceMode", 1)[0]


def test_data_source_password_reaches_the_container_only_through_key_vault():
    code = _code()
    # Used in exactly two places: its declaration and the Key Vault secret's value.
    uses = [
        line.strip() for line in code.splitlines() if re.search(r"\bdataSourcePassword\b", line)
    ]
    assert uses == ["param dataSourcePassword string = ''", "value: dataSourcePassword"]
    secret = re.search(
        r"resource dataSourcePasswordSecret 'Microsoft\.KeyVault/vaults/secrets@[\w-]+' = "
        r"if \(customerDatabase\) \{(.*?)\n\}",
        code,
        re.DOTALL,
    )
    assert secret and "parent: keyVault" in secret.group(1)
    assert "value: dataSourcePassword" in secret.group(1)
    reference = re.search(
        r"var dataSourceConfiguration = customerDatabase \? \{\s*secrets: \[\s*\{(.*?)\}",
        code,
        re.DOTALL,
    )
    assert reference
    assert "keyVaultUrl:" in reference.group(1)
    assert "identity: identity.id" in reference.group(1)
    assert "value:" not in reference.group(1)
    env = re.search(r"name: 'COSMOS_DATA_SOURCE_PASSWORD'\s*\n\s*(\w+):", code)
    assert env and env.group(1) == "secretRef"
    for output in re.findall(r"^output .*$", code, re.MULTILINE):
        assert "assword" not in output


def test_demo_mode_adds_nothing():
    """With the defaults, the Container App gets no secret and no data source variable."""
    code = _code()
    assert "var customerDatabase = dataSourceMode == 'customer'" in code
    assert "var multiDatabase = dataSourceMode == 'databases'" in code
    assert "var dsItems = multiDatabase ? take(" in code
    assert re.search(
        r"var dataSourceConfiguration = customerDatabase \? \{.*?\} : multiDatabase \? \{.*?\} : \{\}",
        code,
        re.S,
    )
    assert re.search(r"var dataSourceEnv = customerDatabase \? \[.*?\] : \[\]", code, re.S)
    assert re.search(r"var dsEnv = multiDatabase \? concat\(.*?\) : \[\]", code, re.S)
    assert "configuration: union(appConfiguration, dataSourceConfiguration)" in code
    assert "env: concat(identityEnv, dataSourceEnv, dsEnv)" in code
    assert "COSMOS_DATA_SOURCE_" not in code.split("var dataSourceEnv", 1)[0]


# --------------------------------------------------------------------------- the checks themselves


def _textbox(**constraints) -> dict:
    return {
        "name": "box",
        "type": TEXTBOX,
        "label": "Box",
        "defaultValue": "",
        "constraints": {"required": False, **constraints},
    }


_GOOD_RULE = {"regex": "^$|^https://login\\.microsoftonline\\.com/.+$", "message": "Must be a URL."}


@pytest.mark.parametrize(
    ("element", "expected"),
    [
        pytest.param(
            # The oidcIssuer TextBox before #137.
            _textbox(
                regex="^$|^https://login\\.microsoftonline\\.com/.+$",
                validationMessage="Must be empty, or a URL",
            ),
            "must move into constraints.validations",
            id="pre-137-flat-regex",
        ),
        pytest.param(_textbox(), "constraints.validations is missing", id="pre-138-no-regex"),
        pytest.param({"name": "box", "type": TEXTBOX}, "missing constraints", id="no-constraints"),
        pytest.param(_textbox(validations=[]), "is missing or empty", id="empty-validations"),
        pytest.param(
            _textbox(validations=[{"regex": "^a$"}]), ".message is missing", id="no-message"
        ),
        pytest.param(
            _textbox(validations=[{"regex": "^a$", "message": "  "}]),
            ".message is missing",
            id="blank-message",
        ),
        pytest.param(
            _textbox(validations=[{"regex": "^$", "validationMessage": "x"}]),
            "the key is 'message'",
            id="validationMessage-in-entry",
        ),
        pytest.param(
            _textbox(validations=[{"regex": "", "message": "x"}]),
            "regex is missing or empty",
            id="empty-regex",
        ),
        pytest.param(
            _textbox(validations=[{"regex": "^([a-z$", "message": "x"}]),
            "does not compile",
            id="bad-regex",
        ),
        pytest.param(
            _textbox(validations=[{"regex": "^$|https://.+$", "message": "x"}]),
            "not anchored",
            id="unanchored-alternative",
        ),
        pytest.param(
            _textbox(validations=[{"regex": "^.{0,10}", "message": "x"}]),
            "not anchored",
            id="no-end-anchor",
        ),
        pytest.param(
            _textbox(validations=[{"regex": "^(?P<a>x)?$", "message": "x"}]),
            "not portable",
            id="python-named-group",
        ),
        pytest.param(
            _textbox(validations=[{"regex": "^x\\Z", "message": "x"}]),
            "not portable",
            id="python-anchor",
        ),
        pytest.param(
            _textbox(validations=[{"isValid": "[true]", "message": "x"}]),
            "no entry in constraints.validations has a regex",
            id="isValid-only",
        ),
        pytest.param(
            _textbox(validations=[{"regex": "^[a-z]+$", "message": "x"}]),
            "does not match",
            id="optional-default-rejected",
        ),
    ],
)
def test_textbox_rule_catches(element, expected):
    problems = textbox_problems(element)
    assert any(expected in p for p in problems), problems


def test_textbox_rule_accepts_good_boxes():
    assert textbox_problems(_textbox(validations=[_GOOD_RULE])) == []
    assert textbox_problems(_textbox(validations=[{"regex": "^.{0,2048}$", "message": "x"}])) == []
    # A grouped alternation counts as one anchored alternative.
    assert textbox_problems(_textbox(validations=[{"regex": "^(a|b)?$", "message": "x"}])) == []
    # A required box may have a default its regex rejects; the user must type a value.
    required = _textbox(validations=[{"regex": "^[a-z]+$", "message": "x"}])
    required["constraints"]["required"] = True
    assert textbox_problems(required) == []


def _package() -> tuple[dict, str]:
    return load_ui_definition(), MAIN_BICEP.read_text(encoding="utf-8")


def test_package_check_finds_the_pre_137_wizard():
    ui, bicep = _package()
    ui = copy.deepcopy(ui)
    box = next(e for e in ui["parameters"]["steps"][0]["elements"] if e["name"] == "oidcIssuer")
    rule = box["constraints"].pop("validations")[0]
    box["constraints"]["regex"] = rule["regex"]
    box["constraints"]["validationMessage"] = rule["message"]
    assert any("oidcIssuer" in p and "#137" in p for p in package_problems(ui, bicep))


def test_package_check_finds_the_pre_138_wizard():
    ui, bicep = _package()
    ui = copy.deepcopy(ui)
    box = next(e for e in ui["parameters"]["steps"][0]["elements"] if e["name"] == "oidcAudience")
    box["constraints"] = {"required": False}
    assert any("oidcAudience" in p and "#138" in p for p in package_problems(ui, bicep))


def test_output_without_a_bicep_parameter_is_caught():
    ui, bicep = _package()
    ui = copy.deepcopy(ui)
    outputs = ui["parameters"]["outputs"]
    outputs["oidcIssuerUrl"] = outputs.pop("oidcIssuer")
    problems = package_problems(ui, bicep)
    assert "wizard output 'oidcIssuerUrl' is not a parameter of main.bicep" in problems


def test_output_referring_to_a_missing_element_is_caught():
    ui, bicep = _package()
    ui = copy.deepcopy(ui)
    ui["parameters"]["outputs"]["oidcAudience"] = "[steps('identity').audience]"
    assert "output 'oidcAudience' refers to unknown element identity.audience" in (
        package_problems(ui, bicep)
    )
    ui["parameters"]["outputs"]["oidcAudience"] = "[steps('auth').oidcAudience]"
    assert "output 'oidcAudience' refers to unknown step 'auth'" in package_problems(ui, bicep)


def test_required_bicep_parameter_without_output_is_caught():
    ui, bicep = _package()
    bicep += "\n@description('A new required value.')\nparam tenantName string\n"
    problems = package_problems(ui, bicep)
    assert "main.bicep parameter 'tenantName' has no default and no wizard output" in problems


def test_password_into_a_plain_parameter_is_caught():
    ui, bicep = _package()
    bicep = bicep.replace("@secure()\nparam dataSources", "param dataSources")
    problems = package_problems(ui, bicep)
    assert "output 'dataSources' comes from a PasswordBox; its parameter needs @secure()" in (
        problems
    )


def test_secure_parameter_from_a_textbox_is_caught():
    ui, bicep = _package()
    bicep = bicep.replace("param oidcAudience string", "@secure()\nparam oidcAudience string")
    assert "@secure() parameter 'oidcAudience' is not typed in a PasswordBox" in (
        package_problems(ui, bicep)
    )


@pytest.mark.parametrize(
    ("constraints", "expected"),
    [
        ({"required": True}, "needs constraints.regex"),
        ({"regex": "^.{8,128}$", "validationMessage": "x"}, "at least 12 characters"),
        ({"regex": "^.+$", "validationMessage": "x"}, "at least 12 characters"),
        ({"regex": ".{12,128}", "validationMessage": "x"}, "not anchored"),
        ({"regex": "^.{12,128}$"}, "validationMessage is missing"),
    ],
)
def test_passwordbox_rule_catches(constraints, expected):
    element = {"name": "pw", "type": PASSWORDBOX, "constraints": constraints}
    assert any(expected in p for p in passwordbox_problems(element))


def test_bicep_secure_parameter_parser():
    text = """
    @secure()
    param a string
    @description('x')
    @secure()
    param b string = ''
    param c string
    // @secure()
    param d string
    """
    assert bicep_secure_parameters(text) == {"a", "b"}


def test_bicep_parameter_parser():
    text = """
    // param commented string
    /* param blocked string */
    @minLength(3)
    param a string = 'x' // trailing
    param b int
    param c object = {
      k: 'v'
    }
    param d string='https://example.com//path'
    """
    assert bicep_parameters(text) == {"a": True, "b": False, "c": True, "d": True}
