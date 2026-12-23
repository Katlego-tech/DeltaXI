/**
 * The REST contract, written by hand from the API design (no generator: the frontend is built
 * before the routes exist). Drift is caught by checking the shared examples in __fixtures__.
 */

export type ISODateTime = string;           // UTC, ends with Z
export type DecimalString = string;         // JSON string with the fixed dp of its source, never a number
export type Status = "complete" | "partial" | "stale";

export interface Envelope {
  gameweek: number | null;           // see the table above; null only on /health when G = 0
  status: Status;                    // §3.4
  partial: PartialInfo | null;       // non-null whenever any league data behind the payload is partial
  stale: StaleInfo | null;           // non-null whenever the payload is stale
}
// Plus exactly one of:  generated_at: ISODateTime  (facts, squad, strategies, health)
//                       computed_at:  ISODateTime  (league metrics, differentials)

export interface StaleInfo {
  reason: "upstream_down" | "refresh_failed" | "awaiting_ingest" | "refresh_overdue";
  since: ISODateTime;        // finished_at of the oldest last-good run behind the payload (its "data as of")
  age_seconds: number;       // now minus since, integer, at request time
  last_error: string | null; // IngestionRun.error of the failed run, null for upstream_down with no run row, for awaiting_ingest and for refresh_overdue
}
export interface PartialLeague {
  league_id: number;
  n_entries: number;            // LeagueMetrics.n_entries
  expected_entries: number;     // LeagueMetrics.expected_entries
  missing_entry_ids: number[];  // LeagueMetrics.missing_entry_ids, ascending
  missing_count: number;        // length of missing_entry_ids
}
export interface PartialInfo { leagues: PartialLeague[] }   // one item per partial league behind the payload

export type NarrativeState = "ok" | "carried" | "generating" | "absent";
export type NarrativeReason = "no_key" | "api_error" | "refused" | "rejected_grounding" | "ceiling_reached" | "not_requested";
export interface NarrativeSentence {
  text: string;
  kind: "specific" | "general";
  fact_refs: string[];            // absolute JSON Pointers (§3.8). General sentences carry []; specific ones at least one
}
export interface NarrativeCommon {
  state: NarrativeState;
  reason: NarrativeReason | null;                  // non-null only when state is "absent"
  generated_at: ISODateTime | null;                // when the text was written (carried: when the carry was validated)
  model: string | null;                            // e.g. "claude-opus-5-5"; null when no text
  carried_from_generated_at: ISODateTime | null;   // non-null only when state is "carried"
  poll_after_seconds: number | null;               // non-null only when state is "generating"
}
export interface ReportNarrative extends NarrativeCommon { sentences: NarrativeSentence[] | null }
export interface StrategyNarrative extends NarrativeCommon {
  explanation: NarrativeSentence[] | null;         // the strategy in general terms
  application: NarrativeSentence[] | null;        // what it means for my squad, from the facts
}

export type Position = "GKP" | "DEF" | "MID" | "FWD";
export type PlayerStatus = "a" | "d" | "i" | "s" | "u" | "n";
export type ChipName = "wildcard" | "freehit" | "bboost" | "3xc";
export type LeagueEligibility = "eligible" | "skipped_public" | "skipped_size";
export type RunStatus = "pending" | "running" | "complete" | "partial" | "failed";
export type StrategyId = "template" | "differentials" | "fixture_swings" | "captaincy" | "chips" | "minileague";

