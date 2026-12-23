"""The grounding validator: may this Claude output be shown next to these facts?

`validate` is pure: no model call, network, database or clock. It returns every way the output
breaks rules R1 to R9; an empty list means the output may be shown. Each sentence is checked only
against its pool: the facts it cites, less those of players it does not name.
"""

import re
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from functools import cached_property
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, ValidationError

type OutputKind = Literal["report", "strategy"]

# Everyday team names the catalogue does not hold, by short name. Reviewed every season.
TEAM_ALIASES: Mapping[str, str] = {
    "Villa": "AVL",
    "Palace": "CRY",
    "Leeds United": "LEE",
    "Manchester City": "MCI",
    "Manchester United": "MUN",
    "Man United": "MUN",
    "Newcastle United": "NEW",
    "Nottingham Forest": "NFO",
    "Tottenham": "TOT",
    "Tottenham Hotspur": "TOT",
    "Brighton and Hove Albion": "BHA",
    "Coventry": "COV",
    "Ipswich": "IPS",
}

MAX_CHARACTERS = 400
MAX_WORDS = 40
MAX_REFS = 6
MIN_NAME_LETTERS = 4
LAST_STARTING_SLOT = 11


@dataclass(frozen=True)
class GroundingViolation:
    """One broken rule. `sentence_index` is None when the whole output is at fault."""

    rule: str
    sentence_index: int | None
    detail: str


# ------------------------------------------------------------------- the output's shape


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class Sentence(_Strict):
    text: str
    kind: Literal["specific", "general"]
    fact_refs: list[str]


class ReportSummary(_Strict):
    gameweek: int
    sentences: list[Sentence]


class StrategyExplanation(_Strict):
    strategy_id: Literal[
        "template", "differentials", "fixture_swings", "captaincy", "chips", "minileague"
    ]
    explanation: list[Sentence]
    application: list[Sentence]


# ------------------------------------------------------------------- text and names

_MODIFIER_APOSTROPHE = "\u02bc"
_UNIFORM = str.maketrans(
    dict.fromkeys(f"\u2018\u2019{_MODIFIER_APOSTROPHE}`", "'")
    | dict.fromkeys("\u2010\u2011\u2012\u2013\u2014\u2015\u2212", "-")
    # Letters that Unicode does not decompose.
    | {"ø": "o", "đ": "d", "ð": "d", "\u0131": "i", "ł": "l", "ß": "ss", "æ": "ae", "œ": "oe"}
    | {"Ø": "O", "Đ": "D", "Ð": "D", "Ł": "L", "ẞ": "SS", "Æ": "AE", "Œ": "OE"}
    | {"þ": "th", "Þ": "TH"}
)


def _normalise(text: str) -> str:
    """Accents, apostrophes, dashes and spacing made uniform; case kept.

    Characters whose case-folded form is longer are folded here, so that folding the result
    never moves an offset.
    """
    decomposed = unicodedata.normalize("NFKD", text.translate(_UNIFORM))
    bare = "".join(c for c in decomposed if not unicodedata.category(c).startswith("M"))
    uniform = " ".join(bare.translate(_UNIFORM).split())
    return "".join(c if len(c.casefold()) == 1 else c.casefold() for c in uniform)


def _fold(text: str) -> str:
    return _normalise(text).casefold()


@dataclass(frozen=True)
class CataloguePlayer:
    id: int
    web_name: str
    first_name: str
    second_name: str
    team_id: int


@dataclass(frozen=True)
class CatalogueTeam:
    id: int
    name: str
    short_name: str


type _Names = tuple[tuple[str, frozenset[int]], ...]


def _longest_first(pairs: Iterable[tuple[str, int]]) -> _Names:
    names: dict[str, set[int]] = {}
    for name, bearer in pairs:
        if name:
            names.setdefault(name, set()).add(bearer)
    ordered = sorted(names, key=lambda name: (-len(name), name))
    return tuple((name, frozenset(names[name])) for name in ordered)


def _letters(text: str) -> int:
    return sum(c.isalpha() for c in text)


@dataclass(frozen=True)
class Catalogue:
    """Every FPL player and team, so that a name from outside the squad is recognised."""

    players: tuple[CataloguePlayer, ...]
    teams: tuple[CatalogueTeam, ...]

    @cached_property
    def player_names(self) -> _Names:
        first_names = [_fold(player.first_name) for player in self.players]
        pairs: list[tuple[str, int]] = []
        for player, first in zip(self.players, first_names, strict=True):
            full = f"{player.first_name} {player.second_name}"
            pairs += [(_fold(name), player.id) for name in (player.web_name, player.second_name)]
            pairs.append((_fold(full), player.id))
            if _letters(first) >= MIN_NAME_LETTERS and first_names.count(first) == 1:
                pairs.append((first, player.id))
        return _longest_first(pairs)

    @cached_property
    def team_names(self) -> _Names:
        pairs: list[tuple[str, int]] = []
        for team in self.teams:
            name = _fold(team.name)
            words = [word for word in name.split() if _letters(word) >= MIN_NAME_LETTERS]
            aliases = [_fold(a) for a, short in TEAM_ALIASES.items() if short == team.short_name]
            pairs += [(candidate, team.id) for candidate in (name, *words, *aliases)]
        return _longest_first(pairs)

    @cached_property
    def team_short_names(self) -> _Names:
        return _longest_first((_normalise(team.short_name), team.id) for team in self.teams)

    @cached_property
    def web_name_of(self) -> Mapping[int, str]:
        return {player.id: player.web_name for player in self.players}

    @cached_property
    def team_of(self) -> Mapping[int, int]:
        return {player.id: player.team_id for player in self.players}


