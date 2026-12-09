"""Generate JSON Schema files and the reference tables of CONTRACT.md from the models."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from fixture_mcp.contract import KIND_MEANING, TOOLS, ToolSpec
from fixture_mcp.contract import reference
from fixture_mcp.errors import ERROR_MEANING

BLOCK = re.compile(r"(<!-- BEGIN GENERATED: (\w+) -->\n)(.*?)(<!-- END GENERATED: \2 -->)", re.S)


def tool_document(spec: ToolSpec) -> dict[str, Any]:
    return {
        "tool": spec.name,
        "description": spec.description,
        "kind": spec.kind,
        "idempotent": spec.idempotent,
        "module": spec.module,
        "answered_by": "bridge" if spec.local else "board",
        "timeout": {
            "base_ms": spec.timeout_base_ms,
            "plus_param": spec.timeout_param,
            "factor": spec.timeout_factor,
            "text": spec.timeout_text(),
        },
        "profile_rule": spec.policy or None,
        "input": spec.input_schema(),
        "output": spec.output_schema(),
    }


def errors_document() -> dict[str, Any]:
    return {"errors": [{"code": str(code), "meaning": text} for code, text in ERROR_MEANING.items()]}


def _json(data: Any) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


# --- markdown tables ----------------------------------------------------------------


def _type_and_range(prop: dict[str, Any]) -> tuple[str, str]:
    if "anyOf" in prop:
        parts = [_type_and_range(p) for p in prop["anyOf"]]
        types = " or ".join(t for t, _ in parts)
        allowed = "; ".join(a for _, a in parts if a)
        return types, allowed
    if "$ref" in prop:
        return f"object ({prop['$ref'].rsplit('/', 1)[-1]})", ""
    kind = prop.get("type", "any")
    if "enum" in prop:
        return kind, ", ".join(json.dumps(v) for v in prop["enum"])
    if "const" in prop:
        return kind, json.dumps(prop["const"])
    if kind in ("integer", "number"):
        lo, hi = prop.get("minimum"), prop.get("maximum")
        if lo is not None or hi is not None:
            return kind, f"{'' if lo is None else lo}..{'' if hi is None else hi}"
        return kind, ""
    if kind == "string":
        lo, hi = prop.get("minLength"), prop.get("maxLength")
        return kind, f"{lo or 0}..{hi} chars" if hi else ""
    if kind == "array":
        item_type, item_range = _type_and_range(prop.get("items", {}))
        notes = []
        if item_range:
            notes.append(f"items: {item_range}")
        lo, hi = prop.get("minItems"), prop.get("maxItems")
        if lo is not None or hi is not None:
            notes.append(f"{lo or 0}..{hi if hi is not None else ''} items")
        if prop.get("uniqueItems"):
            notes.append("unique")
        return f"list of {item_type}", ", ".join(notes)
    return kind, ""


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _fields_table(schema: dict[str, Any], with_defaults: bool) -> list[str]:
    props: dict[str, Any] = schema.get("properties", {})
    if not props:
        return ["No fields."]
    required = set(schema.get("required", []))
    if with_defaults:
        lines = ["| Param | Type | Allowed | Default | Meaning |", "|---|---|---|---|---|"]
    else:
        lines = ["| Field | Type | Meaning |", "|---|---|---|"]
    for name, prop in props.items():
        kind, allowed = _type_and_range(prop)
        meaning = _cell(prop.get("description", ""))
        if with_defaults:
            default = "required" if name in required else json.dumps(prop.get("default"))
            lines.append(f"| `{name}` | {kind} | {_cell(allowed)} | {default} | {meaning} |")
        else:
            lines.append(f"| `{name}` | {kind} | {meaning} |")
    return lines


def tools_markdown() -> str:
    out: list[str] = [
        "| Tool | Kind | Timeout | Module |",
        "|---|---|---|---|",
        *[
            f"| [`{s.name}`](#{s.name}) | {s.kind} | {s.timeout_text()} | {s.module or 'core'} |"
            for s in TOOLS.values()
        ],
        "",
    ]
    for spec in TOOLS.values():
        facts = [
            f"kind: **{spec.kind}** ({KIND_MEANING[spec.kind]})",
            f"timeout: **{spec.timeout_text()}**",
            f"module: **{spec.module or 'core'}**",
            f"answered by: **{'bridge' if spec.local else 'board'}**",
        ]
        out += [f"### {spec.name}", "", spec.description, "", " · ".join(facts), ""]
        if spec.policy:
            out += [f"Profile rule: {spec.policy}", ""]
        out += ["Parameters:", "", *_fields_table(spec.input_schema(), with_defaults=True), ""]
        out += ["Result:", "", *_fields_table(spec.output_schema(), with_defaults=False), ""]
    return "\n".join(out)


def jobs_markdown() -> str:
    lines = ["| Kind | Job | Expected answer | Tolerance (float / double) |", "|---|---|---|---|"]
    for kind, text in reference.JOBS.items():
        tol = (
            f"{reference.TOLERANCE[(kind, 'float')]:g} / {reference.TOLERANCE[(kind, 'double')]:g} relative"
            if (kind, "float") in reference.TOLERANCE
            else "exact"
        )
        lines.append(f"| `{kind}` | {_cell(text)} | `{reference.expected(kind)}` | {tol} |")
    return "\n".join(lines)


def errors_markdown() -> str:
    lines = ["| Code | Meaning |", "|---|---|"]
    lines += [f"| `{code}` | {text} |" for code, text in ERROR_MEANING.items()]
    return "\n".join(lines)


GENERATORS = {"tools": tools_markdown, "jobs": jobs_markdown, "errors": errors_markdown}


def render_contract(text: str) -> str:
    def replace(match: re.Match[str]) -> str:
        name = match.group(2)
        if name not in GENERATORS:
            return match.group(0)
        return f"{match.group(1)}{GENERATORS[name]()}\n{match.group(4)}"

    return BLOCK.sub(replace, text)


# --- files ------------------------------------------------------------------------


def build_files(contract_dir: Path) -> dict[Path, str]:
    files = {contract_dir / "schemas" / f"{name}.json": _json(tool_document(spec)) for name, spec in TOOLS.items()}
    files[contract_dir / "schemas" / "errors.json"] = _json(errors_document())
    contract_md = contract_dir / "CONTRACT.md"
    files[contract_md] = render_contract(contract_md.read_text(encoding="utf-8"))
    return files


def export(contract_dir: str | Path) -> list[Path]:
    contract_dir = Path(contract_dir)
    changed = []
    for path, content in build_files(contract_dir).items():
        if not path.exists() or path.read_text(encoding="utf-8") != content:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
            changed.append(path)
    return changed


def check(contract_dir: str | Path) -> list[Path]:
    """Files that differ from what the models generate (empty list = contract is in sync)."""
    contract_dir = Path(contract_dir)
    expected = build_files(contract_dir)
    stale = [p for p, c in expected.items() if not p.exists() or p.read_text(encoding="utf-8") != c]
    known = set(expected)
    stale += [p for p in sorted((contract_dir / "schemas").glob("*.json")) if p not in known]
    return stale