// report.md §3.1, verbatim. Pydantic: SquadFacts, PlayerFacts, HoldingFacts, FixtureFact, Flag, FactsSource.
export type FlagKind = "injured" | "suspended" | "unavailable" | "doubtful" | "blank" | "tough_run";
export interface FixtureFact {
  fixture_id: number; gameweek: number;
  kickoff_time: ISODateTime | null;
  opponent_team_id: number; opponent_short_name: string;
  venue: "H" | "A";
  fdr: number;                          // 1-5, this player's team
}
export interface Flag {
  kind: FlagKind; element_id: number;
  reason: string;                       // code-templated sentence, never free text
  fact_refs: string[];                  // JSON Pointers relative to SquadFacts (§3.8)
}
export interface FactsSource {                 // excluded from facts_hash
  bootstrap_fetched_at: ISODateTime; fixtures_fetched_at: ISODateTime; picks_fetched_at: ISODateTime;
}
export interface PlayerFacts {
  element_id: number; web_name: string; first_name: string; second_name: string;
  team_id: number; team_short_name: string; team_name: string; position: Position;
  squad_slot: number;                   // 1-15, 12-15 bench
  multiplier: number;                   // 0-3
  is_captain: boolean; is_vice_captain: boolean;
  form: DecimalString;                  // 1 dp
  selected_by_percent: DecimalString;   // 1 dp
  ep_next: DecimalString | null;        // 1 dp, FPL's figure
  status: PlayerStatus;
  chance_of_playing_next_round: number | null;   // null = FPL published no news, never 100
  news: string;                         // verbatim, may be empty
  news_added: ISODateTime | null;
  now_cost: number;                     // tenths of £m
  cost_change_event: number;            // tenths of £m, may be negative
  transfers_in_event: number; transfers_out_event: number;
  net_transfers_event: number;          // in minus out
  fixtures: FixtureFact[];              // G+1..G+5, 0 to n items
  fixture_counts: Record<string, number>;   // key = gameweek as string
  next3_avg_fdr: DecimalString | null;  // 2 dp
  next5_avg_fdr: DecimalString | null;  // 2 dp
  prev5_avg_fdr: DecimalString | null;  // 2 dp
}
// report.md §3.5 (added 2026-12-21). What I paid for one of my 15 players and what he would sell for.
export type PurchaseSource = "transfer" | "season_start" | "unknown";
export interface HoldingFacts {
  element_id: number;
  purchase_source: PurchaseSource;      // transfer = FPL's element_in_cost; season_start = held since my first squad (gameweek 1);
                                        // unknown = first squad entered after gameweek 1, FPL publishes no price
  purchase_gameweek: number;            // the gameweek the purchase was made for
  purchase_cost: number | null;         // tenths of £m; null exactly when purchase_source is "unknown"
  sell_cost: number | null;             // tenths of £m; computed by DeltaXI from FPL's sell-on rule, never FPL's figure; null with purchase_cost
}
export interface SquadFacts {
  manager_id: number;
  gameweek: number;                     // G+1, the report gameweek
  squad_as_of_gameweek: number;         // G
  squad_from_gameweek: number;          // S: G, or the gameweek before a Free Hit played in G
  bank: number;                         // tenths of £m
  squad_value: number;                  // tenths of £m
  overall_rank: number | null;
  chips_available: ChipName[];
  players: Record<string, PlayerFacts>; // key = element id as a string
  holdings: Record<string, HoldingFacts>;   // same 15 keys as players; the current price is players[id].now_cost
  flags: Flag[];
  source: FactsSource;
}

// metrics.md §3.1, verbatim. Pydantic: LeagueAssetMetric, DifferentialRow.
export interface LeagueAssetMetric {
  element_id: number;
  owners_count: number;
  ml_own_pct: DecimalString;            // 2 dp, 0.00-100.00
  sum_multiplier: number;
  ml_eo_pct: DecimalString;             // 2 dp, may exceed 100.00
  my_multiplier: number;                // 0-3
  net_exposure_pp: DecimalString;       // 2 dp, signed
}
export interface DifferentialRow { element_id: number; my_multiplier: number; rival_multiplier: number; delta: number }   // delta is an integer, never 0

// narrative.md §6.3, the counts object computed from SquadFacts. Pydantic: ReportCounts.
export interface ReportCounts {
  players: number; starters: number; bench: number;
  players_by_position: Record<Position, number>;
  flags_total: number;
  flags_by_kind: Record<FlagKind, number>;      // all six kinds, zeros included
  windows: { short: number; long: number };    // short 3 = next-3, long 5 = next-5
}