@dataclass(frozen=True)
class _Mention:
    """A stretch of a sentence that names a player or a team, and who it may be."""

    offset: int
    token: str
    ids: frozenset[int]


def _mask(text: str, start: int, end: int) -> str:
    return text[:start] + "\0" * (end - start) + text[end:]


def _mentions(text: str, names: _Names) -> tuple[list[_Mention], str]:
    """Whole-word occurrences, longest name first, and the text with them masked out."""
    found: list[_Mention] = []
    for name, ids in names:
        if name not in text:
            continue
        for match in re.finditer(rf"(?<!\w){re.escape(name)}(?!\w)", text):
            found.append(_Mention(match.start(), name, ids))
            text = _mask(text, *match.span())
    return sorted(found, key=lambda mention: mention.offset), text


def _team_mentions(text: str, catalogue: Catalogue) -> list[_Mention]:
    """Team names in any case, and short names in capitals only ("NEW", not "new")."""
    names, masked = _mentions(text.casefold(), catalogue.team_names)
    capitals = "".join(m if m == "\0" else c for c, m in zip(text, masked, strict=True))
    short_names, _ = _mentions(capitals, catalogue.team_short_names)
    folded = [_Mention(m.offset, m.token.casefold(), m.ids) for m in short_names]
    return sorted([*names, *folded], key=lambda mention: mention.offset)


# ------------------------------------------------------------------- numbers and gameweeks

_NUMBER_WORDS: Mapping[str, int] = {
    word: value
    for value, word in enumerate(
        (
            "zero",
            "one",
            "two",
            "three",
            "four",
            "five",
            "six",
            "seven",
            "eight",
            "nine",
            "ten",
            "eleven",
            "twelve",
            "thirteen",
            "fourteen",
            "fifteen",
            "sixteen",
            "seventeen",
            "eighteen",
            "nineteen",
            "twenty",
        )
    )
} | {
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
    "hundred": 100,
    "thousand": 1_000,
    "million": 1_000_000,
    "dozen": 12,
}
_UNGROUNDABLE_WORDS = (
    "half",
    "quarter",
    "twice",
    "thrice",
    "first",
    "second",
    "third",
    "fourth",
    "fifth",
    "sixth",
    "seventh",
    "eighth",
    "ninth",
    "tenth",
    "eleventh",
    "twelfth",
    "thirteenth",
    "fourteenth",
    "fifteenth",
    "sixteenth",
    "seventeenth",
    "eighteenth",
    "nineteenth",
    "twentieth",
)

_GAMEWEEK = re.compile(
    rf"(?<!\w)(?:gw|gameweek|game week)\s*([0-9]+|(?:{'|'.join(_NUMBER_WORDS)})\b)", re.IGNORECASE
)
_MONEY = re.compile(r"£[0-9][0-9,]*(\.[0-9]+)?(\s*(m|million|bn|k)\b)?", re.IGNORECASE)
_EXACT_MONEY = re.compile(r"£([0-9]+\.[0-9])m")
_NUMBER = re.compile(
    r"(?<![A-Za-z0-9_.])([0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(\.[0-9]+)?(%|[kKmMbB]\b)?"
)
_DECIMAL_STRING = re.compile(r"[+-]?[0-9]+(\.[0-9]+)?")

type _TokenKind = Literal["number", "money", "invalid"]


@dataclass(frozen=True)
class _Number:
    """A number in a text. `value` is None when its form is never acceptable."""

    offset: int
    token: str
    kind: _TokenKind
    value: Decimal | None


def _money(match: re.Match[str]) -> tuple[_TokenKind, Decimal | None]:
    exact = _EXACT_MONEY.fullmatch(match[0])
    return ("money", Decimal(exact[1].replace(".", ""))) if exact else ("invalid", None)


def _digits(match: re.Match[str]) -> tuple[_TokenKind, Decimal | None]:
    if match[3] not in (None, "%"):
        return "invalid", None
    return "number", Decimal(match[1].replace(",", "") + (match[2] or ""))


def _word(match: re.Match[str]) -> tuple[_TokenKind, Decimal | None]:
    return "number", Decimal(_NUMBER_WORDS[match[0].casefold()])


def _invalid(_: re.Match[str]) -> tuple[_TokenKind, Decimal | None]:
    return "invalid", None


# In the order of rule R6; each step reads the text with the earlier steps' tokens masked.
_NUMBER_STEPS: tuple[
    tuple[re.Pattern[str], Callable[[re.Match[str]], tuple[_TokenKind, Decimal | None]]], ...
] = (
    (re.compile(r"\b[0-9]{1,2}:[0-9]{2}\b"), _invalid),
    (re.compile(r"\b[0-9]{1,2}\s?(am|pm)\b", re.IGNORECASE), _invalid),
    (re.compile(r"\b[0-9]+(st|nd|rd|th)\b", re.IGNORECASE), _invalid),
    (_MONEY, _money),
    (_NUMBER, _digits),
    (re.compile(r"(?<![0-9])\.[0-9]+"), _invalid),
    (re.compile(r"(?:(?![0-9])\d)+"), _invalid),  # only the digits 0-9 can be compared
    (re.compile(rf"\b(?:{'|'.join(_NUMBER_WORDS)})\b", re.IGNORECASE), _word),
    (re.compile(rf"\b(?:{'|'.join(_UNGROUNDABLE_WORDS)})\b", re.IGNORECASE), _invalid),
)


