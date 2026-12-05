"""Read-only inventory of UI controls, API contracts and source evidence.

This diagnostic is not shipped with HortiCalc. A textual hit is not proof of
binding, accessibility, correctness or test success. It never clicks controls
or sends requests to equipment.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import subprocess
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONTROL_TAGS = {"button", "input", "select", "textarea", "form", "summary"}
DYNAMIC = re.compile(r"""(?:\bcreateElement|\btextElement)\(\s*["'](button|input|select|textarea|form|summary)["']""")
IDENTIFIER = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")
EVENT = re.compile(r"""addEventListener\(\s*["']([^"']+)["']""")
METHODS = {"get", "post", "put", "patch", "delete"}


def location(path, line):
    return f"{path.relative_to(ROOT).as_posix()}:{line}"


class HtmlControls(HTMLParser):
    def __init__(self, path):
        super().__init__(convert_charrefs=True)
        self.path = path
        self.rows = []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag not in CONTROL_TAGS and values.get("role") not in {"button", "switch", "checkbox", "combobox", "tab"}:
            return
        self.rows.append(
            {
                "location": location(self.path, self.getpos()[0]),
                "kind": tag,
                "id": values.get("id", ""),
                "type": values.get("type", ""),
                "label": values.get("data-i18n") or values.get("aria-label") or "",
                "disabled_initial": "disabled" in values,
                "hidden_initial": "hidden" in values or "is-hidden" in (values.get("class") or "").split(),
                "origin": "static_html",
            }
        )


def source_index(files):
    tokens = {}
    content = {}
    for path in sorted(files):
        source = path.read_text(encoding="utf-8")
        content[path] = source
        for line_no, line in enumerate(source.splitlines(), 1):
            for token in set(IDENTIFIER.findall(line)):
                tokens.setdefault(token, set()).add(location(path, line_no))
    return tokens, content


def camel_case(name):
    parts = name.split("_")
    return parts[0] + "".join(part[:1].upper() + part[1:] for part in parts[1:])


def hits(index, name):
    return sorted(index.get(name, set()) | index.get(camel_case(name), set()))


def walk_schema(node, schema, prefix="", stack=()):
    if not isinstance(node, dict):
        return
    ref = node.get("$ref")
    if ref:
        if not ref.startswith("#/") or ref in stack:
            yield prefix or "$", "reference", ref
            return
        target = schema
        for token in ref[2:].split("/"):
            target = target[token.replace("~1", "/").replace("~0", "~")]
        yield from walk_schema(target, schema, prefix, (*stack, ref))
        return
    props = node.get("properties", {})
    for name, child in props.items():
        field = f"{prefix}.{name}" if prefix else name
        yield field, "required" if name in node.get("required", []) else "optional", ""
        yield from walk_schema(child, schema, field, stack)
    if "items" in node:
        yield from walk_schema(node["items"], schema, prefix + "[]", stack)
    if isinstance(node.get("additionalProperties"), dict):
        yield from walk_schema(node["additionalProperties"], schema, prefix + "{key}", stack)
    for variant in ("allOf", "anyOf", "oneOf"):
        for child in node.get(variant, []):
            yield from walk_schema(child, schema, prefix, stack)


def get_contract_rows(schema, ui_index, test_index):
    rows = []
    for path, operations in sorted(schema["paths"].items()):
        for method, operation in sorted(operations.items()):
            if method not in METHODS:
                continue
            request = operation.get("requestBody", {}).get("content", {}).get("application/json", {}).get("schema", {})
            fields = set(walk_schema(request, schema))
            for field, required, detail in sorted(fields):
                leaf = re.sub(r"\[\]|\{key\}", "", field.rsplit(".", 1)[-1])
                ui = hits(ui_index, leaf)
                tests = hits(test_index, leaf)
                rows.append(
                    {
                        "method": method.upper(),
                        "endpoint": path,
                        "field": field,
                        "schema_status": required,
                        "schema_detail": detail,
                        "ui_hits": ui,
                        "test_hits": tests,
                        "status": "source_candidate_review" if ui else "no_exact_token_review",
                    }
                )
    return rows


def inventory(root):
    ui_files = list((root / "frontend/app").rglob("*.js")) + list((root / "frontend/runtime").rglob("*.js"))
    tests = [p for p in (root / "tests").rglob("*") if p.suffix in {".py", ".js", ".mjs", ".cjs"}]
    tests += list((root / "scripts").glob("*.cjs"))
    ui_index, sources = source_index(ui_files)
    test_index, _ = source_index(tests)
    controls = []
    for path in sorted((root / "frontend").rglob("*.html")):
        if "references" in path.relative_to(root).parts:
            continue
        parser = HtmlControls(path)
        parser.feed(path.read_text(encoding="utf-8"))
        controls.extend(parser.rows)
    for path, source in sources.items():
        for match in DYNAMIC.finditer(source):
            controls.append(
                {
                    "location": location(path, source.count("\n", 0, match.start()) + 1),
                    "kind": match.group(1),
                    "id": "",
                    "origin": "dynamic_factory_callsite",
                }
            )
    id_counts = Counter(row["id"] for row in controls if row["id"])
    for row in controls:
        name = row["id"]
        row["ui_hits"] = hits(ui_index, name) if name else []
        row["test_hits"] = hits(test_index, name) if name else []
        row["status"] = (
            "duplicate_static_id_review"
            if name and id_counts[name] > 1
            else "no_exact_id_reference_review"
            if name and not row["ui_hits"]
            else "source_candidate_review"
            if name
            else "dynamic_or_anonymous_review"
        )
    events = [
        {"location": location(path, source.count("\n", 0, m.start()) + 1), "event": m.group(1)}
        for path, source in sources.items()
        for m in EVENT.finditer(source)
    ]
    return controls, ui_index, test_index, events


def write_csv(path, rows):
    fields = sorted({key for row in rows for key in row})
    with path.open("w", encoding="utf-8-sig", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {
                    key: json.dumps(value, ensure_ascii=False) if isinstance(value, list) else value
                    for key, value in row.items()
                }
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--archive-commit", help="Full baseline SHA read from the source ZIP metadata")
    args = parser.parse_args()
    if args.archive_commit and not re.fullmatch(r"[0-9a-f]{40}", args.archive_commit):
        parser.error("--archive-commit must be a full lowercase Git SHA")
    if args.archive_commit:
        commit = args.archive_commit
    else:
        try:
            commit = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True, stderr=subprocess.PIPE
            ).strip()
        except (FileNotFoundError, subprocess.CalledProcessError):
            parser.error("Git HEAD is unavailable. For an extracted ZIP, pass --archive-commit.")
    # Generate the contract from the running application's actual route
    # declarations; import does not run the application lifespan.
    from api.app import app

    schema = app.openapi()
    controls, ui, tests, events = inventory(ROOT)
    fields = get_contract_rows(schema, ui, tests)
    assert controls and fields and events, "empty inventory is not a valid audit"
    output = args.output
    output.mkdir(parents=True, exist_ok=True)
    metadata = {
        "commit": commit,
        "commit_kind": "archive_baseline" if args.archive_commit else "checkout_head",
        "control_callsites": len(controls),
        "static_controls": sum(row["origin"] == "static_html" for row in controls),
        "dynamic_callsites": sum(row["origin"] == "dynamic_factory_callsite" for row in controls),
        "api_request_field_paths": len(fields),
        "event_listener_callsites": len(events),
        "control_review_counts": dict(Counter(row["status"] for row in controls)),
        "field_review_counts": dict(Counter(row["status"] for row in fields)),
        "verified_functional_controls": 0,
        "limitations": [
            "Static evidence only; token matches are not verified binding or test coverage.",
            "Dynamic factories can render multiple controls; delegated and generated events require review.",
            "Read-only, internal, protocol and security fields may not need operator controls.",
            "Do not remove or add controls automatically from these results.",
            "Functional closure requires a real browser path, actual payload, persistence and regression evidence.",
        ],
    }
    for name, rows in (("controls", controls), ("api_fields", fields), ("events", events)):
        write_csv(output / f"{name}.csv", rows)
        (output / f"{name}.json").write_text(json.dumps(rows, indent=2, ensure_ascii=False), encoding="utf-8")
    (output / "summary.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    print("UI_AUDIT_COUNTS", json.dumps(metadata), flush=True)


if __name__ == "__main__":
    main()
