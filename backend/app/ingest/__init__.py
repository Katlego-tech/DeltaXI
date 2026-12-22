"""Fetching FPL data into the database: one module per flow, and what each refuses to start."""

# How the error of an entry run starts when FPL has no such entry. The report endpoint reads it.
UNKNOWN_ENTRY_ERROR = "FPL has no entry"


class GameweekNotLive(Exception):
    """The gameweek's deadline has not passed, or with `gw` None no deadline has this season."""

    def __init__(self, gw: int | None) -> None:
        super().__init__(
            "no deadline has passed yet this season" if gw is None else f"gameweek {gw} is not live"
        )
        self.gw = gw


class StandingsNotStored(Exception):
    """FPL's standings have no gameweek, so those of an earlier one exist only where stored."""

    def __init__(self, gw: int, league_id: int | None = None) -> None:
        where = "" if league_id is None else f"league {league_id}: "
        super().__init__(
            f"{where}no standings stored for GW{gw}; "
            "standings cannot be fetched for a past gameweek"
        )


class RunInProgress(Exception):
    """A run for the same kind, target and gameweek has not finished."""