def _numbers(text: str) -> list[_Number]:
    """Every number token of a normalised text, gameweek mentions aside."""
    text = _GAMEWEEK.sub(lambda match: "\0" * len(match[0]), text)
    found: list[_Number] = []
    for pattern, read in _NUMBER_STEPS:
        for match in pattern.finditer(text):
            found.append(_Number(match.start(), match[0].casefold(), *read(match)))
            text = _mask(text, *match.span())
    return sorted(found, key=lambda number: number.offset)


def _gameweeks(text: str) -> list[tuple[int, str, Decimal]]:
    """(offset, token, gameweek) for every gameweek mention."""
    return [
        (
            m.start(),
            m[0].casefold(),
            Decimal(_NUMBER_WORDS.get(m[1].casefold(), m[1])),
        )
        for m in _GAMEWEEK.finditer(text)
    ]


# ------------------------------------------------------------------- pointers and leaves

_TEXT_KEYS = {"news", "reason", "summary"}
_MONEY_KEYS = {"now_cost", "cost_change_event", "bank", "squad_value"}
_TEAM_NAME_KEYS = {"team_short_name", "opponent_short_name", "team_name", "team_short_names"}
_ARRAY_INDEX = re.compile(r"0|[1-9][0-9]*")

type _Path = tuple[str, ...]


@dataclass(frozen=True)
class _Node:
    path: _Path
    value: Any
    key: str  # the object key it sits under; a list item takes its list's key
    owner: int | None  # `element_id` of the nearest enclosing object that has one


@dataclass(frozen=True)
class _Leaf:
    path: _Path
    key: str
    value: Any
    owner: int | None  # the player it is about
    direct: bool  # cited itself, not through a verdict summary


