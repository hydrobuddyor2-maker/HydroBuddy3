import metadata from "./crop_profile_metadata.js";
import { storageGet, storageSet } from "./storage.js";

const order = ["cultivation", "substrates", "crop", "stage"];
const storageKey = "horticalc.cropProfileFilters.v1";
export function filterCropProfiles(profiles, filters = {}) {
  const active = order.filter(key => Boolean(filters[key]));
  if (!active.length) return profiles;
  return profiles.filter(profile => {
    const meta = profile.deletable ? null : metadata[profile.filename];
    return meta && active.every(key => key === "substrates"
      ? meta.substrates.includes(filters[key]) : meta[key] === filters[key]);
  });
}
export function cropFilterValues(profiles, filters, key) {
  const prefix = Object.fromEntries(order.slice(0, order.indexOf(key)).map(k => [k, filters[k]]));
  return [...new Set(filterCropProfiles(profiles, prefix).flatMap(profile => {
    const meta = profile.deletable ? null : metadata[profile.filename];
    return meta ? [meta[key]].flat() : [];
  }))].sort();
}
export function createCropProfileFilters({ select, t, onChange }) {
  const stored = storageGet(storageKey, {}) || {};
  const filters = Object.fromEntries(order.map(key => [key, typeof stored[key] === "string" ? stored[key] : ""]));
  const root = document.createElement("fieldset");
  root.id = "cropProfileFilters";
  root.hidden = true;
  select.closest(".water-control-group").before(root);
  const legend = document.createElement("legend");
  const choices = document.createElement("div");
  choices.className = "crop-filter-options";
  root.append(legend, choices);
  const controls = order.map((key, index) => {
    const label = document.createElement("label");
    const caption = document.createElement("span");
    const control = document.createElement("select");
    control.id = "cropFilter-" + key;
    control.addEventListener("change", () => {
      filters[key] = control.value;
      for (const later of order.slice(index + 1)) filters[later] = "";
      storageSet(storageKey, filters);
      onChange();
    });
    label.append(caption, control);
    choices.append(label);
    return { key, caption, control };
  });
  const note = document.createElement("p");
  note.className = "hint";
  const clear = document.createElement("button");
  clear.type = "button";
  clear.id = "clearCropFilters";
  clear.className = "btn btn--outline";
  clear.addEventListener("click", () => {
    for (const key of order) filters[key] = "";
    storageSet(storageKey, filters);
    onChange();
  });
  root.append(note, clear);

  function refresh(profiles, enabled) {
    root.hidden = !enabled;
    if (!enabled) return;
    legend.textContent = t("cropFilter.title");
    for (const { key, caption, control } of controls) {
      const values = cropFilterValues(profiles, filters, key);
      if (profiles.length && !values.includes(filters[key])) filters[key] = "";
      caption.textContent = t("cropFilter." + key);
      control.replaceChildren(new window.Option(t("cropFilter.all"), ""), ...values.map(value =>
        new window.Option(t("cropFilter.value." + value), value)));
      control.value = filters[key];
    }
    note.textContent = t("cropFilter.hint");
    clear.textContent = t("cropFilter.clear");
  }
  return { refresh, apply: profiles => filterCropProfiles(profiles, filters) };
}
