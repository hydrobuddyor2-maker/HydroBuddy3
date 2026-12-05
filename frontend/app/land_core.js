// Independent remote sensing module. Only explicitly requested fixed-provider GETs.
export const EARTH = "https://earth-search.aws.element84.com/v1";
export const PLANETARY = "https://planetarycomputer.microsoft.com/api/stac/v1";
export const PC_COLLECTION = "sentinel-2-l2a";
export const SOIL = "https://maps.isric.org/mapserv";
export const COLLECTION = "sentinel-2-c1-l2a";
export const STORAGE_KEY = "horticalc.land.snapshot.v1";
export const PROPERTIES = ["phh2o", "soc", "nitrogen", "clay", "sand", "silt", "cec", "bdod", "cfvo", "ocd"];
export const STATISTICS = ["mean", "Q0.05", "Q0.5", "Q0.95", "uncertainty"];
export const DEPTHS = ["0-5cm", "5-15cm", "15-30cm", "30-60cm", "60-100cm", "100-200cm"];

export function bounds(west, south, east, north) {
  const values = [west, south, east, north];
  if (!values.every(Number.isFinite) || west < -180 || east > 180 || south < -85 || north > 85 ||
      east <= west || north <= south || east - west > 1 || north - south > 1) {
    throw new Error("invalidBounds");
  }
  return values;
}

export function areaHectares(box) {
  const [w, s, e, n] = bounds(...box);
  const rad = Math.PI / 180;
  return 6371008.8 ** 2 * (e - w) * rad * (Math.sin(n * rad) - Math.sin(s * rad)) / 10000;
}

export function sentinelURL(box, start, end, provider = "earth") {
  bounds(...box);
  const valid = (value) => /^\d{4}-\d{2}-\d{2}$/.test(value) &&
    Number.isFinite(Date.parse(value)) && new Date(value).toISOString().slice(0, 10) === value;
  if (!valid(start) || !valid(end) || start > end ||
      Date.parse(end) - Date.parse(start) > 366 * 86400000) throw new Error("invalidDates");
  if (!["earth","planetary"].includes(provider)) throw new Error("invalidProvider");
  const url = new URL(provider === "earth" ? EARTH + "/collections/" + COLLECTION + "/items" : PLANETARY + "/search");
  if (provider === "planetary") url.searchParams.set("collections", PC_COLLECTION);
  url.searchParams.set("bbox", box.join(","));
  url.searchParams.set("datetime", start + "T00:00:00Z/" + end + "T23:59:59Z");
  url.searchParams.set("limit", "20");
  return url.href;
}

export function soilURL(box, property, depth, legend = false, statistic = "mean") {
  bounds(...box);
  if (!PROPERTIES.includes(property) || !DEPTHS.includes(depth) || !STATISTICS.includes(statistic)) throw new Error("invalidLayer");
  const url = new URL(SOIL);
  const layer = property + "_" + depth + "_" + statistic;
  const common = { map: "/map/" + property + ".map", SERVICE: "WMS", VERSION: "1.1.1", FORMAT: "image/png" };
  const query = legend ? { ...common, REQUEST: "GetLegendGraphic", LAYER: layer } :
    { ...common, REQUEST: "GetMap", LAYERS: layer, STYLES: "", SRS: "EPSG:4326",
      BBOX: box.join(","), WIDTH: "256", HEIGHT: "256", TRANSPARENT: "TRUE" };
  for (const [k,v] of Object.entries(query)) url.searchParams.set(k, v);
  return url.href;
}

