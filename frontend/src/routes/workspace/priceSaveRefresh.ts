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

  function isCurrent(version: WorkspaceRefreshVersion): boolean {
    const currentVersion = readVersion();
    return (
      currentVersion?.workspaceEpoch === version.workspaceEpoch &&
      currentVersion.routeStateVersion === version.routeStateVersion
    );
  }

  let refreshed: WorkspaceData;
  try {
    refreshed = await fetchWorkspace();
  } catch (error) {
    if (isCurrent(startVersion)) {
      throw error;
    }
    return;
  }

  // A route mutation can complete after the refresh reads its snapshot.
  if (isCurrent(startVersion)) {
    applyWorkspace(refreshed);
  }
}