def _is_integer(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _segments(pointer: str) -> _Path | None:
    """The unescaped segments of an RFC 6901 pointer; None when it is malformed."""
    if not pointer.startswith("/") or re.search(r"~(?![01])", pointer):
        return None
    return tuple(s.replace("~1", "/").replace("~0", "~") for s in pointer[1:].split("/"))


def _child(node: _Node, segment: str) -> _Node | None:
    path = (*node.path, segment)
    if segment == "-":
        return None
    if isinstance(node.value, dict) and segment in node.value:
        player_id = node.value.get("element_id")
        owner = player_id if _is_integer(player_id) else node.owner
        return _Node(path, node.value[segment], segment, owner)
    if (
        isinstance(node.value, list)
        and len(segment) <= len(str(len(node.value)))  # int() refuses very long digit runs
        and _ARRAY_INDEX.fullmatch(segment)
        and int(segment) < len(node.value)
    ):
        return _Node(path, node.value[int(segment)], node.key, node.owner)
    return None


def _resolve(pointer: str, payload: Mapping[str, Any]) -> _Node | None:
    segments = _segments(pointer)
    if segments is None:
        return None
    node: _Node | None = _Node((), payload, "", None)
    for segment in segments:
        node = _child(node, segment) if node else None
    return node


def cited_value(pointer: str, payload: Mapping[str, Any]) -> Any:
    """The value a `fact_refs` pointer leads to. None, like a null leaf, if it leads nowhere."""
    node = _resolve(pointer, payload)
    return node.value if node else None


def _leaves(node: _Node, *, direct: bool) -> Iterator[_Leaf]:
    if isinstance(node.value, dict | list):
        names = node.value if isinstance(node.value, dict) else map(str, range(len(node.value)))
        for name in names:
            child = _child(node, name)
            if child:
                yield from _leaves(child, direct=direct)
    else:
        yield _Leaf(node.path, node.key, node.value, node.owner, direct)


def _verdict_refs(strategy_id: str, payload: Mapping[str, Any]) -> list[str]:
    node = _resolve(f"/strategies/{strategy_id}/verdict/fact_refs", payload)
    return node.value if node else []


def _may_be_container(pointer: str, node: _Node, payload: Mapping[str, Any]) -> bool:
    match node.path:
        case ("squad", "flags", _) | ("squad", "players", _, "fixtures", _):
            return True
        case ("squad", "chips_available"):  # rule R9 backs a chip name with the whole list
            return True
        case ("strategies", strategy_id, *_):
            return pointer in _verdict_refs(strategy_id, payload)
        case _:
            return False


def _cited_leaves(refs: Sequence[str], payload: Mapping[str, Any]) -> list[_Leaf]:
    """The leaves of every ref that resolves; a verdict summary brings its verdict's refs."""
    direct: dict[_Path, _Leaf] = {}
    expanded: dict[_Path, _Leaf] = {}
    for ref in refs:
        node = _resolve(ref, payload)
        if node is None:
            continue
        direct |= {leaf.path: leaf for leaf in _leaves(node, direct=True)}
        match node.path:
            case ("strategies", strategy_id, "verdict", "summary"):
                for verdict_ref in _verdict_refs(strategy_id, payload):
                    if cited := _resolve(verdict_ref, payload):
                        leaves = _leaves(cited, direct=False)
                        expanded |= {leaf.path: leaf for leaf in leaves}
    return list((expanded | direct).values())


def _is_money(leaf: _Leaf) -> bool:
    return leaf.key in _MONEY_KEYS or leaf.key.endswith("_cost")


def _signed(leaf: _Leaf) -> Decimal | None:
    """The leaf as a number: an integer or a decimal string that is not an id."""
    if leaf.key.endswith(("_id", "_ids")):
        return None
    if _is_integer(leaf.value):
        return Decimal(leaf.value)
    if isinstance(leaf.value, str) and _DECIMAL_STRING.fullmatch(leaf.value):
        return Decimal(leaf.value)
    return None


@dataclass(frozen=True)
class _Pool:
    """What one sentence may state: the leaves about no player or about one it names."""

    leaves: tuple[_Leaf, ...]
    left_out: tuple[_Leaf, ...]
    named: frozenset[int]

    @cached_property
    def numbers(self) -> set[Decimal]:
        values = {abs(v) for leaf in self.leaves if (v := self._plain(leaf)) is not None}
        # A verdict summary spells out figures of players this sentence may not name.
        others = {abs(v) for leaf in self.left_out if (v := self._plain(leaf)) is not None}
        for leaf in self.leaves:
            if leaf.key in _TEXT_KEYS and isinstance(leaf.value, str):
                found = _numbers(_normalise(leaf.value))
                stated = {n.value for n in found if n.kind == "number" and n.value is not None}
                values |= stated - others if leaf.key == "summary" else stated
        return values

    @staticmethod
    def _plain(leaf: _Leaf) -> Decimal | None:
        return None if _is_money(leaf) else _signed(leaf)

    @cached_property
    def money(self) -> set[Decimal]:
        """Tenths of a million pounds."""
        return {
            abs(Decimal(leaf.value))
            for leaf in self.leaves
            if _is_money(leaf) and _is_integer(leaf.value)
        }

    @cached_property
    def gameweeks(self) -> set[Decimal]:
        stated = {
            Decimal(leaf.value)
            for leaf in self.leaves
            if (leaf.key == "gameweek" or leaf.key.endswith("_gameweek"))
            and _is_integer(leaf.value)
        }
        counted = {
            Decimal(leaf.key)
            for leaf in self.leaves
            if leaf.path[-2:-1] == ("fixture_counts",) and _DECIMAL_STRING.fullmatch(leaf.key)
        }
        return stated | counted

    def teams(self, catalogue: Catalogue) -> set[int]:
        names = {
            _fold(leaf.value)
            for leaf in self.leaves
            if leaf.key in _TEAM_NAME_KEYS and isinstance(leaf.value, str)
        }
        return (
            {leaf.value for leaf in self.leaves if leaf.key == "team_id"}
            | {t.id for t in catalogue.teams if {_fold(t.name), _fold(t.short_name)} & names}
            | {catalogue.team_of[player_id] for player_id in self.named}
        )

    def says(self, pattern: re.Pattern[str], keys: set[str] = _TEXT_KEYS) -> bool:
        """Does a cited free text hold the pattern, the names of chips aside?"""
        return any(
            leaf.key in keys
            and isinstance(leaf.value, str)
            and pattern.search(_without_chips(_normalise(leaf.value)))
            for leaf in self.leaves
        )

    def holds(self, key: str, *values: object) -> bool:
        return any(leaf.key == key and leaf.value in values for leaf in self.leaves)


# ------------------------------------------------------------------- banned patterns (R8)

_BANNED: Mapping[str, tuple[re.Pattern[str], ...]] = {
    "free_transfer": (
        re.compile(r"\bfree[\s-]+transfers?\b", re.IGNORECASE),
        re.compile(r"\bFTs?\b"),
        re.compile(
            r"\b(roll(ed|ing|s)?|bank(ed|ing)?|save[ds]?|saving)\s+(over\s+)?"
            r"(a|an|the|your|his|their)?\s*transfers?\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(extra|spare|unused|remaining|additional|available|banked)\s+transfers?\b",
            re.IGNORECASE,
        ),
        re.compile(r"\btransfers?\s+in\s+hand\b", re.IGNORECASE),
        re.compile(r"\bafford(s|ed|ing)?\b", re.IGNORECASE),
        re.compile(
            r"\b(a|the)\s+hit\b|\btransfer\s+hits?\b|\btake\s+a\s+hit\b",
            re.IGNORECASE,
        ),
        re.compile(r"\bcarry(ing)?\s+over\b", re.IGNORECASE),
    ),
    "price_prediction": (
        re.compile(
            r"\b(price|value)\s+(rises?|falls?|drops?|changes?)\s+(tonight|tomorrow|soon|next)\b",
            re.IGNORECASE,
        ),
        re.compile(r"\bwill\s+(rise|fall|drop|increase|decrease)\b", re.IGNORECASE),
    ),
    "guarantee": (
        re.compile(
            r"\bguarante(e|ed|es|eing)\b|\bdefinitely\b|\bcertain(ly)?\b|\bsure\s+to\b",
            re.IGNORECASE,
        ),
    ),
    "own_prediction": (
        re.compile(r"\b(predict(s|ed|ion|ions)?|forecast(s|ed)?|projected)\b", re.IGNORECASE),
        re.compile(
            r"\b(likely|expected|set|due|bound|poised|tipped|going)\s+to\s+"
            r"(score|haul|return|assist|blank|start|play|keep a clean sheet|rise|fall|drop|"
            r"increase|decrease|go up|go down)\b",
            re.IGNORECASE,
        ),
        re.compile(
            r"\b(will|won't|will not|should|could|might)\s+"
            r"(score|haul|return|assist|blank|keep a clean sheet)\b",
            re.IGNORECASE,
        ),
    ),
    "date_time": (
        re.compile(
            r"\b(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\b", re.IGNORECASE
        ),
        re.compile(
            r"\b(today|tonight|tomorrow|yesterday|this weekend|this evening)\b", re.IGNORECASE
        ),
    ),
}
_MONTH = re.compile(
    r"\b(January|February|March|April|May|June|July|August|September|October|November|December"
    r"|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec)\b"
)
_EXPECTED_POINTS = "fpl's expected points"

# What a verdict calls the status codes i, s, u and n. FPL says it, so it is not our prediction.
_NOT_EXPECTED = "not expected to play"
_NOT_EXPECTED_STATUSES = {"i", "s", "u", "n"}
_NOT_EXPECTED_FLAG = "not_expected_to_play"
_FLAGGED = "flagged: "


def _says_not_expected(leaf: _Leaf) -> bool:
    """A verdict summary names several players, so it says it of nobody in particular."""
    if leaf.key == "status":
        return leaf.value in _NOT_EXPECTED_STATUSES
    if leaf.key == "flags":
        return bool(leaf.value == _NOT_EXPECTED_FLAG)
    return (
        leaf.key in _TEXT_KEYS - {"summary"}
        and isinstance(leaf.value, str)
        and _NOT_EXPECTED in _fold(leaf.value)
    )


def _without_backed_status(
    sentence: Sentence,
    text: str,
    without_names: str,
    players: Sequence[_Mention],
    pool: _Pool,
    gameweek: int,
) -> str:
    """`text` with "not expected to play" masked, if that only repeats what the cited facts say.

    Every part of the sentence, between semicolons, must be one of these and nothing more: "A, B
    and C are not expected to play", with the gameweek or without; "A (not expected to play, tough
    run)", with the run or without; "A (tough run)". Each player said not to play needs a cited
    fact of their own that says it. `without_names` is the folded text with the players masked.
    """
    if sentence.kind == "general" or _NOT_EXPECTED not in without_names:
        return text
    name = "\0+"
    shape = re.compile(
        rf"{name}(?: is|(?:, {name})* and {name} are) {_NOT_EXPECTED}(?: in gw{gameweek})?"
        rf"|{name} \({_NOT_EXPECTED}(?:, tough run)?\)"
        rf"|{name} \(tough run\)"
    )
    backed = {leaf.owner for leaf in pool.leaves if _says_not_expected(leaf)} - {None}
    start = len(_FLAGGED) if without_names.startswith(_FLAGGED) else 0
    for part in without_names[start:].removesuffix(".").split("; "):
        end = start + len(part)
        if not shape.fullmatch(part):
            return text
        if _NOT_EXPECTED in part and not all(
            player.ids & backed for player in players if start <= player.offset < end
        ):
            return text
        start = end + len("; ")
    return re.sub(_NOT_EXPECTED, "\0" * len(_NOT_EXPECTED), text, flags=re.IGNORECASE)


# ------------------------------------------------------------------- claim words (R9)


def _availability(status: str, kind: str) -> Callable[[_Pool, re.Pattern[str]], bool]:
    """A verdict summary backs no status, as it may be another player's; the code it cites does."""
    return lambda pool, word: (
        pool.holds("status", status)
        or pool.holds("kind", kind)
        or pool.holds("ineligible_reason", f"status_{status}")
        or pool.says(word, _TEXT_KEYS - {"summary"})
    )


def _captaincy(pool: _Pool, word: re.Pattern[str]) -> bool:
    """The armband itself, or a strategy's captain facts; not the strategy's own id."""
    flags = {"is_captain", "is_vice_captain"}
    return (
        pool.holds("is_captain", True)
        or pool.says(word)
        or any(
            leaf.path[0] == "strategies"
            and any("captain" in segment and segment not in flags for segment in leaf.path[2:])
            for leaf in pool.leaves
        )
    )


def _bench(pool: _Pool, _: re.Pattern[str]) -> bool:
    """A named player needs his own slot; the bench count speaks for nobody in particular."""
    return any(
        (leaf.path[-1] == "bench" and not pool.named)
        or (leaf.key == "ineligible_reason" and leaf.value == "bench")
        or (
            leaf.key == "squad_slot" and _is_integer(leaf.value) and leaf.value > LAST_STARTING_SLOT
        )
        for leaf in pool.leaves
    )


def _starting(pool: _Pool, _: re.Pattern[str]) -> bool:
    return any(
        leaf.key == "squad_slot" and _is_integer(leaf.value) and leaf.value <= LAST_STARTING_SLOT
        for leaf in pool.leaves
    )


def _direction(accepts: Callable[[Decimal], bool]) -> Callable[[_Pool, re.Pattern[str]], bool]:
    return lambda pool, _: any(
        accepts(value) for leaf in pool.leaves if (value := _signed(leaf)) is not None
    )


_CLAIMS: tuple[tuple[re.Pattern[str], Callable[[_Pool, re.Pattern[str]], bool]], ...] = tuple(
    (re.compile(rf"\b(?:{words})\b", re.IGNORECASE), backed)
    for words, backed in (
        (r"injur\w*", _availability("i", "injured")),
        (r"suspen\w*", _availability("s", "suspended")),
        (r"doubt\w*", _availability("d", "doubtful")),
        (r"unavailable", _availability("u", "unavailable")),
        (r"ruled\s+out", _availability("n", "unavailable")),
        (r"(?<!\bvice[ -])captain\w*", _captaincy),
        (
            r"vice(?:[ -]captain\w*)?",
            lambda pool, word: pool.holds("is_vice_captain", True) or pool.says(word),
        ),
        (r"bench\w*", _bench),
        (r"starter|starting", _starting),
        (r"home", lambda pool, _: pool.holds("venue", "H")),
        (r"away", lambda pool, _: pool.holds("venue", "A")),
        (r"up|gained|gains|rose|rises|risen|increased", _direction(lambda value: value > 0)),
        (
            r"down|lost|loses|fell|falls|fallen|decreased|dropped",
            _direction(lambda value: value < 0),
        ),
    )
)

# A chip's name holds words the table above would misread, so it is matched first and masked. It is
# backed by the chip's FPL code alone or, for Free Hit, by the gameweeks of the squad it gave back.
_CHIPS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(rf"\b{name}\b", re.IGNORECASE), code)
    for name, code in (
        (r"bench[ -]boost", "bboost"),
        (r"triple[ -]captain", "3xc"),
        (r"free[ -]hit", "freehit"),
        (r"wildcard", "wildcard"),
    )
)


