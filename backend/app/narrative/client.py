"""Calling Claude: one request, at most one correction, and what both cost.

Nothing here knows what is being written or where it is stored: the caller brings the task, the
schema and the check that decides whether the output may be shown.
"""

import asyncio
import json
import logging
from collections.abc import Callable, Collection, Coroutine, Mapping
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Self

from anthropic import APIError, APIStatusError, AsyncAnthropic, BadRequestError
from anthropic.types import Message
from anthropic.types.beta import BetaMessage
from sqlalchemy.ext.asyncio import AsyncEngine

from app.config import ModelPrice, Settings
from app.models import NarrativeStatus
from app.narrative import prompts
from app.narrative.grounding import GroundingViolation

logger = logging.getLogger(__name__)

FALLBACK_BETA = "server-side-fallback-2026-07-01"
ATTEMPTS = 2
MAX_LOGGED_OUTPUT = 4_000
MAX_LOGGED_ERROR = 500
CENTI_CENT = Decimal("0.0001")  # what `cost_usd` columns hold

type Reply = Message | BetaMessage
type Check = Callable[[object], list[GroundingViolation]]


@dataclass(frozen=True)
class Generation:
    """How a generation ended. Tokens and cost are summed over its calls."""

    status: NarrativeStatus
    output: dict[str, Any] | None
    error: str | None
    model: str | None
    input_tokens: int
    output_tokens: int
    cost_usd: Decimal


@dataclass
class _Ledger:
    """The usage of every reply of one generation."""

    requested_model: str
    prices: Mapping[str, ModelPrice]
    replies: list[Reply] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0
    cache_creation_tokens: int = 0
    cache_read_tokens: int = 0
    cost: Decimal = Decimal(0)
    flag: str | None = None

    def add(self, reply: Reply) -> None:
        self.replies.append(reply)
        usage = reply.usage
        if details := usage.output_tokens_details:
            self.thinking_tokens += details.thinking_tokens
        # Under a fallback each attempt is billed at its own model's prices, and the usage at the
        # top level covers only the attempt that answered.
        iterations = getattr(usage, "iterations", None)
        if iterations:
            for entry in iterations:
                self._charge(getattr(entry, "model", None) or self.requested_model, entry)
            return
        if reply.model != self.requested_model or any(b.type == "fallback" for b in reply.content):
            self.flag = self.flag or "top_level_only"
        self._charge(reply.model, usage)

    def _charge(self, model: str, usage: Any) -> None:
        written = usage.cache_creation_input_tokens or 0
        read = usage.cache_read_input_tokens or 0
        self.input_tokens += usage.input_tokens + written + read
        self.output_tokens += usage.output_tokens
        self.cache_creation_tokens += written
        self.cache_read_tokens += read
        price = self.prices.get(model)
        if price is None:
            self.flag = "unknown_model"
            price = _highest(self.prices.values())
            logger.warning("no price for model %r, costed at the highest of each price", model)
        self.cost += (
            usage.input_tokens * price.input
            + usage.output_tokens * price.output
            + written * price.cache_write
            + read * price.cache_read
        ) / 1_000_000

    @property
    def cost_usd(self) -> Decimal:
        return self.cost.quantize(CENTI_CENT, ROUND_HALF_UP)

    def log_fields(self) -> dict[str, object]:
        estimated = self.flag == "unknown_model"
        last = self.replies[-1] if self.replies else None
        return {
            "model": last.model if last else None,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "thinking_tokens": self.thinking_tokens,
            "cache_creation_input_tokens": self.cache_creation_tokens,
            "cache_read_input_tokens": self.cache_read_tokens,
            "usage": [reply.usage.to_dict() for reply in self.replies],
            "cost_usd": None if estimated else str(self.cost_usd),
            "cost_estimate_usd": str(self.cost_usd) if estimated else None,
            "cost_flag": self.flag,
            "request_ids": [reply._request_id for reply in self.replies],
            "stop_reason": last.stop_reason if last else None,
            "recommended_model": getattr(last and last.stop_details, "recommended_model", None),
        }


def _highest(prices: Collection[ModelPrice]) -> ModelPrice:
    """So that a guess at an unknown price errs towards reaching the spend ceiling early."""
    return ModelPrice(
        input=max(price.input for price in prices),
        output=max(price.output for price in prices),
        cache_read=max(price.cache_read for price in prices),
        cache_write=max(price.cache_write for price in prices),
    )


