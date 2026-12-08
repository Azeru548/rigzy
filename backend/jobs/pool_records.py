"""M2 — parsing and structural classification of list-feed pool records.

Everything here is pure: a feed body in, validated records and rejections out. No database, no
network, no clock of its own (``now`` is always passed in), so the rules can be tested without a
server and re-used by later milestones.

Rules come from Phase 1 §3–§4, which is the only place they were verified:

* **Identity is the mint.** A pool is a market record; the *launched* mint is the non-major leg.
  ``base_token`` / ``quote_token`` / ``dex`` live under ``relationships`` and their attributes
  (symbol, name) are side-loaded in the top-level ``included`` array — never in
  ``data.attributes`` (M1 live run confirmed this).
* **Majors** are a known-mint table, plus a known major/stable symbol seen on an ``included``
  token, plus a quote-frequency heuristic. The frequency rule is computed and reported but does
  **not** drive exclusion here: excluding a pool because three other pools quoted it is exactly
  the kind of silent discard M2 is required to avoid. (Phase 1 applied it; it is the only
  heuristic rule in that report and it is recorded, not applied, in this milestone.)
* **Both legs major → a market pair, not a launch.** ``SOL / USDC`` is never a new token.
* **Age.** A pool created more than 30 days ago surfaced by a list is an established market.
* **Symbols are display strings.** They are stored, never matched, never used to dedupe: the
  same symbol on two mints is two records (Phase 1 saw 12 distinct ``POPPY`` mints).

Missing legs are never invented. A record whose launched mint cannot be determined is returned as
a rejection with a reason, counted and logged by the job, and not persisted — the approved schema
cannot hold a pool without a token and inventing one would break the identity rule.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from backend.sources.endpoints import InvalidIdentifier, validate_identifier
from backend.sources.errors import MalformedResponse

#: The API's page size. A page with fewer rows is the last page (``meta`` is empty, so this is
#: the only pagination signal — M1 live run: ``{"data": [...], "meta": {}}``).
PAGE_SIZE = 20

#: Phase 1 §3: a list-surfaced pool older than this is an established market, not a launch.
MAX_LAUNCH_AGE_DAYS = 30.0

#: A creation time in the future is bad data, not a launch. Small skew is tolerated.
MAX_FUTURE_SKEW = 3600

SOL_MINT = "So11111111111111111111111111111111111111112"

#: Established Solana assets — Phase 1 §4.2, copied verbatim. A pool between two of these is a
#: market pair, not a launch.
KNOWN_MAJORS: dict[str, str] = {
    "So11111111111111111111111111111111111111112": "SOL",
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v": "USDC",
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB": "USDT",
    "3NZ9JMVBmGAqocybic2c7LQCJScmgsAZ6vQqTDzcqmJh": "WBTC",
    "7vfCXTUXx5WJV5JADk17DUJ4ksgau7utNKj4b963voxs": "WETH",
    "mSoLzYCxHdYgdzU16g5QSh3i5K3z3KZK7ytfqcJm7So": "mSOL",
    "J1toso1uCk3RLmjorhTtrVwY9HJ7X8V9yYac6Y7kGCPn": "jitoSOL",
    "bSo13r4TkiE4KumL71LsHTPpL2euBYLFx6h9HP3piy1": "bSOL",
    "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263": "BONK",
    "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN": "JUP",
    "4k3Dyjzvzp8eMZWUXbBCjEvwSkkk59S5iCNLY3QrkX6R": "RAY",
}

#: Phase 1 §4.2 stable set, plus the ``USD…`` prefix rule (``USD1``, ``USDS``, ``USDG``…).
STABLE_SYMBOLS = {
    "USDC", "USDT", "USDG", "USDS", "PYUSD", "DAI", "FDUSD", "EURC", "USD1", "USDE",
}

#: Established symbols that act as a quote/basis leg even when the mint is not in
#: ``KNOWN_MAJORS`` (bridged variants such as ``cbBTC``). Matched case-insensitively.
MAJOR_SYMBOLS = {
    "SOL", "WSOL", "USDC", "USDT", "WBTC", "CBBTC", "WETH", "MSOL", "JITOSOL", "BSOL",
    "BONK", "JUP", "RAY", "USD1", "USDS", "USDG", "PYUSD",
}


@dataclass(frozen=True)
class PoolRecord:
    """One validated pool from a list feed. ``created_ts`` is the source clock (UTC epoch)."""

    address: str
    dex: str
    base_mint: str
    base_symbol: str | None
    base_name: str | None
    quote_mint: str | None
    quote_symbol: str | None
    quote_name: str | None
    created_ts: int
    reserve_usd: float | None
    source: str
    page_index: int
    #: ``volume_usd.h24`` as returned by the feed. Used only to break a canonical-pool tie
    #: (Phase 1 §4.4); the schema has no volume column, so it is never persisted.
    volume_h24: float | None = None


@dataclass(frozen=True)
class RejectedPool:
    """A record that could not become a pool row, with the reason it could not."""

    address: str | None
    reason: str
    detail: str
    source: str
    page_index: int


@dataclass(frozen=True)
class Classification:
    """Structural verdict for one record (Phase 1 rules; no heuristics beyond majors)."""

    launched_mint: str | None
    anchor_mint: str | None
    direction: str  # 'base' | 'quote' | 'none'
    category: str | None  # 'candidate' | 'major_asset_pair' | 'other_exclusion' | None
    exclusion_reason: str | None
    quote_class: str  # 'SOL' | 'STABLE' | 'OTHER'
    token_symbol: str | None
    token_name: str | None
    unresolved_reason: str | None = None

    @property
    def persistable(self) -> bool:
        return self.anchor_mint is not None


class _Reject(Exception):
    def __init__(self, reason: str, detail: str = "", address: str | None = None) -> None:
        self.reason = reason
        self.detail = detail
        self.address = address
        super().__init__(f"{reason}: {detail}" if detail else reason)


# --------------------------------------------------------------------------- #
# small parsing helpers
# --------------------------------------------------------------------------- #
def _mint_from_relationship(value: object) -> str | None:
    """``relationships.<leg>.data.id`` is ``solana_<mint>``; return the bare mint."""
    if not isinstance(value, dict):
        return None
    data = value.get("data")
    if not isinstance(data, dict):
        return None
    identifier = data.get("id")
    if not isinstance(identifier, str) or not identifier.strip():
        return None
    identifier = identifier.strip()
    prefix, sep, rest = identifier.partition("_")
    if sep and prefix == "solana" and rest:
        return rest
    return identifier


def _dex_from_relationship(value: object) -> str | None:
    if not isinstance(value, dict):
        return None
    data = value.get("data")
    if not isinstance(data, dict):
        return None
    identifier = data.get("id")
    if not isinstance(identifier, str) or not identifier.strip():
        return None
    return identifier.strip()


def _pool_address(attributes: dict, item: dict) -> str | None:
    """Prefer ``attributes.address``; fall back to the resource id's ``solana_`` suffix."""
    address = attributes.get("address")
    if isinstance(address, str) and address.strip():
        return address.strip()
    resource_id = item.get("id")
    if isinstance(resource_id, str):
        _, sep, suffix = resource_id.partition("_")
        if sep and suffix:
            return suffix
    return None