_FREE_HIT = next(chip for chip, code in _CHIPS if code == "freehit")
_SQUAD_GAMEWEEKS = ("/squad_as_of_gameweek", "/squad_from_gameweek")
# Before "played Free Hit" these deny it or only suppose it. A true sentence that holds one for
# another reason is rejected too: that costs one correction, and passing a denial would be wrong.
# "Should you have", or "Had" with a name where the sentence begins, supposes it without an "if".
_NOT_ASSERTED = re.compile(
    r"\b(?:not|cannot|never|no|neither|nor|if|unless|whether|without having"
    r"|suppose|supposing|assuming|imagine)\b|n't\b"
    r"|\b(?:should|had|were) (?:you|he|she|they|your|the)\b|^\W*(?:should|had|were)\b",
    re.IGNORECASE,
)
_QUESTION = re.compile(r"\?[\"'\u201d)\]]*$")


def _tells_of_the_free_hit(sentence: Sentence, text: str, payload: Mapping[str, Any]) -> bool:
    """Whether all that `text` says of a Free Hit is that it was played in the last gameweek.

    Only a Free Hit makes the two gameweeks of the squad differ, so a sentence that cites both may
    say so, in these words, once, and without naming another gameweek. It must say that it was
    played: a denial, a condition or a question holds the same words.
    """
    played_in, squad_from = (payload.get(pointer[1:]) for pointer in _SQUAD_GAMEWEEKS)
    if played_in == squad_from or not {*_SQUAD_GAMEWEEKS} <= {*sentence.fact_refs}:
        return False
    named = {gameweek for _, _, gameweek in _gameweeks(text)}
    said = re.search(rf"\bplayed (?:(?:your|the|a) )?(?i:free hit) in GW{played_in}\b", text)
    return (
        said is not None
        and not _NOT_ASSERTED.search(text, 0, said.start())
        and not _QUESTION.search(text)
        and named <= {played_in, squad_from}
        and len(_FREE_HIT.findall(text)) == 1
    )


