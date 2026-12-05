// CI-only script in a copied packaged Windows frontend, never a release asset.
import * as api from "./app/api.js";
import { check, sameDoses, until, exerciseOriginalUI } from "./p0-ui-scenario.js";

async function main() {
  await until(() => document.querySelector("#apiStatus").dataset.state === "ready", "Windows original UI boot");
  const fixture = await fetch("./p0-fixture.json").then((response) => response.json());
  const recipes = await api.fetchRecipes();
  const earlier = recipes.find((item) => item.name === "P0_GUI_connected");
  const mode = earlier ? "relaunch" : "connected";
  const result = await exerciseOriginalUI(fixture, "Windows_UI_" + mode);
  if (earlier) {
    const saved = await api.fetchRecipeData(earlier.filename);
    check(sameDoses(saved.fertilizers, result.fertilizers), "Windows cold restart changed doses");
  }
  await api.saveRecipeData({
    name: "P0_GUI_" + mode,
    liters: 1000,
    fertilizers: result.fertilizers,
    water_profile: "Windows_UI_" + mode,
    solver_config: { solver_model: "relative_minimax" },
  });
  document.title = "HortiCalc P0 GUI " + mode + " passed";
}

main().catch(async (error) => {
  console.error(error);
  try {
    await api.saveRecipeData({ name: "P0_GUI_FAILED", liters: 1, fertilizers: [] });
  } finally {
    document.title = "HortiCalc P0 GUI failed";
    document.body.dataset.p0Error = String(error);
    const message = document.createElement("pre");
    message.textContent = String(error);
    document.body.prepend(message);
  }
});