def iso_to_epoch(value: object) -> int | None:
    """Parse an ISO-8601 UTC timestamp (``...Z`` or ``+00:00``) to epoch seconds."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(parsed.timestamp())


def _float_or_none(value: object) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


def _included(body: dict) -> tuple[dict[str, dict], dict[str, dict]]:
    """Index the top-level ``included`` resources: ``{mint: attrs}`` and ``{dex_id: attrs}``."""
    tokens: dict[str, dict] = {}
    dexes: dict[str, dict] = {}
    included = body.get("included")
    if not isinstance(included, list):
        return tokens, dexes
    for resource in included:
        if not isinstance(resource, dict):
            continue
        attributes = resource.get("attributes")
        if not isinstance(attributes, dict):
            continue
        kind = resource.get("type")
        if kind == "token":
            mint = attributes.get("address") or _mint_from_relationship({"data": resource})
            if isinstance(mint, str) and mint:
                tokens[mint] = attributes
        elif kind == "dex":
            identifier = resource.get("id")
            if isinstance(identifier, str):
                dexes[identifier] = attributes
    return tokens, dexes


def _text(value: object) -> str | None:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return None


# --------------------------------------------------------------------------- #
# parsing
# --------------------------------------------------------------------------- #
def parse_item(
    item: object,
    *,
    source: str,
    page_index: int,
    now: int,
    included_tokens: dict[str, dict] | None = None,
    included_dexes: dict[str, dict] | None = None,
) -> PoolRecord:
    """Validate one feed item. Raises :class:`_Reject` with a machine-readable reason."""
    if not isinstance(item, dict):
        raise _Reject("malformed_item", "feed item is not an object")
    attributes = item.get("attributes")
    if not isinstance(attributes, dict):
        raise _Reject("malformed_item", "feed item has no 'attributes' object")

    address = _pool_address(attributes, item)
    if address is None:
        raise _Reject("missing_address", "no attributes.address and no resource id")
    try:
        validate_identifier(address, "pool address")
    except InvalidIdentifier:
        raise _Reject("invalid_address", "not a base58 Solana identifier", address) from None

    created_ts = iso_to_epoch(attributes.get("pool_created_at"))
    if created_ts is None:
        raise _Reject("invalid_created_at", "pool_created_at missing or not ISO-8601", address)
    if created_ts > now + MAX_FUTURE_SKEW:
        raise _Reject("future_created_at", "pool_created_at is in the future", address)

    relationships = item.get("relationships")
    relationships = relationships if isinstance(relationships, dict) else {}

    base_mint = _mint_from_relationship(relationships.get("base_token"))
    if not base_mint:
        raise _Reject("missing_base_token", "relationships.base_token is absent", address)
    try:
        validate_identifier(base_mint, "base mint")
    except InvalidIdentifier:
        raise _Reject("invalid_base_mint", "base_token id is not base58", address) from None

    quote_mint = _mint_from_relationship(relationships.get("quote_token"))
    if quote_mint is not None:
        try:
            validate_identifier(quote_mint, "quote mint")
        except InvalidIdentifier:
            raise _Reject("invalid_quote_mint", "quote_token id is not base58", address) from None

    dex = _dex_from_relationship(relationships.get("dex"))
    if not dex:
        raise _Reject("missing_dex", "relationships.dex is absent", address)

    tokens = included_tokens or {}
    # Symbols come from the side-loaded ``included`` tokens only. When they are absent the
    # columns stay NULL: the display name ("SYM / QUOTE") is not an identity field.
    base_attrs = tokens.get(base_mint) or {}
    quote_attrs = (tokens.get(quote_mint) or {}) if quote_mint else {}

    return PoolRecord(
        address=address,
        dex=dex,
        base_mint=base_mint,
        base_symbol=_text(base_attrs.get("symbol")),
        base_name=_text(base_attrs.get("name")),
        quote_mint=quote_mint,
        quote_symbol=_text(quote_attrs.get("symbol")),
        quote_name=_text(quote_attrs.get("name")),
        created_ts=created_ts,
        reserve_usd=_float_or_none(attributes.get("reserve_in_usd")),
        source=source,
        page_index=page_index,
        volume_h24=_float_or_none(
            attributes.get("volume_usd", {}).get("h24")
            if isinstance(attributes.get("volume_usd"), dict)
            else None
        ),
    )


def parse_page(
    body: dict, *, source: str, page_index: int, now: int
) -> tuple[list[PoolRecord], list[RejectedPool]]:
    """Parse one feed body into validated records plus rejections.

    A body whose ``data`` is not a list is a malformed *response*, not a malformed record, so it
    raises instead of producing rejections (``CoinGeckoOnchain`` has already checked item shape;
    this is the second, independent check).
    """
    data = body.get("data")
    if not isinstance(data, list):
        raise MalformedResponse(f"{source}: 'data' is not a list")
    included_tokens, included_dexes = _included(body)

    records: list[PoolRecord] = []
    rejects: list[RejectedPool] = []
    for item in data:
        try:
            records.append(
                parse_item(
                    item,
                    source=source,
                    page_index=page_index,
                    now=now,
                    included_tokens=included_tokens,
                    included_dexes=included_dexes,
                )
            )
        except _Reject as exc:
            rejects.append(
                RejectedPool(
                    address=exc.address,
                    reason=exc.reason,
                    detail=exc.detail,
                    source=source,
                    page_index=page_index,
                )
            )
    return records, rejects


# --------------------------------------------------------------------------- #
# majors and classification
# --------------------------------------------------------------------------- #
def is_stable_symbol(symbol: str | None) -> bool:
    """Phase 1 §4.2: a known stable symbol, or a short ``USD…`` ticker."""
    text = (symbol or "").strip().upper()
    if not text:
        return False
    if text in STABLE_SYMBOLS:
        return True
    return text.startswith("USD") and len(text) <= 6


def is_major_symbol(symbol: str | None) -> bool:
    text = (symbol or "").strip().upper()
    if not text:
        return False
    return text in MAJOR_SYMBOLS or is_stable_symbol(text)


def build_major_index(records: list[PoolRecord]) -> dict[str, str]:
    """Known mints plus every leg whose side-loaded symbol is a known major/stable ticker.

    Symbol matching is case-insensitive on purpose: ``sol / SOL`` appeared as a pool name in
    Phase 1 and would otherwise slip through as a launch.
    """
    majors = dict(KNOWN_MAJORS)
    for record in records:
        for mint, symbol in (
            (record.base_mint, record.base_symbol),
            (record.quote_mint, record.quote_symbol),
        ):
            if mint and mint not in majors and is_major_symbol(symbol):
                majors[mint] = (symbol or "").strip().upper()
    return majors


def quote_frequency(records: list[PoolRecord]) -> dict[str, int]:
    """How often each mint appears as the quote leg in this batch (Phase 1's heuristic input)."""
    counts: dict[str, int] = {}
    for record in records:
        if record.quote_mint:
            counts[record.quote_mint] = counts.get(record.quote_mint, 0) + 1
    return counts


def frequency_majors(records: list[PoolRecord], majors: dict[str, str]) -> list[str]:
    """Mints that would be majors under the ``>=3 quote legs`` rule. Reported, not applied."""
    return sorted(
        mint
        for mint, count in quote_frequency(records).items()
        if count >= 3 and mint not in majors
    )


def quote_class_of(mint: str | None, symbol: str | None) -> str:
    """``SOL`` / ``STABLE`` / ``OTHER`` for the quote leg (spec §6.1)."""
    ticker = (symbol or "").strip().upper()
    known = KNOWN_MAJORS.get(mint or "", "")
    if mint == SOL_MINT or ticker in ("SOL", "WSOL") or known == "SOL":
        return "SOL"
    if is_stable_symbol(ticker) or is_stable_symbol(known):
        return "STABLE"
    return "OTHER"


def classify(record: PoolRecord, majors: dict[str, str], *, now: int) -> Classification:
    """Phase 1 §4.1/§4.2 + §3 age rule. Deterministic; no symbol matching."""
    base_major = record.base_mint in majors
    quote_major = bool(record.quote_mint and record.quote_mint in majors)
    quote_class = quote_class_of(record.quote_mint, record.quote_symbol)

    if base_major and quote_major:
        return Classification(
            launched_mint=None,
            anchor_mint=record.base_mint,
            direction="none",
            category="major_asset_pair",
            exclusion_reason="both_legs_major",
            quote_class=quote_class,
            token_symbol=record.base_symbol,
            token_name=record.base_name,
        )

    if base_major and not record.quote_mint:
        # The base is a basis asset, so the launch would be the quote leg — which the feed did
        # not give us. Persisting the base as the launched mint would invent a launch.
        return Classification(
            launched_mint=None,
            anchor_mint=None,
            direction="none",
            category=None,
            exclusion_reason=None,
            quote_class=quote_class,
            token_symbol=None,
            token_name=None,
            unresolved_reason="missing_quote_for_major_base",
        )

    if base_major:
        launched_mint = record.quote_mint
        direction = "quote"
        symbol, name = record.quote_symbol, record.quote_name
    else:
        launched_mint = record.base_mint
        direction = "base"
        symbol, name = record.base_symbol, record.base_name

    age_days = (now - record.created_ts) / 86400.0
    if age_days > MAX_LAUNCH_AGE_DAYS:
        category = "other_exclusion"
        reason = "pool_older_than_30d"
    else:
        category = "candidate"
        reason = None

    return Classification(
        launched_mint=launched_mint,
        anchor_mint=launched_mint,
        direction=direction,
        category=category,
        exclusion_reason=reason,
        quote_class=quote_class,
        token_symbol=symbol,
        token_name=name,
    )


__all__ = [
    "PAGE_SIZE",
    "MAX_LAUNCH_AGE_DAYS",
    "MAX_FUTURE_SKEW",
    "KNOWN_MAJORS",
    "STABLE_SYMBOLS",
    "MAJOR_SYMBOLS",
    "SOL_MINT",
    "PoolRecord",
    "RejectedPool",
    "Classification",
    "parse_page",
    "parse_item",
    "iso_to_epoch",
    "build_major_index",
    "quote_frequency",
    "frequency_majors",
    "quote_class_of",
    "classify",
    "is_stable_symbol",
    "is_major_symbol",
]
