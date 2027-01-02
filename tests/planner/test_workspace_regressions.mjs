import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const frontend = new URL("../../frontend/", import.meta.url);
const vitest = fileURLToPath(new URL("node_modules/vitest/vitest.mjs", frontend));

for (const [name, expectedPassCount] of [
  ["keeps the sole route rejected when an earlier price-save refresh arrives", 2],
  ["submits the newly previewed route from the Policy panel", 1],
]) {
  test(name, async (t) => {
    const reportDirectory = await mkdtemp(join(tmpdir(), "workspace-regression-"));
    t.after(() => rm(reportDirectory, { recursive: true, force: true }));
    const reportPath = join(reportDirectory, "vitest.json");
    const child = spawn(
      process.execPath,
      [
        vitest,
        "run",
        "src/routes/WorkspacePage.test.tsx",
        "--testNamePattern",
        name,
        "--reporter=default",
        "--reporter=json",
        "--outputFile",
        reportPath,
      ],
      { cwd: frontend, stdio: "inherit" }
    );
    const [exitCode, signal] = await once(child, "exit");
    assert.equal(exitCode, 0, `Vitest failed for ${name} (${signal ?? `exit ${exitCode}`})`);
    const report = JSON.parse(await readFile(reportPath, "utf8"));
    assert.equal(report.numPassedTests, expectedPassCount, `Expected all regressions for ${name}`);
  });
}
