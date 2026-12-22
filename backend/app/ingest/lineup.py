"""The lineup a manager set at the deadline, from the picks FPL shows after the gameweek."""

from collections.abc import Mapping

from app.fpl_client import EntryPicksResponse, Pick
from app.ingest.runs import RunFailed
from app.models import ChipName, Position

STARTERS = 11  # slots 1 to 11 start, 12 to 15 are the bench
SLOTS = list(range(1, 16))
HIGHEST_MULTIPLIER = 3  # a triple captain


def deadline_lineup(response: EntryPicksResponse, positions: Mapping[int, Position]) -> list[Pick]:
    """The picks with FPL's automatic substitutions undone, in the order FPL sent them.

    `positions` holds the playing position of every pick, by element id.
    Raises `RunFailed` when the picks are not one squad, or the substitutions contradict them.
    """
    sent = {pick.element: pick.position for pick in response.picks}
    if sorted(sent.values()) != SLOTS or not all(
        0 <= pick.multiplier <= HIGHEST_MULTIPLIER for pick in response.picks
    ):
        raise RunFailed("the picks are not a squad of 15 players in 15 slots")
    slots = dict(sent)
    substituted: set[int] = set()
    for substitution in response.automatic_subs:
        pair = {substitution.element_in, substitution.element_out}
        if not pair <= sent.keys() or pair & substituted:
            raise _mismatch()
        came_in, went_out = sent[substitution.element_in], sent[substitution.element_out]
        if not came_in <= STARTERS < went_out:
            raise _mismatch()
        slots[substitution.element_in], slots[substitution.element_out] = went_out, came_in
        substituted |= pair

    # FPL numbers the starters by playing position, and again after a substitution.
    starters = sorted(
        (element for element in slots if slots[element] <= STARTERS), key=slots.__getitem__
    )
    starters.sort(key=positions.__getitem__)  # stable
    slots.update({element: slot for slot, element in enumerate(starters, start=1)})

    captains = [pick.element for pick in response.picks if pick.is_captain]
    vice_captains = [pick.element for pick in response.picks if pick.is_vice_captain]
    if len(captains) != 1 or len(vice_captains) != 1 or captains == vice_captains:
        raise _mismatch()
    if slots[captains[0]] > STARTERS:
        raise _mismatch()

    return [
        pick.model_copy(
            update={
                "position": slots[pick.element],
                "multiplier": _multiplier(pick, slots[pick.element], response.active_chip),
            }
        )
        for pick in response.picks
    ]


def _multiplier(pick: Pick, slot: int, chip: str | None) -> int:
    """What FPL gives a pick at the deadline, before it knows who played."""
    if pick.is_captain:
        return 3 if chip == ChipName.triple_captain else 2
    return 1 if slot <= STARTERS or chip == ChipName.bboost else 0


def _mismatch() -> RunFailed:
    return RunFailed("automatic substitutions do not match the picks")