// Pydantic: LeagueRef. Used in /me, /leagues, strategy responses, league endpoints.
export interface LeagueRef {
  league_id: number;                 // MiniLeague.id
  name: string;                      // MiniLeague.name
  eligibility: LeagueEligibility;    // MiniLeague.eligibility
  size: number;                      // MiniLeague.size (rank_count from entry/{id}/)
  size_cap: number;                  // the cap in effect now (DELTAXI_LEAGUE_SIZE_CAP, default 100)
  skip_reason: string | null;        // null when eligible; otherwise the SPEC wording
  analysed: boolean;                 // eligible and metrics exist for the gameweek the response serves (the league screens work)
}
// skip_reason: "skipped — public league" (skipped_public)
//              "skipped — {size} entries exceeds the cap of {size_cap}" (skipped_size)

// Pydantic: LeaguesSummary. The compact summary in /me, /strategies and the mini-league strategy detail.
export interface LeaguesSummary {
  size_cap: number;
  eligible_count: number;
  skipped_public_count: number;
  skipped_size_count: number;
  leagues: LeagueRef[];              // order: eligible, skipped_size, skipped_public; then league_id ascending
}

// Pydantic: SquadPick. One of my 15 picks, identity and line-up (names as PlayerFacts).
export interface SquadPick {
  element_id: number; web_name: string; first_name: string; second_name: string;
  team_id: number; team_short_name: string; team_name: string; position: Position;
  squad_slot: number;                // 1-15, 12-15 bench
  multiplier: number;                // 0-3
  is_captain: boolean; is_vice_captain: boolean;
  now_cost: number;                  // tenths of £m
  status: PlayerStatus;
  chance_of_playing_next_round: number | null;
  news: string;
}

export interface RefreshInfo {
  last_success_at: ISODateTime | null;  // finished_at of the newest run of this kind with status complete
  last_run_status: RunStatus | null;    // status of the newest run of this kind, any outcome
  last_run_at: ISODateTime | null;      // its finished_at (started_at while it is still running)
  last_error: string | null;            // its IngestionRun.error
}
export interface HealthResponse extends Envelope {
  generated_at: ISODateTime;
  db: "ok" | "down";
  redis: "ok" | "down";
  claude: "configured" | "missing";
  upstream: "ok" | "down";
  degraded: ("db" | "redis")[];         // the dependencies that are down; [] when both are ok
  refresh: { reference: RefreshInfo; entry: RefreshInfo; league: RefreshInfo } | null;  // null when db is down
}

export interface MeEntry {
  manager_id: number;                // Manager.id, DELTAXI_ENTRY_ID
  entry_name: string;                // Manager.entry_name
  player_name: string;               // Manager.player_name
  points: number;                    // ManagerGameweek.points  (G)
  total_points: number;              // ManagerGameweek.total_points
  rank: number | null;               // ManagerGameweek.rank
  overall_rank: number | null;       // ManagerGameweek.overall_rank
  bank: number;                      // ManagerGameweek.bank, tenths of £m
  squad_value: number;               // ManagerGameweek.value, tenths of £m (the name SquadFacts uses)
  event_transfers: number;           // ManagerGameweek.event_transfers
  event_transfers_cost: number;      // ManagerGameweek.event_transfers_cost
  points_on_bench: number;           // ManagerGameweek.points_on_bench
  active_chip: ChipName | null;      // ManagerGameweek.active_chip (G)
}
export interface ChipPlayOut { name: ChipName; gameweek: number; played_at: ISODateTime }   // ChipPlay
export interface MeResponse extends Envelope {
  generated_at: ISODateTime;
  gameweek: number;                  // G
  squad_as_of_gameweek: number;      // G
  next_gameweek: number | null;      // G+1; null when G = 38
  next_deadline_time: ISODateTime | null;   // Gameweek.deadline_time of G+1
  entry: MeEntry;
  picks: SquadPick[];                // exactly 15, ascending squad_slot
  chips_available: ChipName[];       // for G+1, order wildcard, freehit, bboost, 3xc (report.md §3.3); [] when G = 38
  chips_played: ChipPlayOut[];       // ChipPlay rows, ascending gameweek
  leagues: LeaguesSummary;
}

