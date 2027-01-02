import type { WorkspaceData } from "../../api/workspace";

type WorkspaceRefreshVersion = {
  workspaceEpoch: number;
  routeStateVersion: number;
};

export async function refreshWorkspaceAfterPriceSave(
  fetchWorkspace: () => Promise<WorkspaceData>,
  readVersion: () => WorkspaceRefreshVersion | null,
  applyWorkspace: (workspace: WorkspaceData) => void
): Promise<void> {
  const startVersion = readVersion();
  if (startVersion === null) {
    return;
  }

  const refreshed = await fetchWorkspace();
  // A route mutation can complete after the refresh reads its snapshot.
  const currentVersion = readVersion();
  if (
    currentVersion?.workspaceEpoch === startVersion.workspaceEpoch &&
    currentVersion.routeStateVersion === startVersion.routeStateVersion
  ) {
    applyWorkspace(refreshed);
  }
}
