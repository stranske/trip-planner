import { execFile } from "node:child_process";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";

const execFileAsync = promisify(execFile);
const frontend = new URL("../../frontend/", import.meta.url);
const vitest = fileURLToPath(new URL("node_modules/vitest/vitest.mjs", frontend));

for (const name of [
  "keeps the sole route rejected when an earlier price-save refresh arrives",
  "submits the newly previewed route from the Policy panel",
]) {
  test(name, async () => {
    await execFileAsync(
      process.execPath,
      [vitest, "run", "src/routes/WorkspacePage.test.tsx", "--testNamePattern", name],
      { cwd: fileURLToPath(frontend) }
    );
  });
}