function sceneSource(id, provider) {
  return (provider === "earth" ? EARTH + "/collections/" + COLLECTION : PLANETARY + "/collections/" + PC_COLLECTION) + "/items/" + encodeURIComponent(id);
}
export function scenes(payload, provider = "earth") {
  if (payload?.type !== "FeatureCollection" || !Array.isArray(payload.features)) throw new Error("invalidProvider");
  return payload.features.slice(0, 20).map((feature) => {
    const p = feature.properties || {};
    const id = feature.id;
    if (typeof id !== "string" || !/^[A-Za-z0-9_.-]{1,200}$/.test(id) ||
        typeof p.datetime !== "string" || !Number.isFinite(Date.parse(p.datetime))) throw new Error("invalidProvider");
    const cloud = p["eo:cloud_cover"];
    return { id, datetime: p.datetime, cloud_percent: Number.isFinite(cloud) && cloud >= 0 && cloud <= 100 ? cloud : null,
      source: sceneSource(id,provider) };
  });
}

async function response(url) {
  const r = await fetch(url, { credentials: "omit", redirect: "error", referrerPolicy: "no-referrer",
    signal: globalThis.AbortSignal.timeout(25000) });
  if (!r.ok) throw new Error("providerUnavailable");
  return r;
}

export async function searchSentinel(box, start, end, provider = "earth") {
  const url = sentinelURL(box, start, end, provider);
  const r = await response(url);
  const raw = await r.text();
  if (raw.length > 8000000) throw new Error("invalidProvider");
  return { kind: "sentinel", box, start, end, retrieved: new Date().toISOString(), source: url, provider,
    scenes: scenes(JSON.parse(raw),provider) };
}

export async function png(url) {
  const r = await response(url);
  const bytes = new Uint8Array(await r.arrayBuffer());
  if (!r.headers.get("content-type")?.toLowerCase().includes("image/png") || bytes.length < 24 ||
      bytes.length > 1500000 || ![137,80,78,71,13,10,26,10].every((v,i) => bytes[i] === v)) {
    throw new Error("invalidProvider");
  }
  let binary = "";
  for (let i=0; i<bytes.length; i+=8192) binary += String.fromCharCode(...bytes.subarray(i,i+8192));
  return "data:image/png;base64," + globalThis.btoa(binary);
}

export async function fetchSoilMap(box, property, depth, statistic = "mean") {
  const source = soilURL(box, property, depth, false, statistic);
  const image = await png(source);
  // A legend is essential to interpret the color map; fail explicitly if not provided.
  const legend = await png(soilURL(box, property, depth, true, statistic));
  return { kind:"soilgrids", box, property, depth, retrieved:new Date().toISOString(), source,
    image, legend, resolution_m:250, statistic:statistic === "mean" ? "mean_prediction" : statistic };
}

export function validateSnapshot(item) {
  if (!item || !Array.isArray(item.box) || item.box.length !== 4 || !Number.isFinite(Date.parse(item.retrieved))) throw new Error("invalidProvider");
  bounds(...item.box);
  if (item.kind === "sentinel") {
    const provider = item.provider ?? "earth";
    if (item.source !== sentinelURL(item.box,item.start,item.end,provider) || !Array.isArray(item.scenes) || item.scenes.length > 20) throw new Error("invalidProvider");
    for (const s of item.scenes) {
      if (!/^[A-Za-z0-9_.-]{1,200}$/.test(s.id) || s.source !== sceneSource(s.id,provider) ||
        !Number.isFinite(Date.parse(s.datetime)) || (s.cloud_percent !== null && (!Number.isFinite(s.cloud_percent) || s.cloud_percent < 0 || s.cloud_percent > 100))) throw new Error("invalidProvider");
    }
  } else if (item.kind === "soilgrids") {
    if (!["mean_prediction", ...STATISTICS.filter(v=>v!=="mean")].includes(item.statistic) || item.source !== soilURL(item.box,item.property,item.depth,false,item.statistic === "mean_prediction" ? "mean" : item.statistic) || item.resolution_m !== 250) throw new Error("invalidProvider");
    for (const image of [item.image,item.legend]) {
      if (typeof image !== "string" || image.length > 2100000 || !/^data:image\/png;base64,[A-Za-z0-9+/=]+$/.test(image)) throw new Error("invalidProvider");
    }
  } else throw new Error("invalidProvider");
  return item;
}
