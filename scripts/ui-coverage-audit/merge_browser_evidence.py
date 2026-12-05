"""Cross-reference trusted UI events and request shapes from passing browser smoke tests."""

from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import Path


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_csv(path: Path, fields: list[str], rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def route_pattern(template: str) -> re.Pattern:
    parts = re.split(r"({[^{}]+})", template)
    return re.compile("".join("[^/]+" if part.startswith("{") else re.escape(part) for part in parts))


def field_pattern(field_name: str) -> re.Pattern:
    return re.compile(re.escape(field_name).replace(r"\{key\}", r"\.[^.\[\]]+"))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument("--observations", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    traces = [load_json(path) for path in sorted(args.observations.glob("*_smoke.json"))]
    if not traces or any(trace["exitCode"] != 0 or not trace["records"] for trace in traces):
        parser.error("Provide observations from browser tests that all passed and produced records.")

    contracts = load_json(args.inventory / "api_fields.json")
    controls = load_json(args.inventory / "controls.json")
    templates = sorted({row["endpoint"] for row in contracts}, key=lambda route: (route.count("{"), route))
    patterns = [(template, route_pattern(template)) for template in templates]
    ui_events: Counter[tuple] = Counter()
    control_tests = defaultdict(set)
    request_fields = defaultdict(lambda: defaultdict(set))
    request_status = Counter()
    for trace in traces:
        group = trace["group"]
        for record in trace["records"]:
            if record["kind"] == "control":
                attrs = json.dumps(record["keys"], sort_keys=True, ensure_ascii=False)
                key = (record["id"], record["ancestor"], record["tag"], attrs, record["event"], group)
                ui_events[key] += record["count"]
                if record["id"]:
                    control_tests[record["id"]].add(group)
                continue
            template = next((name for name, pattern in patterns if pattern.fullmatch(record["pathname"])), None)
            if template is None:
                continue
            method = record["method"]
            status = record["status"]
            request_status[(group, method, template, status)] += record["count"]
            if 200 <= status < 300:
                for field in record["fields"]:
                    request_fields[(method, template)][field].add(group)

    args.output.mkdir(parents=True, exist_ok=True)
    columns = ["id", "ancestor_id", "tag", "identity_attributes", "event", "test", "count"]
    write_csv(
        args.output / "observed-controls.csv",
        columns,
        [dict(zip(columns, (*key, count), strict=True)) for key, count in sorted(ui_events.items())],
    )
    columns = ["test", "method", "endpoint", "status", "count"]
    write_csv(
        args.output / "observed-request-status.csv",
        columns,
        [dict(zip(columns, (*key, count), strict=True)) for key, count in sorted(request_status.items())],
    )
    control_rows = [
        {
            "location": row["location"],
            "tag": row["kind"],
            "id": row["id"],
            "tests_with_trusted_events": " ".join(sorted(control_tests.get(row["id"], ()))),
        }
        for row in controls
    ]
    write_csv(args.output / "control-crosswalk.csv", list(control_rows[0]), control_rows)

    field_rows = []
    for row in contracts:
        supplied = request_fields[(row["method"], row["endpoint"])]
        field = row["field"]
        matches = supplied.keys() & {field}
        if "{key}" in field:
            pattern = field_pattern(field)
            matches = {seen for seen in supplied if pattern.fullmatch(seen)}
        groups = {name for matched in matches for name in supplied[matched]}
        field_rows.append(
            {
                "method": row["method"],
                "endpoint": row["endpoint"],
                "field": field,
                "token_match": bool(row["ui_hits"]),
                "observed_in_2xx_test_requests": bool(groups),
                "tests_with_observed_requests": " ".join(sorted(groups)),
            }
        )
    write_csv(args.output / "api-contract-crosswalk.csv", list(field_rows[0]), field_rows)

    summary = {
        "passing_browser_suites": [item["group"] for item in traces],
        "interaction_signatures": len({key[:-2] for key in ui_events}),
        "observed_distinct_ids": len(control_tests),
        "static_callsite_ids_observed": sum(bool(item["tests_with_trusted_events"]) for item in control_rows),
        "schema_paths_total": len(field_rows),
        "schema_paths_observed_in_2xx_test_requests": sum(item["observed_in_2xx_test_requests"] for item in field_rows),
        "limits": [
            "Events record interaction, not verification of correct results per control.",
            "Requests report observed shapes and status, including fixture responses where used by existing tests.",
            "Anonymous controls with the same signature may group multiple instances.",
            "Unobserved fields require source and use-case review; absence does not prove a dead control.",
        ],
    }
    (args.output / "browser-crosswalk-summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