def _without_chips(text: str) -> str:
    """The Triple Captain of a cited text says nothing about the captain."""
    for chip, _ in _CHIPS:
        text = chip.sub(lambda match: "\0" * len(match[0]), text)
    return text


# ------------------------------------------------------------------- the rules

type _Finding = tuple[str, int, str]  # rule, offset in the sentence, detail

_LINE_BREAK = re.compile(r"[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]")
_NEXT_SENTENCE = re.compile(r"[.!?][\"'\u201d)\]]*\s+\S")
_MARKUP_OR_LINK = re.compile(
    r"[<>]|://|\bmailto:|\bwww\.|\b[a-z0-9-]+\.(?:com|org|net|io|co\.uk)\b", re.IGNORECASE
)
_READER = re.compile(r"\b(?:you|your|yours|yourself|yourselves)\b", re.IGNORECASE)


def _quote(what: str, token: str) -> str:
    """How every detail quotes the offending words, normalised."""
    return f"{what} token='{token}'"


def _is_plain_letter(letter: str) -> bool:
    """A Latin letter that normalises to a to z; not a full-width or symbol form of one."""
    if letter == _MODIFIER_APOSTROPHE:
        return True
    latin = unicodedata.name(letter, "").startswith("LATIN")
    return latin and all(c.isascii() for c in _normalise(letter) if c.isalpha())


# Control, format, unassigned, private-use and surrogate code points: none has a glyph of its own.
_UNSEEN = ("Cc", "Cf", "Cn", "Co", "Cs")


def _characters(text: str) -> Iterator[_Finding]:
    """R1: nothing invisible, and no letter that only looks like one of a to z.

    Rejected and not stripped, because the text is shown as it was written.
    """
    for offset, c in enumerate(text):
        if unicodedata.category(c) in _UNSEEN and not _LINE_BREAK.match(c):
            yield "R1", offset, f"text has the invisible or control character U+{ord(c):04X}"
            break
    for offset, c in enumerate(text):
        if c.isalpha() and not _is_plain_letter(c):
            yield "R1", offset, f"text has the letter U+{ord(c):04X}, which is not one of a to z"
            break


def _shape(sentence: Sentence, without_names: str) -> Iterator[_Finding]:
    """R1, per sentence. A name may end in a full stop, so `without_names` masks them."""
    text = sentence.text
    words = len(text.split())
    if not 1 <= len(text) <= MAX_CHARACTERS:
        yield "R1", 0, f"text has {len(text)} characters, allowed 1 to {MAX_CHARACTERS}"
    if words > MAX_WORDS:
        yield "R1", 0, f"text has {words} words, allowed at most {MAX_WORDS}"
    if _LINE_BREAK.search(text):
        yield "R1", 0, "text has a line break"
    elif match := _NEXT_SENTENCE.search(without_names):
        yield "R1", match.start(), "text holds more than one sentence"
    yield from _characters(text)
    if match := _MARKUP_OR_LINK.search(unicodedata.normalize("NFKC", text)):
        yield "R1", match.start(), f"text has {_quote('markup or a link:', match[0].casefold())}"
    if len(sentence.fact_refs) > MAX_REFS:
        yield "R1", 0, f"{len(sentence.fact_refs)} fact_refs, allowed at most {MAX_REFS}"


