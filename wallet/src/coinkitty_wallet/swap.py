"""Swap logic: a simulated atomic swap over the demo backend.

There is no real Bitcoin or KittyChain yet, so a swap is SIMULATED: the steps
are walked in plain language and the balance move is applied only when the
simulation reaches "Done". No real coins ever move. Money is always an ``int``
count of the asset's smallest unit; the rate is an ``int`` count of KITTY's
smallest unit (kitoshi) per one sat.

Atomic swaps are hash time-locked contracts (white paper v0.3 §11.6): "Either both
sides complete or both sides get their coins back. Neither party can take the
other's coins."  The party who starts the swap locks for 24 hours, the responder
for 12, so the starter can always refund safely if the other side disappears.
Wallet spec §3.9: when anything goes wrong the Swap screen shows the refund
countdown and returns the coins automatically when the timeout passes.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta

from . import amounts
from .units import KITOSHI_PER_KITTY

# Demo price: 2,000 sats per KITTY -> kitoshi of KITTY per 1 sat.
DEMO_RATE = KITOSHI_PER_KITTY // 2000

STEPS = ["Matching an offer", "Locking your coins",
         "Waiting for confirmations", "Receiving", "Done"]

_ASSETS = ("KITTY", "BTC")


@dataclass
class Offer:
    id: str
    sell_asset: str
    buy_asset: str
    rate_kitoshi_per_sat: int
    max_sats: int
    maker: str


def _other_asset(asset: str) -> str:
    """The asset on the other side of a KITTY<->BTC swap."""
    if asset == "KITTY":
        return "BTC"
    if asset == "BTC":
        return "KITTY"
    raise ValueError(f"unknown asset {asset!r}")


def _is_money(value: object) -> bool:
    """True for a positive int that is not a bool (True is an int in Python)."""
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def demo_order_book(rng) -> list[Offer]:
    """Four offers around the demo price, each within +/-5%, makers "Kitty-<4 hex>".

    Two offers sell KITTY (buy BTC) and two sell BTC (buy KITTY). ``rate_kitoshi_per_sat``
    is kitoshi of KITTY per one sat; ``max_sats`` is the most sats the maker will fill.
    """
    book: list[Offer] = []
    for index in range(4):
        sell = "KITTY" if index % 2 == 0 else "BTC"
        buy = _other_asset(sell)
        percent = rng.randint(-5, 5)
        rate = DEMO_RATE * (100 + percent) // 100
        maker = f"Kitty-{rng.randbytes(2).hex()}"
        book.append(Offer(
            id=uuid.uuid4().hex,
            sell_asset=sell,
            buy_asset=buy,
            rate_kitoshi_per_sat=rate,
            max_sats=1_000_000,
            maker=maker,
        ))
    return book


def quote(offer: Offer, sell_asset: str, amount: int) -> int:
    """Units of the buy asset received for ``amount`` of ``sell_asset`` (integer math).

    BTC->KITTY: ``amount_sats * rate`` kitoshi. KITTY->BTC: ``amount_kitoshi // rate`` sats.
    """
    if sell_asset == "BTC":
        return amount * offer.rate_kitoshi_per_sat
    if sell_asset == "KITTY":
        return amount // offer.rate_kitoshi_per_sat
    raise ValueError(f"unknown asset {sell_asset!r}")


def _can_fill(offer: Offer, sell_asset: str, amount: int) -> bool:
    """True when the maker has enough sats on offer to fill ``amount`` of ``sell_asset``."""
    if sell_asset == "BTC":
        return amount <= offer.max_sats
    if sell_asset == "KITTY":
        return amount // offer.rate_kitoshi_per_sat <= offer.max_sats
    raise ValueError(f"unknown asset {sell_asset!r}")


def best_offer(book: list[Offer], sell_asset: str, amount: int) -> Offer | None:
    """The offer that fills ``amount`` of ``sell_asset`` and returns the most, or None.

    "Best for the seller" means the highest :func:`quote` among offers that can fill
    the amount, which is the highest rate when selling BTC and the lowest when selling KITTY.
    """
    best: Offer | None = None
    best_receive = -1
    for offer in book:
        if offer.sell_asset != sell_asset:
            continue
        if not _can_fill(offer, sell_asset, amount):
            continue
        received = quote(offer, sell_asset, amount)
        if received > best_receive:
            best_receive = received
            best = offer
    return best


class SimulatedSwap:
    """A simulated atomic swap: walks :data:`STEPS` every 3 s of simulated time."""

    def __init__(self, offer: Offer, sell_asset: str, amount: int, receive: int,
                 started_at: int, refund_after: int = 24 * 3600) -> None:
        self.offer = offer
        self.sell_asset = sell_asset
        self.amount = amount
        self.receive = receive
        self.started_at = started_at
        self.refund_after = refund_after
        self._failed = False

    def fail(self) -> None:
        """Mark the swap as failed: it refunds instead of completing."""
        self._failed = True

    def state(self, now: int) -> str:
        """The current step name, advancing one step every 3 s from ``started_at``.

        Once :meth:`fail` was called, returns "Refunding" until
        ``started_at + refund_after`` and "Refunded" after that.
        """
        now = int(now)
        if self._failed:
            if now >= self.started_at + self.refund_after:
                return "Refunded"
            return "Refunding"
        index = min((now - self.started_at) // 3, len(STEPS) - 1)
        return STEPS[index]

    def refund_countdown(self, now: int) -> int:
        """Seconds until the refund fires (0 when there is no refund or it is done)."""
        now = int(now)
        if not self._failed:
            return 0
        return max(0, self.started_at + self.refund_after - now)


__all__ = [
    "STARTER_TIMEOUT_HOURS",
    "RESPONDER_TIMEOUT_HOURS",
    "SwapError",
    "SwapNotReady",
    "SwapExpired",
    "Party",
    "HtlcSwap",
]

#: §11.6 proposed timeouts, in hours
STARTER_TIMEOUT_HOURS = 24
RESPONDER_TIMEOUT_HOURS = 12

OFFERED = "offered"
LOCKED = "locked"
COMPLETED = "completed"
REFUNDED = "refunded"


class SwapError(ValueError):
    """Raised for any swap step this wallet refuses to take."""


class SwapNotReady(SwapError):
    """Raised when a participant is offline, so the swap cannot be claimed."""


class SwapExpired(SwapError):
    """Raised when a timeout has passed, so the swap can only be refunded."""


@dataclass
class Party:
    """One side of a swap: what they offer, and whether they are reachable."""

    name: str
    asset: str
    amount: int
    online: bool = True
    watchtower: bool = False

    def __post_init__(self) -> None:
        self.amount = amounts.kitoshi(self.amount)
        if self.amount <= 0:
            raise SwapError(f"{self.name} must offer a positive amount")


class HtlcSwap:
    """One swap offer, its responder, its two timeouts, and its outcome."""

    def __init__(
        self,
        starter: Party,
        started_at,
        *,
        starter_timeout_hours: int = STARTER_TIMEOUT_HOURS,
        responder_timeout_hours: int = RESPONDER_TIMEOUT_HOURS,
    ) -> None:
        for label, hours in (("starter", starter_timeout_hours), ("responder", responder_timeout_hours)):
            if isinstance(hours, bool) or not isinstance(hours, int) or hours <= 0:
                raise SwapError(f"bad {label} timeout: {hours!r}")
        self.starter = starter
        self.responder: Party | None = None
        self.started_at = started_at
        self.starter_deadline = started_at + timedelta(hours=starter_timeout_hours)
        self.responder_timeout_hours = responder_timeout_hours
        self.responder_deadline = None  # set when someone answers the offer
        self.status = OFFERED
        #: coins each side holds from this swap; each starts holding their own
        self.holds = {starter.name: starter.amount}
        self.refunded: set[str] = set()
        self.progress: list[str] = ["matching an offer"]

    def match(self, responder: Party, locked_at) -> None:
        """The responder accepts the offer and locks their side for 12 hours."""
        if self.status != OFFERED:
            raise SwapError(f"swap is already {self.status}; it cannot be matched again")
        if responder.name == self.starter.name:
            raise SwapError("a party cannot swap with itself")
        self.responder = responder
        self.responder_deadline = locked_at + timedelta(hours=self.responder_timeout_hours)
        self.holds[responder.name] = responder.amount
        self.status = LOCKED
        self.progress += [
            f"locking {self.starter.asset} until {self.starter_deadline}",
            f"locking {responder.asset} until {self.responder_deadline}",
            "waiting for confirmations",
        ]

    def claim(self, now) -> dict[str, int]:
        """Complete the swap: each side receives the other's coins.

        A participant must be back online before their timeout, or run a watchtower
        that claims for them (§11.6).  If either side is unreachable, nothing moves.
        """
        if self.status == COMPLETED:
            raise SwapError("swap already completed")
        if self.status == REFUNDED:
            raise SwapError("swap already refunded; its coins are back")
        if self.responder is None:
            raise SwapNotReady("no one has matched this offer yet")
        if now >= self.starter_deadline or now >= self.responder_deadline:
            raise SwapExpired(
                "a timeout has passed, so the swap can no longer complete: "
                "both sides get their coins back (§11.6)"
            )
        for party in (self.starter, self.responder):
            if not (party.online or party.watchtower):
                raise SwapNotReady(
                    f"{party.name} is offline: a participant must come back online "
                    "to claim before the timeout"
                )
        self.holds[self.starter.name] = self.responder.amount
        self.holds[self.responder.name] = self.starter.amount
        self.status = COMPLETED
        self.progress += [
            f"receiving {self.responder.amount} {self.responder.asset}",
            f"receiving {self.starter.amount} {self.starter.asset}",
            "done",
        ]
        return dict(self.holds)

    def refund(self, now, who: str) -> int:
        """Give one side their own coins back, once their own timeout has passed.

        The starter locks for 24 hours and the responder for 12, so the starter
        can always refund safely if the other side disappears (§11.6).
        """
        party = self._named(who)
        if self.status == COMPLETED:
            raise SwapError("swap completed; there is nothing to refund")
        if party.name in self.refunded:
            raise SwapError(f"{party.name} already refunded")
        if self.responder is None:
            raise SwapError(
                "no one matched this offer, so the starter's coins never moved: "
                "there is nothing to refund"
            )
        deadline = self.starter_deadline if party is self.starter else self.responder_deadline
        if now < deadline:
            raise SwapError(
                f"{party.name} may refund only after their own timeout "
                f"({self._deadline_label(party)})"
            )
        self.holds[party.name] = party.amount
        self.refunded.add(party.name)
        if self.responder is not None and len(self.refunded) == 2:
            self.status = REFUNDED
        self.progress += [f"{party.name} refunded {party.amount} {party.asset}"]
        return party.amount

    def refund_all(self, now) -> dict[str, int]:
        """A swap that cannot complete returns both sides' coins."""
        if self.responder is None:
            self.holds[self.starter.name] = self.starter.amount
            self.status = REFUNDED
            return dict(self.holds)
        self.refund(now, self.starter.name)
        self.refund(now, self.responder.name)
        return dict(self.holds)

    def settle(self, now) -> dict[str, int]:
        """The background sweep the wallet runs for every unfinished swap.

        It claims if both sides are reachable in time, otherwise it refunds
        whoever is allowed to refund (§3.9: "returns the coins automatically
        when the timeout passes").
        """
        try:
            return self.claim(now)
        except SwapNotReady:
            return dict(self.holds)
        except SwapExpired:
            return self.refund_all(now)

    def refund_countdown(self, now) -> dict[str, float]:
        """Hours until each side may refund -- the countdown the Swap screen shows."""
        out: dict[str, float] = {}
        for party, deadline in ((self.starter, self.starter_deadline), (self.responder, self.responder_deadline)):
            if party is None or deadline is None:
                continue
            out[party.name] = max(0.0, (deadline - now).total_seconds() / 3600)
        return out

    def _named(self, who: str) -> Party:
        for party in (self.starter, self.responder):
            if party is not None and who == party.name:
                return party
        raise SwapError(f"unknown swap participant: {who!r}")

    def _deadline_label(self, party: Party) -> str:
        return "24h starter timeout" if party is self.starter else "12h responder timeout"

    def coins(self) -> int:
        """Total coins inside the swap: conserved whatever happens to it."""
        if self.responder is None:
            return self.starter.amount
        return self.starter.amount + self.responder.amount
