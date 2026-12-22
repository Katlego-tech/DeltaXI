import { relative } from "node:path";
import type { FullConfig, FullResult, Reporter, TestCase, TestResult, TestStep } from "@playwright/test/reporter";

/**
 * Prints test titles, the step a test failed in and the line, and the test's own notes. Playwright's
 * error messages quote the page, which may show a real manager's data, so they are left out.
 */
export default class QuietReporter implements Reporter {
  private root = "";

  onBegin(config: FullConfig) {
    this.root = config.rootDir;
  }

  onTestEnd(test: TestCase, result: TestResult) {
    const project = test.parent.project()?.name ?? "";
    console.log(`${result.status}: [${project}] ${test.title} (${(result.duration / 1000).toFixed(1)} s)`);
    for (const { type, description } of result.annotations) console.log(`  ${type}: ${description ?? ""}`);
    if (result.status === test.expectedStatus) return;
    const steps = failedSteps(result.steps);
    for (const { title } of steps.filter(({ category }) => category === "test.step")) console.log(`  in: ${title}`);
    if (result.errors.some(({ message }) => message?.includes("Executable doesn't exist"))) {
      console.log("  no browser: run `npx playwright install chromium`, or set E2E_CHROME_PATH to a Chrome");
    }
    for (const { location } of result.errors) {
      if (location) console.log(`  at: ${relative(this.root, location.file)}:${location.line}`);
    }
  }

  onError() {
    console.log("Playwright could not run the tests. `npx playwright test --reporter=line` says why.");
  }

  onEnd({ status }: FullResult) {
    console.log(`end-to-end: ${status}`);
  }

  printsToStdio() {
    return true;
  }
}

/** The steps the error went through, outermost first. */
const failedSteps = (steps: TestStep[]): TestStep[] =>
  steps.filter(({ error }) => error).flatMap((step) => [step, ...failedSteps(step.steps)]);