class Narrator:
    """The background generations of one running app. Use as `async with`."""

    def __init__(self, settings: Settings, engine: AsyncEngine) -> None:
        self.settings = settings
        self.engine = engine
        self.slots = asyncio.Semaphore(settings.narrative_max_concurrent)
        self.tasks: set[asyncio.Task[None]] = set()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        """Stop what is running. Its rows stay `generating` until their deadline has passed."""
        running = list(self.tasks)
        for task in running:
            task.cancel()
        await asyncio.gather(*running, return_exceptions=True)
        self.tasks.clear()

    def start(self, work: Coroutine[Any, Any, None]) -> None:
        """Run `work` without waiting for it."""
        task = asyncio.create_task(work)
        self.tasks.add(task)
        task.add_done_callback(self._ended)

    def _ended(self, task: asyncio.Task[None]) -> None:
        self.tasks.discard(task)
        if not task.cancelled() and (error := task.exception()):
            logger.error("a narrative generation crashed", exc_info=error)

    async def generate(
        self,
        *,
        task: str,
        schema: dict[str, object],
        check: Check,
        context: Mapping[str, object],
    ) -> Generation:
        """Ask for an output that passes `check`, with one correction if the first does not.

        `context` is what the log line says about the artifact. A failure of the API is an
        outcome, not an exception.
        """
        key = self.settings.anthropic_api_key
        if not key:  # the SDK would go looking for other credentials
            raise RuntimeError("a generation was started without an Anthropic API key")
        ledger = _Ledger(self.settings.narrative_model, self.settings.narrative_prices)
        async with AsyncAnthropic(
            api_key=key.get_secret_value(),
            max_retries=self.settings.narrative_max_retries,
            timeout=self.settings.narrative_timeout_s,
        ) as claude:
            status, output, error = await self._converse(claude, task, schema, check, ledger)
        fields = {
            **context,
            "prompt_version": prompts.PROMPT_VERSION,
            "status": status,
            "error": error,
            "attempts": len(ledger.replies) + (status == NarrativeStatus.unavailable_api_error),
            **ledger.log_fields(),
        }
        logger.info("event=narrative_generation %s", json.dumps(fields, default=str))
        return Generation(
            status=status,
            output=output,
            error=error,
            model=ledger.replies[-1].model if ledger.replies else None,
            input_tokens=ledger.input_tokens,
            output_tokens=ledger.output_tokens,
            cost_usd=ledger.cost_usd,
        )

    async def _converse(
        self,
        claude: AsyncAnthropic,
        task: str,
        schema: dict[str, object],
        check: Check,
        ledger: _Ledger,
    ) -> tuple[NarrativeStatus, dict[str, Any] | None, str | None]:
        messages: list[Any] = [{"role": "user", "content": task}]
        violations: list[GroundingViolation] = []
        texts: list[str] = []
        for _ in range(ATTEMPTS):
            try:
                reply = await self._ask(claude, messages, schema)
            except APIError as error:  # the SDK has retried what can be retried
                return NarrativeStatus.unavailable_api_error, None, _describe(error)
            ledger.add(reply)
            if reply.stop_reason == "refusal":
                category = reply.stop_details.category if reply.stop_details else None
                return NarrativeStatus.unavailable_refused, None, f"refusal:{category or 'none'}"
            output, violations = _read(reply, check)
            if not violations:
                return NarrativeStatus.ok, output, None
            texts = [block.text for block in reply.content if block.type == "text"]
            if reply.content:  # echoed as it came, thinking and fallback blocks included
                messages.append({"role": "assistant", "content": reply.content})
            messages.append({"role": "user", "content": prompts.correction(violations)})
        rejected = json.dumps(texts)  # one line, whatever the text holds
        logger.warning("rejected output, cut: %s", rejected[:MAX_LOGGED_OUTPUT])
        return NarrativeStatus.rejected_grounding, None, _rules(violations)

    async def _ask(
        self, claude: AsyncAnthropic, messages: list[Any], schema: dict[str, object]
    ) -> Reply:
        settings = self.settings
        request: dict[str, Any] = {
            "model": settings.narrative_model,
            "max_tokens": settings.narrative_max_tokens,
            "system": [
                {
                    "type": "text",
                    "text": prompts.SYSTEM_PROMPT,
                    "cache_control": {"type": "ephemeral"},
                }
            ],
            "messages": messages,
            "output_config": {
                "effort": settings.narrative_effort,
                "format": {"type": "json_schema", "schema": schema},
            },
        }
        if settings.narrative_fallbacks:
            answered: BetaMessage = await claude.beta.messages.create(
                **request, betas=[FALLBACK_BETA], fallbacks="default"
            )
            return answered
        reply: Message = await claude.messages.create(**request)
        return reply


def _describe(error: APIError) -> str:
    """What the row records: the class of the error, and its HTTP status if there was one."""
    if isinstance(error, BadRequestError):
        # Our request is at fault. With fallbacks on, a refused combination shows up here.
        logger.error("Claude rejected the request: %s", error.message[:MAX_LOGGED_ERROR])
    name = type(error).__name__
    return f"{name}:{error.status_code}" if isinstance(error, APIStatusError) else name


def _read(reply: Reply, check: Check) -> tuple[Any, list[GroundingViolation]]:
    """The parsed output and what is wrong with it."""
    if reply.stop_reason != "end_turn":
        detail = f"the output is incomplete (stop reason {reply.stop_reason})"
        return None, [GroundingViolation("R1", None, detail)]
    text = next((block.text for block in reply.content if block.type == "text"), "")
    try:
        output = json.loads(text)
    except ValueError, RecursionError:
        return None, [GroundingViolation("R1", None, "the output is not valid JSON")]
    return output, check(output)


def _rules(violations: list[GroundingViolation]) -> str:
    """Such as `grounding:R7@output,R6@4`."""
    broken = dict.fromkeys(
        f"{v.rule}@{'output' if v.sentence_index is None else v.sentence_index}" for v in violations
    )
    return "grounding:" + ",".join(broken)
