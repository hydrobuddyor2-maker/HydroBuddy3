import assert from "node:assert/strict";
import test from "node:test";
import { existsSync } from "node:fs";
import metadata from "../../frontend/app/crop_profile_metadata.js";
import { filterCropProfiles, cropFilterValues } from "../../frontend/app/crop_profile_filters.js";

const profiles = Object.keys(metadata).map(filename => ({ filename, deletable: false }));
test("classification only references real shipped profiles; custom profiles remain available", () => {
  for (const profile of profiles) {
    assert.ok(existsSync(new URL("../../data/nutrient_solutions/" + profile.filename, import.meta.url)), profile.filename);
  }
  const custom = { filename: "custom.yml", deletable: true };
  assert.equal(filterCropProfiles([...profiles, custom], {}).length, profiles.length + 1);
  assert.equal(filterCropProfiles([custom], { cultivation: "soil" }).length, 0);
});
test("soil pepper filters to existing Yara target", () => {
  assert.deepEqual(filterCropProfiles(profiles, { cultivation: "soil", substrates: "soil", crop: "pepper", stage: "base" }).map(p => p.filename),
    ["AGR001_Yara2026_p53_Base.yml"]);
});
test("rockwool tomato stage selects actual UF profile and coir is not invented", () => {
  assert.deepEqual(filterCropProfiles(profiles, { cultivation: "hydro", substrates: "rockwool", crop: "tomato", stage: "cluster2" }).map(p => p.filename),
    ["AGR001_UF_HS796_TOMATO_02.yml"]);
  assert.deepEqual(cropFilterValues(profiles, { cultivation: "hydro", substrates: "coir" }, "crop"), ["pepper"]);
  assert.deepEqual(cropFilterValues(profiles, { cultivation: "soil" }, "substrates"), ["soil"]);
});
