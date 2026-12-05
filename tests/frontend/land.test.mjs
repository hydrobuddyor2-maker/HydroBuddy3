import test from "node:test";
import assert from "node:assert/strict";
import { bounds, areaHectares, sentinelURL, soilURL, scenes, validateSnapshot, EARTH, COLLECTION } from "../../frontend/app/land_core.js";

test("offline area and bounds", () => {
  assert.ok(Math.abs(areaHectares([0,0,.01,.01]) - 123.64) < .1);
  for (const invalid of [[0,0,0,1],[0,0,2,1],[0,-86,.1,0],[null,0,1,1],[0,0,NaN,1]]) {
    assert.throws(() => bounds(...invalid), /invalidBounds/);
  }
});
test("provider URLs are fixed and validate inputs", () => {
  const box = [57.1,27.2,57.11,27.21];
  const url = new URL(sentinelURL(box,"2025-01-01","2025-01-31"));
  assert.equal(url.origin,"https://earth-search.aws.element84.com");
  assert.equal(url.searchParams.get("bbox"),box.join(","));
  assert.throws(() => sentinelURL(box,"2025-02-30","2025-03-01"),/invalidDates/);
  const wms = new URL(soilURL(box,"phh2o","0-5cm"));
  assert.equal(wms.searchParams.get("LAYERS"),"phh2o_0-5cm_mean");
  assert.equal(wms.searchParams.get("SRS"),"EPSG:4326");
  assert.throws(() => soilURL(box,"../secret","0-5cm"),/invalidLayer/);
});
test("reject malformed provider responses and stored URLs", () => {
  assert.throws(() => scenes({}),/invalidProvider/);
  const source = EARTH + "/collections/" + COLLECTION + "/items/example";
  const found = scenes({type:"FeatureCollection",features:[{id:"example",properties:{datetime:"2025-01-15T12:00:00Z"}}]});
  assert.equal(found[0].cloud_percent,null);
  assert.equal(found[0].source,source);
  const box=[57.1,27.2,57.11,27.21];
  const item={kind:"sentinel",box,start:"2025-01-01",end:"2025-01-31",retrieved:"2025-02-01T00:00:00Z",source:sentinelURL(box,"2025-01-01","2025-01-31"),scenes:found};
  assert.deepEqual(validateSnapshot(JSON.parse(JSON.stringify(item))),item);
  assert.throws(() => validateSnapshot({...item,source:"https://example.com"}),/invalidProvider/);
});
