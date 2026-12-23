import { expect, test, type Locator, type Page } from "@playwright/test";

/**
 * Report, strategies and leagues, as a reader goes through them. The data is whatever the stack
 * holds, so this checks what every squad and league has in common, and names none of it.
 */

/** What a strategy is called, and the block or sentence that its facts are in. */
const STRATEGIES: { title: string; facts: (main: Locator) => Locator }[] = [
  {
    title: "Template players",
    facts: (main) =>
      main.getByRole("region", { name: /^You own \d+ of \d+$/ }).or(main.getByText(/^No player is owned by [\d.]+%/)),
  },
  {
    title: "Differentials",
    facts: (main) =>
      main.getByRole("region", { name: /^Your \d+ differentials?$/ }).or(main.getByText(/^You own no differentials at/)),
  },
  { title: "Fixture swings", facts: (main) => main.getByRole("region", { name: "Teams whose fixtures swing" }) },
  { title: "Captaincy", facts: (main) => main.getByRole("region", { name: /^Your (\d+ )?captain options/ }) },
  {
    title: "Chip timing",
    // Without chips the facts say so in the words of the verdict above them.
    facts: (main) =>
      main.getByRole("region", { name: /^Your \d+ chips?$/ }).or(main.getByText(/^You have no chips/).nth(1)),
  },
  { title: "Mini-league tactics", facts: (main) => main.getByRole("region", { name: /^(The gap|Leagues used)$/ }) },
];
const PER_LEAGUE = "Mini-league tactics";

const OUTCOME = /^(On track|Consider action|Not applicable|Needs league data)$/;
const HEALTH = /^(FPL data up to date|FPL cannot be reached|Cache down|No FPL data loaded yet)$/;
/** Without Claude's text the panel says why, or that it is being written. */
const NO_TEXT = /^(No explanation|Claude is writing the explanation|The explanation is still being written)/;
const NOT_ANALYSED = /skipped — \S|The (last|GW\d+) analysis failed|Not analysed for GW\d+ yet/;
const NOTHING_TO_COMPARE = /^(You are the only entry in this league\.|Entry \d+’s picks were not stored)/;

/**
 * The answers other than 2xx that belong to a working app, by path and error code. Both mean that a
 * league has nobody to compare with, and the league screen says so. No 503 is among them.
 */
const DESIGNED_ERRORS = [
  { path: /\/differentials$/, status: 409, code: "no_comparison_target" },
  { path: /\/differentials$/, status: 409, code: "comparison_target_missing_picks" },
];

/** Notes what goes wrong behind the screens. IDs are left out of the notes. */
function watch(page: Page) {
  const problems: string[] = [];
  const pending: Promise<void>[] = [];
  const apiPath = (url: string) => {
    const { pathname } = new URL(url);
    return pathname.startsWith("/api/v1/") ? pathname : null;
  };
  const masked = (path: string) => path.replace(/\/\d+(?=\/|$)/g, "/{id}");
  page.on("pageerror", ({ name }) => problems.push(`the page threw ${name}`));
  page.on("requestfailed", (request) => {
    const path = apiPath(request.url());
    // Leaving a screen cancels what it was still asking for.
    if (path && request.failure()?.errorText !== "net::ERR_ABORTED") problems.push(`no answer from ${masked(path)}`);
  });
  page.on("response", (response) => {
    const path = apiPath(response.url());
    if (!path || response.ok()) return;
    const judge = async () => {
      const body = await response.json().catch(() => null);
      const code: unknown = body?.error?.code;
      const designed = DESIGNED_ERRORS.some(
        (error) => error.path.test(path) && error.status === response.status() && error.code === code,
      );
      if (!designed) problems.push(`${response.status()} from ${masked(path)}`);
    };
    pending.push(judge());
  });
  return async () => {
    await Promise.all(pending);
    for (const description of new Set(problems)) test.info().annotations.push({ type: "problem", description });
    expect(problems).toEqual([]);
  };
}

const note = (description: string) => void test.info().annotations.push({ type: "note", description });

const mainOf = (page: Page) => page.getByRole("main");
const titleOf = (page: Page) => mainOf(page).getByRole("heading", { level: 1 });
/** The rows of a table or of a part of it that are about something, without the headings. */
const rowsIn = (part: Locator) => part.getByRole("row").filter({ has: part.page().getByRole("link") });
const groupIn = (table: Locator, name: string) =>
  table.getByRole("rowgroup").filter({ has: table.page().getByRole("rowheader", { name, exact: true }) });

