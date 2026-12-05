import assert from "node:assert/strict";
import test from "node:test";

import { fertilizerDisplayName, fertilizerMatchesQuery, fertilizerSearchNames, syncSelectedOptionTitle } from "../../frontend/app/dom.js";
import { parseAssayInput } from "../../frontend/app/formatting.js";

test("selected option titles expose the complete active label", () => {
  const select = {
    value: "long-profile.yml",
    selectedOptions: [{ textContent: "  A deliberately long profile name  " }],
    title: "",
  };

  syncSelectedOptionTitle(select);

  assert.equal(select.title, "A deliberately long profile name");
});

test("empty profile selections do not expose a tooltip", () => {
  const select = {
    value: "",
    selectedOptions: [{ textContent: "Select profile" }],
    title: "stale title",
  };

  syncSelectedOptionTitle(select);

  assert.equal(select.title, "");
});


test("fertilizer search recognizes English and Persian family without changing the product name", () => {
  const material = { name: "KNO₃", material_family: { label: "Potassium nitrate", label_fa: "نیترات پتاسیم" } };
  assert.equal(fertilizerMatchesQuery(material, "نيترات پتاسيم"), true);
  assert.equal(fertilizerMatchesQuery(material, "potassium nitrate"), true);
  assert.equal(fertilizerMatchesQuery(material, "KNO3"), true);
  assert.equal(fertilizerMatchesQuery(material, "calcium"), false);
});

test("bag assay parser preserves invalid, blank, explicit zero and Persian decimals separately", () => {
  assert.equal(parseAssayInput("۱۳٫۲"), 13.2);
  assert.equal(parseAssayInput("٠"), 0);
  assert.equal(parseAssayInput(""), null);
  assert.ok(Number.isNaN(parseAssayInput("invalid")));
  assert.ok(Number.isNaN(parseAssayInput("0x10")));
});


test("chemical title and optional original name both remain searchable without changing the key", () => {
  const row = { name: "Brand A", chemical_catalogue_identity: {
    id: "fert-0001", catalogue_name: "Brand A", label: "NPK 12-12-36", label_fa: "کود 12-12-36",
    npk: "12-12-36",
  } };
  assert.equal(fertilizerDisplayName(row), "NPK 12-12-36 · Brand A");
  assert.equal(fertilizerDisplayName(row, "fa"), "کود 12-12-36 · Brand A");
  assert.equal(fertilizerMatchesQuery(row, "12-12-36"), true);
  assert.equal(fertilizerMatchesQuery(row, "brand a"), true);
  assert.equal(fertilizerMatchesQuery(row, "fert-0001"), true);
  assert.equal(row.name, "Brand A");
});


test("exact material name outranks a different compound containing the same formula", () => {
  const rows = [
    { name: "CO(NH2)2·H3PO4" }, { name: "CO(NH₂)₂" },
    { name: "5Ca(NO3)2·NH4NO3·10H2O" }, { name: "NH₄NO₃" },
  ];
  assert.deepEqual(fertilizerSearchNames(rows, "CO(NH2)2"), ["CO(NH₂)₂", "CO(NH2)2·H3PO4"]);
  assert.deepEqual(fertilizerSearchNames(rows, "NH4NO3"), ["NH₄NO₃", "5Ca(NO3)2·NH4NO3·10H2O"]);
  assert.deepEqual(fertilizerSearchNames(rows, "NH4"), ["5Ca(NO3)2·NH4NO3·10H2O", "NH₄NO₃"]);
  assert.deepEqual(fertilizerSearchNames(rows, ""), ["", ...rows.map(({ name }) => name)]);
  assert.deepEqual(fertilizerSearchNames(rows, "not present"), []);
});
