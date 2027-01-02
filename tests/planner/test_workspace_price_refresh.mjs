import assert from "node:assert/strict";
import test from "node:test";

import { refreshWorkspaceAfterPriceSave } from "../../frontend/src/routes/workspace/priceSaveRefresh.ts";

const activeRoute = { scenario_id: "route-1", state: "active" };
const activeWorkspace = { route_comparison: { scenarios: [activeRoute] } };
const rejectedWorkspace = {
  route_comparison: { scenarios: [{ ...activeRoute, state: "rejected" }] },
};

test("a delayed price refresh cannot restore a route rejected while it was pending", async () => {
  const response = Promise.withResolvers();
  let routeStateVersion = 0;
  let workspace = activeWorkspace;
  const refresh = refreshWorkspaceAfterPriceSave(
    () => response.promise,
    () => ({ workspaceEpoch: 0, routeStateVersion }),
    (next) => {
      workspace = next;
    }
  );

  workspace = rejectedWorkspace;
  routeStateVersion += 1;
  response.resolve(activeWorkspace);
  await refresh;

  assert.equal(workspace.route_comparison.scenarios[0].state, "rejected");
});

test("a price refresh installs the server workspace when the route state has not changed", async () => {
  const refreshedWorkspace = { ...activeWorkspace, budget_state: { total: 620 } };
  const appliedWorkspaces = [];

  await refreshWorkspaceAfterPriceSave(
    async () => refreshedWorkspace,
    () => ({ workspaceEpoch: 0, routeStateVersion: 0 }),
    (next) => appliedWorkspaces.push(next)
  );

  assert.deepEqual(appliedWorkspaces, [refreshedWorkspace]);
});

test("a delayed price refresh cannot replace a reloaded workspace", async () => {
  const response = Promise.withResolvers();
  let workspaceEpoch = 0;
  const refresh = refreshWorkspaceAfterPriceSave(
    () => response.promise,
    () => ({ workspaceEpoch, routeStateVersion: 0 }),
    () => assert.fail("applied the old workspace after reload")
  );

  workspaceEpoch += 1;
  response.resolve(activeWorkspace);
  await refresh;
});

test("a new price refresh can apply after a route change invalidates an earlier refresh", async () => {
  const delayedResponse = Promise.withResolvers();
  const appliedWorkspaces = [];
  let routeStateVersion = 0;
  const readVersion = () => ({ workspaceEpoch: 0, routeStateVersion });
  const applyWorkspace = (next) => appliedWorkspaces.push(next);
  const firstRefresh = refreshWorkspaceAfterPriceSave(
    () => delayedResponse.promise,
    readVersion,
    applyWorkspace
  );

  routeStateVersion += 1;
  const currentWorkspace = { ...rejectedWorkspace, budget_state: { total: 620 } };
  await refreshWorkspaceAfterPriceSave(async () => currentWorkspace, readVersion, applyWorkspace);
  delayedResponse.resolve(activeWorkspace);
  await firstRefresh;

  assert.deepEqual(appliedWorkspaces, [currentWorkspace]);
});

test("a failed price refresh is obsolete after a newer route state is installed", async () => {
  const response = Promise.withResolvers();
  let routeStateVersion = 0;
  const refresh = refreshWorkspaceAfterPriceSave(
    () => response.promise,
    () => ({ workspaceEpoch: 0, routeStateVersion }),
    () => assert.fail("applied a failed refresh")
  );

  routeStateVersion += 1;
  response.reject(new Error("Workspace request failed"));
  await refresh;
});

test("a current price refresh still reports its failure", async () => {
  const error = new Error("Workspace request failed");
  await assert.rejects(
    refreshWorkspaceAfterPriceSave(
      async () => {
        throw error;
      },
      () => ({ workspaceEpoch: 0, routeStateVersion: 0 }),
      () => assert.fail("applied a failed refresh")
    ),
    (reason) => reason === error
  );
});
