import assert from "node:assert/strict";
import test from "node:test";

import { buildSolverConfigPayload } from "../../frontend/app/solver_config.js";
import { isPrioritizedModel, solverModelLabel, targetPrioritySummary } from "../../frontend/app/solver_presentation.js";
import { diagnosticWarningLines } from "../../frontend/app/solver_diagnostic_warnings.js";

test("relative minimax UI selects all declared nitrogen forms and sulfur, with priorities", () => {
  const definitions = [
    { key: "solver_model", type: "string" },
    { key: "nitrogen_objective_mode", type: "string" },
    { key: "s_objective_enabled", type: "boolean" },
  ];
  const config = buildSolverConfigPayload(definitions, {
    solver_model: { value: "relative_minimax" },
    nitrogen_objective_mode: { checked: true, disabled: true },
    s_objective_enabled: { checked: false, disabled: true },
  });
  assert.deepEqual(config, {
    solver_model: "relative_minimax", nitrogen_objective_mode: "as_targets", s_objective_enabled: true,
  });
  assert.equal(isPrioritizedModel(config.solver_model), true);
  assert.equal(solverModelLabel(config.solver_model, (key) => key), "solver.model.relativeMinimax");
  assert.equal(targetPrioritySummary({
    solver_model: config.solver_model,
    target_priorities: { Ca: { under: 1, over: 2 } },
  }, "Ca", (key) => key), "solver.priority.resultSummary");
  assert.deepEqual(diagnosticWarningLines({
    nutrient_diagnostics: {
      relative_minimax: {
        stages: [{ priority: 3, max_scaled_error: 0.15 }],
        additional_above_baseline_mg_per_l: { Mg: 3.8, B: 0 },
      },
      feasibility: { application_status: "draft_only", status: "infeasible" },
    },
  }, (key) => key, String), [
    "solver.minimax.stage", "solver.minimax.addedExcess",
    "solver.diagnostic.draft_only", "solver.diagnostic.infeasible",
  ]);
});