def _references(sentence: Sentence, payload: Mapping[str, Any]) -> Iterator[_Finding]:
    """R2. The offset is the position of the ref in the list."""
    seen: set[_Path] = set()
    fixtures: dict[_Path, set[str]] = {}
    for position, ref in enumerate(sentence.fact_refs):
        node = _resolve(ref, payload)
        if node is None:
            yield "R2", position, f"fact_ref {ref!r} does not resolve in the facts"
            continue
        if isinstance(node.value, dict | list):
            if not _may_be_container(ref, node, payload):
                yield "R2", position, f"fact_ref {ref!r} is not a single value"
        elif node.value is None or node.value is False:
            yield "R2", position, f"fact_ref {ref!r} is false or null and supports no claim"
        if node.path in seen:
            yield "R2", position, f"fact_ref {ref!r} is cited twice"
        seen.add(node.path)
        if "fixtures" in node.path[:-1]:
            at = node.path.index("fixtures")
            fixtures.setdefault(node.path[:at], set()).add(node.path[at + 1])
    for owner, indexes in fixtures.items():
        if len(indexes) > 1:
            detail = f"two different fixtures of /{'/'.join(owner)} in one sentence"
            yield "R2", len(sentence.fact_refs), detail


def _general(
    sentence: Sentence, text: str, players: list[_Mention], teams: list[_Mention]
) -> Iterator[_Finding]:
    """R3 for a general sentence: it may name nothing that would need a fact."""
    if sentence.fact_refs:
        yield "R3", 0, "a general sentence has fact_refs"
    found = [("player", m.offset, m.token) for m in players]
    found += [("team", m.offset, m.token) for m in teams]
    found += [("number", n.offset, n.token) for n in _numbers(text)]
    found += [("gameweek", offset, token) for offset, token, _ in _gameweeks(text)]
    found += [("reader", m.start(), m[0].casefold()) for m in _READER.finditer(text)]
    for what, offset, token in found:
        yield "R3", offset, f"{_quote(what, token)} in a general sentence"


def _names(
    players: list[_Mention],
    teams: list[_Mention],
    leaves: Sequence[_Leaf],
    pool: _Pool,
    catalogue: Catalogue,
) -> Iterator[_Finding]:
    """R4, R4b and R5."""
    here = "at this sentence's fact_refs"
    owners = {leaf.owner for leaf in leaves}
    for player in players:
        if not player.ids & owners:
            who = f"{_quote('player', player.token)} (id {sorted(player.ids)})"
            yield "R4", player.offset, f"{who} is not a player {here}"
    for owner in {leaf.owner for leaf in leaves if leaf.direct} - pool.named - {None}:
        name = catalogue.web_name_of.get(owner, "unknown") if owner is not None else ""
        yield "R4b", 0, f"cited player {owner} ({name}) is not named in the sentence"
    allowed = pool.teams(catalogue)
    for team in teams:
        if not team.ids & allowed:
            yield "R5", team.offset, f"{_quote('team', team.token)} is not a team {here}"


def _figures(text: str, pool: _Pool, payload_gameweek: int) -> Iterator[_Finding]:
    """R6 and R7."""
    here = "at this sentence's fact_refs"
    for number in _numbers(text):
        if number.kind == "invalid":
            detail = f"{_quote('number', number.token)} is written in a form that is not allowed"
            yield "R6", number.offset, detail
        elif number.value not in (pool.money if number.kind == "money" else pool.numbers):
            detail = f"{_quote(number.kind, number.token)} matches no value {here}"
            yield "R6", number.offset, detail
    for offset, token, gameweek in _gameweeks(text):
        if gameweek != payload_gameweek and gameweek not in pool.gameweeks:
            detail = (
                f"{_quote('gameweek', token)} is neither the payload gameweek {payload_gameweek} "
                f"nor a gameweek value {here}"
            )
            yield "R7", offset, detail


def _banned(
    sentence: Sentence, text: str, leaves: Sequence[_Leaf], pool: _Pool
) -> Iterator[_Finding]:
    """R8, for both kinds of sentence."""
    for group, patterns in _BANNED.items():
        matches = [match for pattern in patterns if (match := pattern.search(text))]
        if matches:
            first = min(matches, key=lambda match: match.start())
            quoted = _quote(f"{group} pattern", first[0].casefold())
            yield "R8", first.start(), f"{quoted} is banned"
    for month in _MONTH.finditer(text):
        if not pool.says(re.compile(rf"\b{month[0]}\b"), {"news", "reason"}):
            detail = f"{_quote('month', month[0].casefold())} is not in the cited news or reason"
            yield "R8", month.start(), detail
            break
    refs = {_segments(ref) for ref in sentence.fact_refs}
    cites_prediction = any(
        leaf.key == "ep_next" and (leaf.path in refs or not leaf.direct) for leaf in leaves
    )
    if cites_prediction and _EXPECTED_POINTS not in text.casefold():
        yield "R8", 0, 'ep_next is cited without the words "FPL\'s expected points"'


def _claims(
    sentence: Sentence, text: str, pool: _Pool, payload: Mapping[str, Any]
) -> Iterator[_Finding]:
    """R9."""
    whole = text
    for chip, code in _CHIPS:
        for match in chip.finditer(text):
            cited = any(leaf.value == code for leaf in pool.leaves)
            if not cited and not (
                code == "freehit" and _tells_of_the_free_hit(sentence, whole, payload)
            ):
                quoted = _quote("claim word", match[0].casefold())
                yield "R9", match.start(), f"{quoted} is not supported by any cited fact"
            text = _mask(text, *match.span())
    for pattern, backed in _CLAIMS:
        for match in pattern.finditer(text):
            if not backed(pool, pattern):
                quoted = _quote("claim word", match[0].casefold())
                yield "R9", match.start(), f"{quoted} is not supported by any cited fact"