/** A phone has the links in a menu, which closes once one is chosen. */
async function goTo(page: Page, name: string) {
  const menu = page.getByRole("button", { name: "Menu", exact: true });
  const folded = await menu.isVisible();
  if (folded) await menu.click();
  const links = (folded ? page.getByRole("dialog", { name: "Menu" }) : page).getByRole("navigation", { name: "Main" });
  await expect(links.getByRole("link")).toHaveCount(3);
  await links.getByRole("link", { name, exact: true }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
}

/** The way back is a link above the title, not the browser's button. */
const goBack = (page: Page, name: string) => mainOf(page).getByRole("link", { name, exact: true }).first().click();

async function checkReport(page: Page) {
  await expect(titleOf(page)).toHaveText(/^Gameweek \d+ report$/);
  await expect(page.getByRole("banner").getByRole("button", { name: HEALTH })).toBeVisible();

  const team = mainOf(page).getByRole("region", { name: "Your team" });
  await expect(team.getByRole("term")).toHaveText([/^In the bank/, /^Team value/, /^Overall rank/, /^Chips left/]);
  await expect(team.getByRole("definition")).toHaveText([/^£\d+\.\d/, /^£\d+\.\d/, /\d|–/, /\S/]);

  const squad = mainOf(page).getByRole("region", { name: "Your squad" }).getByRole("table");
  await expect(rowsIn(squad)).toHaveCount(15);
  await expect(rowsIn(groupIn(squad, "Starting XI"))).toHaveCount(11);
  await expect(rowsIn(groupIn(squad, "Bench"))).toHaveCount(4);
  await expect(squad.getByRole("img", { name: /^(Captain|Triple Captain)$/ })).toHaveCount(1);
  await expect(squad.getByRole("img", { name: "Vice-captain", exact: true })).toHaveCount(1);
  return squad;
}

/** Opens a player from a row and comes back to the report. */
async function checkPlayer(page: Page, row: Locator, place: RegExp) {
  const link = row.getByRole("rowheader").getByRole("link");
  const address = await link.getAttribute("href");
  expect(address).toMatch(/^\/players\/\d+$/);
  await link.click();
  await expect(page).toHaveURL((url) => url.pathname === address);
  await expect(titleOf(page)).toHaveText(/\S/);
  await expect(mainOf(page).getByText(place)).toBeVisible();
  await expect(mainOf(page).getByRole("region", { name: "Form and price" })).toBeVisible();
  await goBack(page, "Report");
  await expect(titleOf(page)).toHaveText(/^Gameweek \d+ report$/);
}

/** Every strategy has a row with a verdict, or with the reason why there is none. */
async function checkStrategyList(page: Page) {
  await expect(titleOf(page)).toHaveText(/^Strategies for gameweek \d+$/);
  const items = mainOf(page).getByRole("list", { name: "Strategies" }).getByRole("listitem");
  const used = mainOf(page).getByRole("region", { name: "Leagues used" });
  const analysed = await used.getByRole("listitem").filter({ has: page.getByRole("link") }).count();
  for (const { title } of STRATEGIES) {
    const named = items.filter({ has: page.getByRole("heading", { level: 2, name: new RegExp(`^${title}`) }) });
    await expect(named).toHaveCount(title === PER_LEAGUE ? Math.max(1, analysed) : 1);
  }
  await expect(items).toHaveCount(STRATEGIES.length - 1 + Math.max(1, analysed));

  const opens: number[] = [];
  for (const [i, item] of (await items.all()).entries()) {
    if (await item.getByRole("link").count()) {
      await expect(item.getByText(OUTCOME)).toBeVisible();
      await expect(item.getByRole("paragraph")).toHaveText(/\S/);
      opens.push(i);
    } else {
      await expect(item.getByRole("paragraph")).toHaveText(["Not worked out this time", /\S/]);
      note("a strategy was not worked out; its reason is shown");
    }
  }
  return opens;
}

/** The row's own screen: verdict, facts and the panel for Claude's text. */
async function checkStrategy(page: Page, index: number) {
  const main = mainOf(page);
  const row = main.getByRole("list", { name: "Strategies" }).getByRole("listitem").nth(index);
  const heading = (await row.getByRole("heading", { level: 2 }).innerText()).trim();
  const strategy = STRATEGIES.find(({ title }) => heading.startsWith(title))!;
  await row.getByRole("link").click();
  await expect(titleOf(page)).toHaveText(new RegExp(`^${strategy.title}( in .+)?, gameweek \\d+$`));
  await expect(main.getByText(OUTCOME)).toBeVisible();
  const facts = strategy.facts(main);
  await expect(facts).toBeVisible();
  // Facts are figures, except where there is no league to have any.
  await expect(facts).toHaveText(/\d|No private league has been analysed yet/);

  const panel = main.getByRole("region", { name: "What it means for you" });
  await expect(panel.getByRole("listitem").or(panel.getByText(NO_TEXT)).first()).toBeVisible();
  await goBack(page, "Strategies");
  await expect(titleOf(page)).toHaveText(/^Strategies for gameweek \d+$/);
}

/** Every league is analysed, or says why it is not. Gives the links of those that are. */
async function checkLeagueList(page: Page) {
  await expect(titleOf(page)).toHaveText("Your leagues");
  const table = mainOf(page).getByRole("table", { name: "Your leagues" });
  await expect(table).toHaveAttribute("aria-busy", "false");
  const rows = table.getByRole("row").filter({ has: page.getByRole("rowheader") });
  if ((await rows.count()) === 0) {
    await expect(table.getByText("You are not in any league.")).toBeVisible();
    note("this manager is in no league");
  }
  for (const row of await rows.all()) {
    await expect(row.getByRole("rowheader")).toHaveText(/\S/);
    const [entries, rank, points, analysis] = [0, 1, 2, 3].map((i) => row.getByRole("cell").nth(i));
    if (await row.getByRole("link").count()) {
      for (const figure of [entries!, rank!, points!]) await expect(figure).toHaveText(/\d$/);
      await expect(analysis!).toHaveText(/(Complete|Partial)\s*\d+ of \d+ entries, GW\d+/);
    } else {
      await expect(analysis!).toHaveText(NOT_ANALYSED);
    }
  }
  return rows.getByRole("link");
}

/** Both views of a league, and my squad beside the leader's. */
async function checkLeague(page: Page) {
  const main = mainOf(page);
  const views = main.getByRole("navigation", { name: "League views" });
  const radar = main.getByRole("table", { name: "Differential radar" });
  await expect(radar).toHaveAttribute("aria-busy", "false");
  await expect(radar.getByRole("rowgroup").filter({ has: page.getByRole("rowheader", { name: /own/ }) })).toHaveCount(3);
  // My own fifteen are among them.
  expect(await rowsIn(radar).count()).toBeGreaterThanOrEqual(15);

  await views.getByRole("link", { name: "Threat table" }).click();
  const threat = main.getByRole("region", { name: "Threat table" }).getByRole("table");
  await expect(threat).toHaveAttribute("aria-busy", "false");
  const nobody = threat.getByText("No player in this league gains your rivals more than you.");
  await expect(rowsIn(threat).or(nobody).first()).toBeVisible();

  await views.getByRole("link", { name: "Differential radar" }).click();
  const leader = main.getByRole("region", { name: /^(You against the leader|You lead this league)$/ });
  const compare = leader.getByRole("link", { name: "Compare both squads" });
  const nothing = leader.getByText(NOTHING_TO_COMPARE);
  await expect(compare.or(nothing)).toBeVisible();
  if (await nothing.isVisible()) {
    note("the first analysed league has nobody to compare with; the screen says so");
    return;
  }
  await compare.click();
  await expect(titleOf(page)).toHaveText(/^You and \S/);
  const squads = main.getByRole("table");
  await expect(squads).toHaveCount(2);
  for (const squad of await squads.all()) {
    await expect(rowsIn(groupIn(squad, "Starting XI"))).toHaveCount(11);
    await expect(rowsIn(groupIn(squad, "Bench"))).toHaveCount(4);
  }
}

test("report, strategies and leagues", async ({ page }) => {
  const expectNoProblems = watch(page);

  await test.step("the report shows the squad", async () => {
    await page.goto("/");
    await checkReport(page);
  });

  await test.step("a player opens from the squad and leads back", async () => {
    const squad = await checkReport(page);
    await checkPlayer(page, rowsIn(groupIn(squad, "Starting XI")).first(), /In your starting XI/);
    await checkPlayer(page, rowsIn(groupIn(squad, "Bench")).last(), /On your bench/);
  });

  const opens = await test.step("the strategies are listed", async () => {
    await goTo(page, "Strategies");
    return checkStrategyList(page);
  });

  for (const index of opens) {
    await test.step(`strategy ${index + 1} of the list opens`, () => checkStrategy(page, index));
  }

  await test.step("the leagues are listed", async () => {
    await goTo(page, "Leagues");
    const analysed = await checkLeagueList(page);
    if ((await analysed.count()) === 0) {
      note("no league is analysed, so no league screen was opened");
      return;
    }
    await test.step("the first analysed league opens", async () => {
      await analysed.first().click();
      await expect(page).toHaveURL(/\/leagues\/\d+/);
      await checkLeague(page);
    });
  });

  await test.step("nothing failed behind the screens", expectNoProblems);
});

/** Presses Tab until the focus is there, as a reader without a mouse does. */
async function tabTo(page: Page, target: Locator) {
  await expect(target).toBeVisible();
  const reached = () => target.evaluate((element) => element === document.activeElement);
  // An opened menu puts the focus inside it.
  for (let presses = 0; !(await reached()); presses++) {
    if (presses === 12) throw new Error("Tab does not reach the link or button");
    await page.keyboard.press("Tab");
  }
}

test("the navigation works from the keyboard", async ({ page }) => {
  const expectNoProblems = watch(page);
  for (const { from, name, title } of [
    { from: "/", name: "Strategies", title: /^Strategies for gameweek \d+$/ },
    { from: "/", name: "Leagues", title: /^Your leagues$/ },
    { from: "/leagues", name: "Report", title: /^Gameweek \d+ report$/ },
  ]) {
    await test.step(`to ${name}`, async () => {
      await page.goto(from);
      await expect(titleOf(page)).toHaveText(/\S/);
      const menu = page.getByRole("button", { name: "Menu", exact: true });
      if (await menu.isVisible()) {
        await tabTo(page, menu);
        await page.keyboard.press("Enter");
      }
      const link = page.getByRole("navigation", { name: "Main" }).getByRole("link", { name, exact: true });
      await tabTo(page, link);
      await page.keyboard.press("Enter");
      await expect(titleOf(page)).toHaveText(title);
    });
  }
  await test.step("nothing failed behind the screens", expectNoProblems);
});