export interface ReportResponse extends Envelope {
  generated_at: ISODateTime;          // Report.generated_at: when the facts were built
  gameweek: number;                   // SquadFacts.gameweek
  squad_as_of_gameweek: number;       // SquadFacts.squad_as_of_gameweek
  squad_from_gameweek: number;        // SquadFacts.squad_from_gameweek
  facts_hash: string;                 // Report.facts_hash, sha256 hex (report.md §6.4)
  facts: SquadFacts;                  // §4, report.md §3.1 verbatim
  counts: ReportCounts;               // narrative.md §6.3, copied verbatim, so every /counts/... ref resolves here
  narrative: ReportNarrative;         // §3.7
}

export interface LeagueRun {
  run_id: string;                     // IngestionRun.id
  status: RunStatus;
  gameweek: number | null;
  started_at: ISODateTime;
  finished_at: ISODateTime | null;
  failed_entry_ids: number[];         // IngestionRun.failed_entry_ids (non-empty for a partial run)
  error: string | null;
}
export interface LeagueItem extends LeagueRef {
  league_type: string;                // MiniLeague.league_type, FPL's raw value
  ingested_gameweek: number | null;   // newest gameweek with a complete or partial league run and stored standings; null if none
  metrics_status: "complete" | "partial" | null;   // LeagueMetrics.status for G; null when not analysed
  n_entries: number | null;           // LeagueMetrics.n_entries
  expected_entries: number | null;    // LeagueMetrics.expected_entries
  my_rank: number | null;             // LeagueEntry.rank of me at G
  my_total: number | null;            // LeagueEntry.total of me at G
  last_run: LeagueRun | null;         // the newest league IngestionRun for this league, any status
}
export interface LeaguesResponse extends Envelope {
  generated_at: ISODateTime;          // entry run finished_at
  gameweek: number;                   // G
  size_cap: number;
  leagues: LeagueItem[];              // order: eligible, skipped_size, skipped_public; then league_id ascending
}

/** The player fields the API joins onto every league row. */
export interface PlayerLabel { web_name: string; team_short_name: string; position: Position }
export interface LeagueAssetOut extends LeagueAssetMetric, PlayerLabel {
  in_my_squad: boolean;               // in my 15 picks for this gameweek (a benched asset is true with my_multiplier 0)
  my_squad_slot: number | null;       // my slot 1-15, null when not owned
}
export interface LeagueOverviewResponse extends Envelope {
  computed_at: ISODateTime;           // LeagueMetrics.computed_at
  gameweek: number;                   // LeagueMetrics.gameweek
  league: LeagueRef;
  n_entries: number;                  // LeagueMetrics.n_entries
  expected_entries: number;           // LeagueMetrics.expected_entries
  missing_entry_ids: number[];        // LeagueMetrics.missing_entry_ids
  assets: LeagueAssetOut[];           // every asset, metrics.md §5.6 order
  rank_threat: LeagueAssetOut[];      // net exposure below zero, metrics.md §5.7 order
}

export interface EntryRef {
  manager_id: number;
  entry_name: string;                 // Manager.entry_name
  player_name: string;                // Manager.player_name
  rank: number;                       // LeagueEntry.rank
  total: number;                      // LeagueEntry.total
}
export interface DifferentialRowOut extends DifferentialRow, PlayerLabel {}
export interface DifferentialsResponse extends Envelope {
  computed_at: ISODateTime;           // now (computed per request)
  standings_as_of: ISODateTime;       // finished_at of the league run that stored the standings and picks
  gameweek: number;
  league: LeagueRef;
  rival_manager_id: number;
  compared_against: "leader" | "second";   // "second" only when I am the leader
  rival: EntryRef;
  me: EntryRef;
  rows: DifferentialRowOut[];         // metrics.md §5.8 order; [] when every multiplier is equal
}

