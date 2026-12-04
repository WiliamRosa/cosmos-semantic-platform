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
without a default value is supplied by an output.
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
_BASICS_REF = re.compile(r"basics\('([A-Za-z_]\w*)'\)")


# --------------------------------------------------------------------------- helpers


def load_ui_definition(path: Path = UI_DEFINITION) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def bicep_parameters(text: str) -> dict[str, bool]:
    """Map each ``param`` declared in a Bicep file to whether it has a default."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    return {m.group(1): m.group(3) is not None for m in _PARAM.finditer(text)}


def iter_elements(elements: list[dict]):
    """Yield every element, descending into sections and other nested elements."""
    for element in elements:
        yield element
        yield from iter_elements(element.get("elements", []))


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


def package_problems(ui: dict, bicep_text: str) -> list[str]:
    """Every rule of this module applied to one wizard and one template."""
    problems = []
    elements = all_elements(ui)
    for location, items in elements.items():
        names = [e.get("name") for e in items]
        for dup in sorted({n for n in names if names.count(n) > 1}):
            problems.append(f"{location}: element name {dup!r} is used more than once")
        for element in items:
            if element.get("type") == TEXTBOX:
                problems += textbox_problems(element)

    params = bicep_parameters(bicep_text)
    outputs = ui["parameters"].get("outputs", {})
    for key, value in outputs.items():
        if key not in params:
            problems.append(f"wizard output {key!r} is not a parameter of main.bicep")
        for step, field in _STEP_REF.findall(str(value)):
            if step not in elements or step == "basics":
                problems.append(f"output {key!r} refers to unknown step {step!r}")
            elif field not in {e.get("name") for e in elements[step]}:
                problems.append(f"output {key!r} refers to unknown element {step}.{field}")
        for field in _BASICS_REF.findall(str(value)):
            if field not in {e.get("name") for e in elements["basics"]}:
                problems.append(f"output {key!r} refers to unknown basics element {field!r}")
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
