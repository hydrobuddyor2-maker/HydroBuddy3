import assert from "node:assert/strict";
import test from "node:test";
import { monitorResponseAge } from "../../frontend/app/sensor_monitor_view.js";

test("sensor monitor refuses unknown, coerced and future-dated evidence", () => {
  for (const age of [null, undefined, "", "0", false, NaN, Infinity, -1, -0.001]) {
    assert.equal(monitorResponseAge(age, 0.1, 5), null);
  }
  for (const elapsed of [null, undefined, "1", false, NaN, Infinity, -0.1]) {
    assert.equal(monitorResponseAge(0, elapsed, 5), null);
  }
  for (const limit of [null, undefined, "5", NaN, Infinity, -1, 0]) {
    assert.equal(monitorResponseAge(0, 0, limit), null);
  }
});

test("sensor monitor counts transit delay and rejects the exact freshness boundary", () => {
  assert.equal(monitorResponseAge(0, 0, 5), 0);
  assert.equal(monitorResponseAge(2, 1, 5), 3);
  assert.equal(monitorResponseAge(4, 0.999, 5), 4.999);
  assert.equal(monitorResponseAge(4, 1, 5), null);
  assert.equal(monitorResponseAge(4, 2, 5), null);
  assert.equal(monitorResponseAge(Number.MAX_VALUE, Number.MAX_VALUE, Number.MAX_VALUE), null);
});