export interface ComparedEntry extends EntryRef { active_chip: ChipName | null }   // ManagerGameweek.active_chip for the gameweek
export interface ComparedPick extends PlayerLabel {
  element_id: number;
  squad_slot: number;                 // 1-11 XI, 12-15 bench
  multiplier: number;                 // GameweekPick.multiplier as FPL returned it at the deadline
  is_captain: boolean; is_vice_captain: boolean;
  shared: boolean;                    // the other manager also has this element anywhere in their 15
}
export interface RivalSquadResponse extends Envelope {
  generated_at: ISODateTime;          // finished_at of the league run that stored the rival's picks
  gameweek: number;
  league: LeagueRef;
  rival: ComparedEntry;
  me: ComparedEntry;
  rival_picks: ComparedPick[];        // 15, ascending squad_slot
  my_picks: ComparedPick[];           // 15, ascending squad_slot
  shared_element_ids: number[];       // ascending; the elements in both squads
}

/** What FPL says about any player, in my squad or not: the fields of `PlayerFacts` that need no squad. */
export type PlayerProfile = Omit<
  PlayerFacts,
  | "squad_slot" | "multiplier" | "is_captain" | "is_vice_captain"
  | "fixtures" | "fixture_counts" | "next3_avg_fdr" | "next5_avg_fdr" | "prev5_avg_fdr"
>;
export interface LeagueOwner extends EntryRef {
  multiplier: number; squad_slot: number; is_captain: boolean; is_vice_captain: boolean;   // GameweekPick
  is_me: boolean;
}
export interface PlayerLeagueView {
  league: LeagueRef;                  // eligible leagues with metrics only; order league_id ascending
  gameweek: number;                   // G
  computed_at: ISODateTime;           // LeagueMetrics.computed_at
  metrics_status: "complete" | "partial";
  n_entries: number; expected_entries: number; missing_entry_ids: number[];
  asset: LeagueAssetMetric | null;    // null when no entry holds the player
  owners: LeagueOwner[];              // order: multiplier desc, rank asc, manager_id asc; [] when asset is null
}
export interface PlayerResponse extends Envelope {
  generated_at: ISODateTime;          // PlayerGameweekSnapshot.captured_at
  gameweek: number;                   // snapshot gameweek
  squad_as_of_gameweek: number;       // G, or the last ingested squad's gameweek while the new one is awaited
  squad_from_gameweek: number;        // S, the gameweek in_my_squad and squad_facts are about
  player: PlayerProfile;
  in_my_squad: boolean;
  squad_facts: PlayerFacts | null;    // null when not in my squad, and also when no stored report has them
  leagues: PlayerLeagueView[];
}

// strategies.md §6.1 and §5, as api.md §5.4 gives them. Pydantic: Verdict and the facts models of app/strategies.
export type VerdictOutcome = "on_track" | "consider_action" | "not_applicable" | "needs_league_data";
export interface Verdict {
  strategy_id: StrategyId;
  outcome: VerdictOutcome;
  summary: string;                    // built by code from the facts, no model
  fact_refs: string[];                // relative to the strategy's facts (§3.8)
}
export interface StrategyListItem {
  strategy_id: StrategyId;
  title: string;
  league_id: number | null;           // minileague only
  league_name: string | null;
  href: string;                       // the API's detail URL, not an address of this site
  available: boolean;                 // false when no result was stored for it
  unavailable_reason: string | null;  // set when available is false; the item then has verdict null
  status: Status;
  partial: PartialInfo | null;
  verdict: Verdict | null;
  facts_hash: string | null;
  generated_at: ISODateTime | null;
}
export interface StrategyListResponse extends Envelope {
  generated_at: ISODateTime;          // the oldest item generated_at
  gameweek: number;                   // G+1
  squad_as_of_gameweek: number;       // G
  squad_from_gameweek: number;        // S
  leagues: LeaguesSummary;
  strategies: StrategyListItem[];     // registry order; minileague: one per ingested league, or one without a league
}

interface FactsOf<Id extends StrategyId> {
  strategy_id: Id;
  gameweek: number;
  squad_as_of_gameweek: number;
  squad_from_gameweek: number;
}
type LeagueStatus = "complete" | "partial";

