"""Fetching FPL data into the database: one module per flow, and what each refuses to start."""


class GameweekNotLive(Exception):
    """The gameweek's deadline has not passed, or with `gw` None no deadline has this season."""

    def __init__(self, gw: int | None) -> None:
        super().__init__(
            "no deadline has passed yet this season" if gw is None else f"gameweek {gw} is not live"
        )
        self.gw = gw


class RunInProgress(Exception):
    """A run for the same kind, target and gameweek has not finished."""