def _sentence(
    sentence: Sentence, payload: Mapping[str, Any], catalogue: Catalogue
) -> Iterator[_Finding]:
    text = _normalise(sentence.text)
    players, without_names = _mentions(text.casefold(), catalogue.player_names)
    teams = _team_mentions(text, catalogue)
    leaves = _cited_leaves(sentence.fact_refs, payload)
    owners = {leaf.owner for leaf in leaves}
    # Of several players who share a name, only those the sentence cites are meant.
    named = frozenset(
        player_id
        for player in players
        for player_id in player.ids
        if len(player.ids) == 1 or player_id in owners
    )
    in_pool = [leaf.owner is None or leaf.owner in named for leaf in leaves]
    pool = _Pool(
        leaves=tuple(leaf for leaf, kept in zip(leaves, in_pool, strict=True) if kept),
        left_out=tuple(leaf for leaf, kept in zip(leaves, in_pool, strict=True) if not kept),
        named=named,
    )

    yield from _shape(sentence, without_names)
    yield from _references(sentence, payload)
    unbacked = _without_backed_status(
        sentence, text, without_names, players, pool, payload["gameweek"]
    )
    yield from _banned(sentence, unbacked, leaves, pool)
    if sentence.kind == "general":
        yield from _general(sentence, text, players, teams)
        return
    if not sentence.fact_refs:
        yield "R3", 0, "a specific sentence has no fact_refs"
    if not (players or teams or _numbers(text) or _gameweeks(text)):
        yield "R3", 0, "a specific sentence names no player, team, number or gameweek"
    yield from _names(players, teams, leaves, pool, catalogue)
    yield from _figures(text, pool, payload["gameweek"])
    yield from _claims(sentence, text, pool, payload)


def _schema_violations(error: ValidationError, output: object) -> list[GroundingViolation]:
    """R1 for an output of the wrong shape, placed at the sentence when there is one."""
    explanation = output.get("explanation") if isinstance(output, dict) else None
    before_application = len(explanation) if isinstance(explanation, list) else 0
    violations = []
    for problem in error.errors():
        index = None
        match problem["loc"]:
            case ("sentences" | "explanation", int(position), *_):
                index = position
            case ("application", int(position), *_):
                index = before_application + position
        where = "/".join(map(str, problem["loc"])) or "output"
        violations.append(GroundingViolation("R1", index, f"{where}: {problem['msg']}"))
    return violations


def _count(what: str, sentences: Sequence[Sentence], low: int, high: int) -> Iterator[_Finding]:
    if not low <= len(sentences) <= high:
        yield "R1", 0, f"{what} has {len(sentences)} sentences, allowed {low} to {high}"


def _report(summary: ReportSummary, payload: Mapping[str, Any]) -> Iterator[_Finding]:
    yield from _count("sentences", summary.sentences, 3, 10)
    if summary.gameweek != payload["gameweek"]:
        detail = (
            f"ReportSummary.gameweek is {Decimal(summary.gameweek)}, "
            f"payload gameweek is {payload['gameweek']}"
        )
        yield "R7", 0, detail


def _strategy(
    output: StrategyExplanation, payload: Mapping[str, Any], requested_id: str | None
) -> Iterator[_Finding]:
    if output.strategy_id != requested_id:
        yield "R1", 0, f"strategy_id is {output.strategy_id!r}, requested {requested_id!r}"
    outcome = _resolve(f"/strategies/{requested_id}/verdict/outcome", payload)
    applies = outcome is None or outcome.value not in ("not_applicable", "needs_league_data")
    yield from _count("explanation", output.explanation, 2, 4)
    yield from _count("application", output.application, 2 if applies else 1, 6)


def _sections(output: StrategyExplanation) -> Iterator[tuple[int, _Finding]]:
    """R3: the explanation is general, the application specific."""
    kinds = ["general"] * len(output.explanation) + ["specific"] * len(output.application)
    for index, (sentence, wanted) in enumerate(
        zip([*output.explanation, *output.application], kinds, strict=True)
    ):
        if sentence.kind != wanted:
            section = "explanation" if wanted == "general" else "application"
            yield index, ("R3", 0, f"an {section} sentence must be {wanted}")


def validate(
    output: object,
    payload: Mapping[str, Any],
    catalogue: Catalogue,
    output_kind: OutputKind,
    requested_id: str | None = None,
) -> list[GroundingViolation]:
    """Every way `output` breaks rules R1 to R9 against `payload`; empty when it may be shown.

    `output` is the parsed JSON and `payload` the facts exactly as sent. `requested_id` is the
    strategy asked for, and is needed when `output_kind` is "strategy".
    """
    schema = ReportSummary if output_kind == "report" else StrategyExplanation
    try:
        parsed = schema.model_validate(output)
    except ValidationError as error:
        return _schema_violations(error, output)

    found: list[tuple[int | None, _Finding]] = []
    if isinstance(parsed, ReportSummary):
        sentences = parsed.sentences
        found += [(None, finding) for finding in _report(parsed, payload)]
    else:
        sentences = [*parsed.explanation, *parsed.application]
        found += [(None, finding) for finding in _strategy(parsed, payload, requested_id)]
        found += _sections(parsed)
    for index, sentence in enumerate(sentences):
        found += [(index, finding) for finding in _sentence(sentence, payload, catalogue)]
    found.sort(key=lambda item: (-1 if item[0] is None else item[0], item[1]))
    return [GroundingViolation(rule, index, detail) for index, (rule, _, detail) in found]