export interface TemplatePlayer extends PlayerLabel {
  element_id: number;
  selected_by_percent: DecimalString;
  status: PlayerStatus;
  squad_slot: number | null;          // null when I lack them
}
export interface TemplateLeaguePlayer { element_id: number; web_name: string; team_short_name: string; ml_own_pct: DecimalString; status: PlayerStatus }
/** The rivals of a league who played Free Hit in the last gameweek, by the squad that is counted. */
export interface RivalFreeHits {
  chip: "freehit"; gameweek: number;
  earlier_squads: number;             // the squad FPL has given back
  free_hit_squads: number;            // the Free Hit squad: the earlier one is not stored
}
export interface TemplateLeagueFacts {
  league_id: number; league_status: LeagueStatus;
  n_entries: number; expected_entries: number;
  threshold: DecimalString;
  pool_size: number; owned_count: number; lacking_count: number;
  lacking: TemplateLeaguePlayer[];
  rival_free_hits: RivalFreeHits | null;
}
export interface TemplateFacts extends FactsOf<"template"> {
  threshold: DecimalString;
  pool_size: number; owned_count: number; lacking_count: number;
  owned: TemplatePlayer[]; lacking: TemplatePlayer[];
  leagues: TemplateLeagueFacts[];
}

export type DifferentialFlag = "not_expected_to_play" | "tough_run";
export interface DifferentialPlayer extends PlayerLabel {
  element_id: number; squad_slot: number;
  selected_by_percent: DecimalString; form: DecimalString; ep_next: DecimalString | null;
  status: PlayerStatus;
  fixtures: FixtureFact[];
  next3_avg_fdr: DecimalString | null; next5_avg_fdr: DecimalString | null;
  flags: DifferentialFlag[];
}
export interface DifferentialsFacts extends FactsOf<"differentials"> {
  threshold: DecimalString; tough_run_threshold: DecimalString;
  count: number; next_window_gameweeks: number;
  players: DifferentialPlayer[];
}

export interface TeamSwing {
  team_id: number; team_short_name: string;
  prev5_avg_fdr: DecimalString; next5_avg_fdr: DecimalString;
  delta: DecimalString;               // signed: negative is easier
  direction: "easier" | "harder";
}
export interface SwingPlayer { element_id: number; web_name: string; team_short_name: string; squad_slot: number; delta: DecimalString }
export interface FixtureSwingsFacts extends FactsOf<"fixture_swings"> {
  threshold: DecimalString; teams_evaluated: number;
  next_window_gameweeks: number; prev_window_gameweeks: number;
  swings_count: number; swings: TeamSwing[];
  right_side: SwingPlayer[]; wrong_side: SwingPlayer[];
}

export interface CaptainLeagueEO { league_id: number; league_status: LeagueStatus; ml_own_pct: DecimalString; ml_eo_pct: DecimalString }
export type OwnershipTier = "template" | "differential" | "other";
export interface CaptainOption extends PlayerLabel {
  rank: number; element_id: number; squad_slot: number;
  ep_next: DecimalString | null; form: DecimalString;
  g1_fixture_count: number; g1_avg_fdr: DecimalString;
  selected_by_percent: DecimalString; ownership_tier: OwnershipTier;
  status: PlayerStatus; chance_of_playing_next_round: number | null;
  is_captain: boolean; is_vice_captain: boolean;
  leagues: CaptainLeagueEO[];         // league_id ascending; [] without league data
}
export interface CurrentCaptain {
  element_id: number; web_name: string;
  rank: number | null;                // null when not an option
  eligible: boolean;
  ineligible_reason: "bench" | "status_i" | "status_s" | "status_u" | "status_n" | "blank" | null;
  ep_next: DecimalString | null; selected_by_percent: DecimalString;
}
export interface CaptaincyFacts extends FactsOf<"captaincy"> {
  ownership_basis: "selected_by_percent";
  options_count: number; options: CaptainOption[];
  captain: CurrentCaptain;
  leagues: { league_id: number; rival_free_hits: RivalFreeHits | null }[];   // of every option
}

