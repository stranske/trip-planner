import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";

const run = promisify(execFile);
const frontend = fileURLToPath(new URL("../../frontend/", import.meta.url));
const testName =
  "does not overwrite active budget B with dirty draft A after a refresh switches active scenario";

test(testName, async () => {
  let result;
  let runError;
  try {
    result = await run(
      process.execPath,
      [
        "node_modules/vitest/vitest.mjs",
        "run",
        "src/components/budget/WorkspaceBudgetPanel.test.tsx",
        "--testNamePattern",
        testName + "$",
        "--reporter=json",
      ],
      { cwd: frontend },
    );
  } catch (error) {
    result = error;
    runError = error;
  }

  let report;
  try {
    report = JSON.parse(result.stdout);
  } catch (error) {
    throw new Error(`Vitest did not return a test report.\n${result.stderr || result.stdout}`, {
      cause: runError ?? error,
    });
  }
  const matchingTests = report.testResults
    .flatMap((file) => file.assertionResults)
    .filter((entry) => entry.title === testName);
  assert.equal(matchingTests.length, 1, "Expected exactly one named budget regression");
  const [regression] = matchingTests;
  if (regression.status === "failed") {
    assert.fail(regression.failureMessages.join("\n"));
  }
  assert.equal(regression.status, "passed", "The named budget regression must execute");
  if (runError) {
    throw runError;
  }
});
