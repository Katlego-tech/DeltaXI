import { readFileSync } from "node:fs";
import { describe, expect, expectTypeOf, it } from "vitest";
import differentialsExample from "@/test/fixtures/league-differentials.json";
import overviewExample from "@/test/fixtures/league-overview.json";
import leaguesExample from "@/test/fixtures/leagues.json";
import squadExample from "@/test/fixtures/league-entry-squad.json";
import playerExample from "@/test/fixtures/player.json";
import playerLeaguesExample from "@/test/fixtures/player-leagues.json";
import reportExample from "@/test/fixtures/report.json";
import strategiesExample from "@/test/fixtures/strategies.json";
import captaincyExample from "@/test/fixtures/strategy_detail_captaincy.json";
import chipsExample from "@/test/fixtures/strategy_detail_chips.json";
import differentialStrategyExample from "@/test/fixtures/strategy_detail_differentials.json";
import swingsExample from "@/test/fixtures/strategy_detail_fixture_swings.json";
import needsLeagueExample from "@/test/fixtures/strategy_detail_minileague.json";
import leagueStrategyExample from "@/test/fixtures/strategy_detail_minileague_league_9001.json";
import templateExample from "@/test/fixtures/strategy_detail_template.json";
import { apiError, mockApi } from "@/test/render";
import healthExample from "./__fixtures__/health.json";
import meExample from "./__fixtures__/me.json";
import {
  ApiError,
  apiGet,
  getHealth,
  UnreachableError,
  type DifferentialsResponse,
  type HealthResponse,
  type LeagueOverviewResponse,
  type LeaguesResponse,
  type MeResponse,
  type PlayerLeagueView,
  type PlayerResponse,
  type CaptaincyFacts,
  type ChipsFacts,
  type DifferentialsFacts,
  type FixtureSwingsFacts,
  type MiniLeagueFacts,
  type NeedsDataFacts,
  type ReportResponse,
  type RivalSquadResponse,
  type StrategyDetailResponse,
  type StrategyListResponse,
  type TemplateFacts,
} from "./api";

/** JSON imports widen string unions to string, so the contract is compared with its unions widened. */
type Widened<T> = T extends string
  ? string
  : T extends readonly (infer Item)[]
    ? Widened<Item>[]
    : T extends object
      ? { [Key in keyof T]: Widened<T[Key]> }
      : T;

const caught = (promise: Promise<unknown>) => promise.then(() => undefined, (error: unknown) => error);

describe("the api.md examples", () => {
  it("match the TypeScript contract", () => {
    // Checked by `tsc --noEmit`, which the lint script runs.
    expectTypeOf(healthExample).toExtend<Widened<HealthResponse>>();
    expectTypeOf(meExample).toExtend<Widened<MeResponse>>();
    expectTypeOf(reportExample).toExtend<Widened<ReportResponse>>();
    expectTypeOf(leaguesExample).toExtend<Widened<LeaguesResponse>>();
    expectTypeOf(overviewExample).toExtend<Widened<LeagueOverviewResponse>>();
    expectTypeOf(differentialsExample).toExtend<Widened<DifferentialsResponse>>();
    expectTypeOf(squadExample).toExtend<Widened<RivalSquadResponse>>();
    expectTypeOf(playerExample).toExtend<Widened<PlayerResponse>>();
    expectTypeOf(playerLeaguesExample.leagues).toExtend<Widened<PlayerLeagueView[]>>();
    expectTypeOf(strategiesExample).toExtend<Widened<StrategyListResponse>>();
  });

  it("match it for each strategy's own facts", () => {
    type Detail<Facts> = Widened<Omit<StrategyDetailResponse, "facts"> & { facts: Facts }>;
    expectTypeOf(templateExample).toExtend<Detail<TemplateFacts>>();
    expectTypeOf(differentialStrategyExample).toExtend<Detail<DifferentialsFacts>>();
    expectTypeOf(swingsExample).toExtend<Detail<FixtureSwingsFacts>>();
    expectTypeOf(captaincyExample).toExtend<Detail<CaptaincyFacts>>();
    expectTypeOf(chipsExample).toExtend<Detail<ChipsFacts>>();
    expectTypeOf(leagueStrategyExample).toExtend<Detail<MiniLeagueFacts>>();
    expectTypeOf(needsLeagueExample).toExtend<Detail<NeedsDataFacts>>();
  });

  it("use only the values the contract names", () => {
    expect(["complete", "partial", "stale"]).toContain(healthExample.status);
    expect(["ok", "down"]).toEqual(expect.arrayContaining([healthExample.db, healthExample.redis, healthExample.upstream]));
    expect(["configured", "missing"]).toContain(healthExample.claude);
    expect(Object.keys(healthExample.refresh)).toEqual(["reference", "entry", "league"]);
    expect(meExample.picks.map((pick) => pick.squad_slot)).toEqual(Array.from({ length: 15 }, (_, i) => i + 1));
  });

  it("are the backend's own fixture, unchanged", () => {
    const backend = readFileSync("../backend/tests/fixtures/api/health.json", "utf8");
    expect(healthExample).toEqual(JSON.parse(backend));
  });

  it.each([
    "report",
    "leagues",
    "league-overview",
    "league-differentials",
    "league-entry-squad",
    "player",
    "player-leagues",
    "strategies",
    "strategy_detail_template",
    "strategy_detail_differentials",
    "strategy_detail_fixture_swings",
    "strategy_detail_captaincy",
    "strategy_detail_chips",
    "strategy_detail_minileague",
    "strategy_detail_minileague_league_9001",
  ])("copy the served %s byte for byte", (name) => {
    const copy = readFileSync(`src/test/fixtures/${name}.json`);
    expect(copy.equals(readFileSync(`../backend/tests/fixtures/api/${name}.json`))).toBe(true);
  });
});

describe("apiGet", () => {
  it("returns the body of a 200", async () => {
    const fetchMock = mockApi({ "/me": { body: meExample } });
    await expect(apiGet<MeResponse>("/me")).resolves.toEqual(meExample);
    expect(String(fetchMock.mock.calls[0]?.[0])).toBe("http://localhost:8000/api/v1/me");
  });

  it("turns the error body into an ApiError with its code, details and Retry-After", async () => {
    mockApi({
      "/report": { status: 503, body: apiError("data_not_ready", { what: "report" }), headers: { "Retry-After": "10" } },
    });
    const error = await caught(apiGet("/report"));
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 503, code: "data_not_ready", details: { what: "report" }, retryAfter: 10 });
  });

  it("reports a backend that does not answer as unreachable", async () => {
    mockApi({});
    expect(await caught(apiGet("/report"))).toBeInstanceOf(UnreachableError);
  });

  it("does not pass off a non-2xx reply without the error body as an API error", async () => {
    mockApi({ "/report": { status: 502, body: "Bad gateway" } });
    const error = await caught(apiGet("/report"));
    expect(error).toBeInstanceOf(Error);
    expect(error).not.toBeInstanceOf(ApiError);
  });
});

describe("getHealth", () => {
  it("reads the health body out of a 503 when the database is down", async () => {
    const body = { ...healthExample, status: "partial", db: "down", degraded: ["db"], gameweek: null, refresh: null };
    mockApi({ "/health": { status: 503, body } });
    await expect(getHealth()).resolves.toEqual(body);
  });

  it("still throws the error body of a failing health check", async () => {
    mockApi({ "/health": { status: 500, body: apiError("internal_error") } });
    expect(await caught(getHealth())).toMatchObject({ code: "internal_error" });
  });
});