export interface ChipAvailable {
  name: ChipName;
  window_start_gameweek: number; window_stop_gameweek: number;
  gameweeks_left: number; expires_this_gameweek: boolean;
}
export interface SpecialGameweek {
  gameweek: number; kind: "blank" | "double";
  team_short_names: string[]; squad_player_ids: number[]; squad_player_count: number;
}
export interface ChipsFacts extends FactsOf<"chips"> {
  chips_count: number; chips_available: ChipAvailable[];
  scan_through_gameweek: number | null;   // null when no chip is left
  special_gameweeks: SpecialGameweek[];
  unscheduled_fixture_count: number;
}

export interface ThreatRow { element_id: number; web_name: string; ml_own_pct: DecimalString; ml_eo_pct: DecimalString; net_exposure_pp: DecimalString; my_multiplier: number }
export interface DiffRow { element_id: number; web_name: string; my_multiplier: number; rival_multiplier: number }
export interface MiniLeagueFacts extends FactsOf<"minileague"> {
  league_id: number;
  league_status: LeagueStatus | null; n_entries: number | null; expected_entries: number | null;   // null without metrics
  my_manager_id: number; my_rank: number; my_total: number;
  leader_manager_id: number; leader_total: number;
  i_am_leader: boolean; gap: number;
  lead_over_second: number | null;    // null unless I lead somebody
  gameweeks_remaining: number;
  points_per_gw_needed: DecimalString; chase_threshold: DecimalString;
  compared_against: "leader" | "second" | null;   // null when I am the only entry
  rank_threats: ThreatRow[]; differentials_vs_leader: DiffRow[];
  rival_free_hits: RivalFreeHits | null;
}
export interface NeedsDataFacts extends FactsOf<"minileague"> { missing: "league"[] }

/** For `minileague`, `verdict.outcome` "needs_league_data" means `NeedsDataFacts`. */
export type StrategyFacts =
  | TemplateFacts | DifferentialsFacts | FixtureSwingsFacts | CaptaincyFacts | ChipsFacts | MiniLeagueFacts | NeedsDataFacts;

export interface StrategyDetailResponse extends Envelope {
  generated_at: ISODateTime;          // StrategyResult.generated_at
  gameweek: number;                   // G+1
  squad_as_of_gameweek: number;       // G
  squad_from_gameweek: number;        // S
  strategy_id: StrategyId;
  title: string;
  league: LeagueRef | null;           // minileague only
  facts_hash: string;
  squad_facts_hash: string;           // of the report row squad_facts comes from
  facts: StrategyFacts;
  verdict: Verdict;
  narrative: StrategyNarrative;
  squad_facts: SquadFacts;            // so /squad/... pointers resolve here (§3.8)
  leagues: LeaguesSummary | null;     // non-null only for minileague
}

/** The codes this version knows. The contract types `code` as a string, so others may arrive. */
export type ErrorCode =
  | "not_found"
  | "method_not_allowed"
  | "validation_error"
  | "no_squad_yet"
  | "season_complete"
  | "no_report"
  | "strategy_not_found"
  | "league_not_found"
  | "league_skipped"
  | "no_league_data"
  | "my_picks_missing"
  | "entry_not_in_league"
  | "player_not_found"
  | "comparison_target_missing_picks"
  | "no_comparison_target"
  | "data_not_ready"
  | "data_incomplete"
  | "db_unavailable"
  | "internal_error";

export interface ErrorResponse {
  error: { code: string; message: string; details: Record<string, unknown> };
}

/** A non-2xx reply with the API's error body. Screens switch on `code`; `message` is for developers. */
export class ApiError extends Error {
  readonly code: string;
  readonly details: Record<string, unknown>;

  constructor(
    readonly status: number,
    { code, message, details }: ErrorResponse["error"],
    /** Seconds, from the Retry-After header. */
    readonly retryAfter: number | null,
  ) {
    super(message);
    this.name = "ApiError";
    this.code = code;
    this.details = details;
  }
}

/** The backend did not answer at all. */
export class UnreachableError extends Error {
  constructor(options?: ErrorOptions) {
    super(`No answer from ${API_BASE_URL}`, options);
    this.name = "UnreachableError";
  }
}

export const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000";

const TIMEOUT_MS = 10_000;

const isRecord = (value: unknown): value is Record<string, unknown> => typeof value === "object" && value !== null;

const isErrorResponse = (body: unknown): body is ErrorResponse =>
  isRecord(body) && isRecord(body.error) && typeof body.error.code === "string" && isRecord(body.error.details);

async function request(path: string, signal?: AbortSignal) {
  const timeout = AbortSignal.timeout(TIMEOUT_MS);
  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}/api/v1${path}`, {
      signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
    });
  } catch (cause) {
    if (signal?.aborted) throw cause;
    throw new UnreachableError({ cause });
  }
  const body: unknown = await response.json().catch(() => null);
  return { response, body };
}

function failure({ status, headers }: Response, body: unknown) {
  if (!isErrorResponse(body)) return new Error(`Unexpected reply from the API (HTTP ${status})`);
  const retryAfter = Number(headers.get("Retry-After"));
  return new ApiError(status, body.error, retryAfter > 0 ? retryAfter : null);
}

/** GET `/api/v1{path}`. Throws `ApiError`, `UnreachableError`, or a plain `Error` for a malformed reply. */
export async function apiGet<T>(path: string, signal?: AbortSignal): Promise<T> {
  const { response, body } = await request(path, signal);
  if (!response.ok || !isRecord(body)) throw failure(response, body);
  return body as T;
}

/** Health answers 503 with its normal body when the database is down, so that is a result here. */
export async function getHealth(signal?: AbortSignal): Promise<HealthResponse> {
  const { response, body } = await request("/health", signal);
  const isHealth = isRecord(body) && Array.isArray(body.degraded);
  if (!isHealth || !(response.ok || response.status === 503)) throw failure(response, body);
  return body as unknown as HealthResponse;
}

/** `gw` is passed on as it stands in the address: the API judges it. */
const forGameweek = (path: string, gw: string | null) =>
  gw === null ? path : `${path}?gw=${encodeURIComponent(gw)}`;

/** The report for `gw`, or for the next gameweek. */
export const getReport = (gw: string | null, signal?: AbortSignal) =>
  apiGet<ReportResponse>(forGameweek("/report", gw), signal);

/** Every league I am in, the skipped ones included. */
export const getLeagues = (signal?: AbortSignal) => apiGet<LeaguesResponse>("/leagues", signal);

/** What a league owns, for `gw` or for the gameweek under way. */
export const getOverview = (id: string, gw: string | null, signal?: AbortSignal) =>
  apiGet<LeagueOverviewResponse>(forGameweek(`/leagues/${encodeURIComponent(id)}/overview`, gw), signal);

/** Where I differ from the leader, or from second place when I lead. */
export const getDifferentials = (id: string, gw: string | null, signal?: AbortSignal) =>
  apiGet<DifferentialsResponse>(forGameweek(`/leagues/${encodeURIComponent(id)}/differentials`, gw), signal);

/** My squad beside that of another entry of the league. */
export const getRivalSquad = (id: string, entryId: string, gw: string | null, signal?: AbortSignal) =>
  apiGet<RivalSquadResponse>(
    forGameweek(`/leagues/${encodeURIComponent(id)}/entries/${encodeURIComponent(entryId)}/squad`, gw),
    signal,
  );

/** Any player, with my squad's facts about them and who has them in my leagues. */
export const getPlayer = (elementId: string, signal?: AbortSignal) =>
  apiGet<PlayerResponse>(`/players/${encodeURIComponent(elementId)}`, signal);

/** Every strategy applied to my squad. */
export const getStrategies = (signal?: AbortSignal) => apiGet<StrategyListResponse>("/strategies", signal);

/** One strategy, for a league when it is about one. The API judges both. */
export const getStrategy = (id: string, leagueId: string | null, signal?: AbortSignal) =>
  apiGet<StrategyDetailResponse>(
    `/strategies/${encodeURIComponent(id)}${leagueId === null ? "" : `?league_id=${encodeURIComponent(leagueId)}`}`,
    signal,
  );
