"""Guard the CoinKitty HTLC swap module: atomic swaps either both complete or
both sides get their coins back.

White paper v0.3 §11.6: swaps are hash time-locked contracts; the starter locks
for 24 hours and the responder for 12, so the starter can always refund safely
if the other side disappears, and a participant must come back online (or have a
watchtower) to claim before the timeout.  Wallet spec §3.9: the Swap screen
shows the refund countdown and returns the coins automatically when the timeout
passes.  Every contract in wallet/src/coinkitty_wallet/swap.py is pinned here,
including coin conservation: the sum of the two holds always equals coins().
"""

import unittest
from datetime import datetime, timedelta

from coinkitty_wallet import amounts
from coinkitty_wallet.amounts import MAX_KITOSHI
from coinkitty_wallet.swap import (
    COMPLETED,
    LOCKED,
    OFFERED,
    REFUNDED,
    RESPONDER_TIMEOUT_HOURS,
    STARTER_TIMEOUT_HOURS,
    HtlcSwap,
    Party,
    SwapError,
    SwapExpired,
    SwapNotReady,
)

K = amounts.KITOSHI_PER_KITTY
START = datetime(2026, 11, 29, 12, 0)


def starter_party(**kwargs):
    return Party("alice", "KITTY", 3 * K, **kwargs)


def responder_party(**kwargs):
    return Party("bob", "LTC", 5 * K, **kwargs)


def locked_swap(locked_hours=1, starter=None, responder=None):
    """A swap whose offer was matched `locked_hours` after it started."""
    s = HtlcSwap(starter or starter_party(), START)
    s.match(responder or responder_party(), START + timedelta(hours=locked_hours))
    return s


class ConstantsTest(unittest.TestCase):
    def test_proposed_timeouts(self):
        # §11.6 proposed: starter 24 h, responder 12 h.
        self.assertEqual(STARTER_TIMEOUT_HOURS, 24)
        self.assertEqual(RESPONDER_TIMEOUT_HOURS, 12)

    def test_status_names(self):
        self.assertEqual((OFFERED, LOCKED, COMPLETED, REFUNDED),
                         ("offered", "locked", "completed", "refunded"))

    def test_exception_hierarchy(self):
        self.assertTrue(issubclass(SwapError, ValueError))
        self.assertTrue(issubclass(SwapNotReady, SwapError))
        self.assertTrue(issubclass(SwapExpired, SwapError))


class PartyTest(unittest.TestCase):
    def test_defaults_and_fields(self):
        p = Party("alice", "KITTY", 7)
        self.assertEqual((p.name, p.asset, p.amount), ("alice", "KITTY", 7))
        self.assertTrue(p.online)
        self.assertFalse(p.watchtower)

    def test_amount_goes_through_amounts_kitoshi(self):
        # Amount refusals arrive through amounts: bool, float, negative, overflow.
        with self.assertRaises(amounts.AmountError) as cm:
            Party("alice", "KITTY", True)
        self.assertIn("integer count of kitoshi", str(cm.exception))
        with self.assertRaises(amounts.AmountError) as cm:
            Party("alice", "KITTY", 1.5)
        self.assertIn("floats are never used for money", str(cm.exception))
        with self.assertRaises(amounts.AmountError) as cm:
            Party("alice", "KITTY", -1)
        self.assertIn("cannot be negative", str(cm.exception))
        with self.assertRaises(amounts.AmountError) as cm:
            Party("alice", "KITTY", MAX_KITOSHI + 1)
        self.assertIn("128-bit maximum", str(cm.exception))

    def test_zero_amount_refused(self):
        with self.assertRaises(SwapError) as cm:
            Party("alice", "KITTY", 0)
        self.assertIn("alice must offer a positive amount", str(cm.exception))

    def test_max_amount_accepted(self):
        self.assertEqual(Party("alice", "KITTY", MAX_KITOSHI).amount, MAX_KITOSHI)


class InitTest(unittest.TestCase):
    def test_bad_timeout_hours_refused(self):
        a = starter_party()
        for bad in (True, 24.0, "24", None, 0, -12):
            with self.assertRaises(SwapError) as cm:
                HtlcSwap(a, START, starter_timeout_hours=bad)
            self.assertIn("bad starter timeout", str(cm.exception))
            with self.assertRaises(SwapError) as cm:
                HtlcSwap(a, START, responder_timeout_hours=bad)
            self.assertIn("bad responder timeout", str(cm.exception))

    def test_initial_state(self):
        s = HtlcSwap(starter_party(), START)
        self.assertIsNone(s.responder)
        self.assertIsNone(s.responder_deadline)
        # §11.6: the starter deadline is 24 hours after the offer starts.
        self.assertEqual(s.starter_deadline, START + timedelta(hours=24))
        self.assertEqual(s.status, OFFERED)
        self.assertEqual(s.holds, {"alice": 3 * K})
        self.assertEqual(s.progress, ["matching an offer"])

    def test_custom_timeout_hours_are_honoured(self):
        s = HtlcSwap(starter_party(), START, starter_timeout_hours=48,
                     responder_timeout_hours=6)
        self.assertEqual(s.starter_deadline, START + timedelta(hours=48))
        s.match(responder_party(), START + timedelta(hours=1))
        self.assertEqual(s.responder_deadline, START + timedelta(hours=7))


class MatchTest(unittest.TestCase):
    def test_match_sets_deadline_status_and_holds(self):
        locked_at = START + timedelta(hours=1)
        s = HtlcSwap(starter_party(), START)
        s.match(responder_party(), locked_at)
        # §11.6: the responder locks for 12 hours from the match.
        self.assertEqual(s.responder_deadline, locked_at + timedelta(hours=12))
        self.assertEqual(s.status, LOCKED)
        self.assertEqual(s.holds, {"alice": 3 * K, "bob": 5 * K})

    def test_match_progress_lines(self):
        s = locked_swap()
        self.assertEqual(s.progress, [
            "matching an offer",
            f"locking KITTY until {s.starter_deadline}",
            f"locking LTC until {s.responder_deadline}",
            "waiting for confirmations",
        ])

    def test_matching_again_refused(self):
        s = locked_swap()
        with self.assertRaises(SwapError) as cm:
            s.match(responder_party(), START + timedelta(hours=2))
        self.assertIn("swap is already locked", str(cm.exception))
        self.assertIn("cannot be matched again", str(cm.exception))

    def test_self_swap_refused(self):
        s = HtlcSwap(starter_party(), START)
        with self.assertRaises(SwapError) as cm:
            s.match(Party("alice", "LTC", K), START)
        self.assertIn("a party cannot swap with itself", str(cm.exception))

    def test_finished_swaps_cannot_be_matched(self):
        s = locked_swap()
        s.claim(START + timedelta(hours=2))
        with self.assertRaises(SwapError) as cm:
            s.match(responder_party(), START + timedelta(hours=2))
        self.assertIn("swap is already completed", str(cm.exception))
        s = locked_swap()
        s.refund_all(START + timedelta(hours=30))
        with self.assertRaises(SwapError) as cm:
            s.match(responder_party(), START + timedelta(hours=2))
        self.assertIn("swap is already refunded", str(cm.exception))


class ClaimTest(unittest.TestCase):
    def test_unmatched_claim_refused(self):
        s = HtlcSwap(starter_party(), START)
        with self.assertRaises(SwapNotReady) as cm:
            s.claim(START + timedelta(hours=1))
        self.assertIn("no one has matched this offer yet", str(cm.exception))

    def test_claim_swaps_the_holds(self):
        s = locked_swap()
        returned = s.claim(START + timedelta(hours=2))
        # each side now holds what the other side offered
        self.assertEqual(returned, {"alice": 5 * K, "bob": 3 * K})
        self.assertEqual(s.holds, {"alice": 5 * K, "bob": 3 * K})
        self.assertEqual(s.status, COMPLETED)

    def test_claim_progress_lines(self):
        s = locked_swap()
        s.claim(START + timedelta(hours=2))
        self.assertEqual(s.progress[-3:], [
            f"receiving {5 * K} LTC",
            f"receiving {3 * K} KITTY",
            "done",
        ])

    def test_completed_claim_refused(self):
        s = locked_swap()
        s.claim(START + timedelta(hours=2))
        with self.assertRaises(SwapError) as cm:
            s.claim(START + timedelta(hours=3))
        self.assertIn("swap already completed", str(cm.exception))

    def test_expired_claim_refused(self):
        # >= either deadline means only a refund is left (§11.6).
        for now in (START + timedelta(hours=24),      # starter deadline exactly
                    START + timedelta(hours=13),      # responder deadline exactly
                    START + timedelta(hours=40)):
            s = locked_swap()
            with self.assertRaises(SwapExpired) as cm:
                s.claim(now)
            self.assertIn("a timeout has passed", str(cm.exception))
            self.assertEqual(s.status, LOCKED)
            self.assertEqual(s.holds, {"alice": 3 * K, "bob": 5 * K})

    def test_claim_just_before_deadline_succeeds(self):
        # the responder deadline (locked_at + 12 h) is the earlier one here
        s = locked_swap()
        s.claim(s.responder_deadline - timedelta(seconds=1))
        self.assertEqual(s.status, COMPLETED)

    def test_offline_party_without_watchtower_refuses(self):
        s = locked_swap(starter=starter_party(online=False))
        with self.assertRaises(SwapNotReady) as cm:
            s.claim(START + timedelta(hours=2))
        self.assertIn("alice is offline", str(cm.exception))
        self.assertEqual(s.holds, {"alice": 3 * K, "bob": 5 * K})
        self.assertEqual(s.status, LOCKED)
        s = locked_swap(responder=responder_party(online=False))
        with self.assertRaises(SwapNotReady) as cm:
            s.claim(START + timedelta(hours=2))
        self.assertIn("bob is offline", str(cm.exception))

    def test_watchtower_can_claim_for_an_offline_party(self):
        s = locked_swap(starter=starter_party(online=False, watchtower=True),
                        responder=responder_party(online=False, watchtower=True))
        s.claim(START + timedelta(hours=2))
        self.assertEqual(s.status, COMPLETED)

    def test_refunded_swap_cannot_claim(self):
        s = locked_swap()
        s.refund_all(START + timedelta(hours=30))
        with self.assertRaises(SwapError) as cm:
            s.claim(START + timedelta(hours=2))
        self.assertIn("swap already refunded", str(cm.exception))


class RefundTest(unittest.TestCase):
    def test_unknown_participant_refused(self):
        s = locked_swap()
        with self.assertRaises(SwapError) as cm:
            s.refund(START + timedelta(hours=30), "carol")
        self.assertIn("unknown swap participant", str(cm.exception))

    def test_refund_before_any_match_refused(self):
        # The starter's coins never moved, so there is nothing to refund --
        # whether or not their 24 h timeout has passed.
        for now in (START + timedelta(hours=1), START + timedelta(hours=25)):
            s = HtlcSwap(starter_party(), START)
            with self.assertRaises(SwapError) as cm:
                s.refund(now, "alice")
            self.assertIn("coins never moved", str(cm.exception))
            self.assertIn("nothing to refund", str(cm.exception))
            self.assertEqual(s.holds, {"alice": 3 * K})
            self.assertEqual(s.status, OFFERED)

    def test_refund_before_own_deadline_refused(self):
        s = locked_swap()
        with self.assertRaises(SwapError) as cm:
            s.refund(START + timedelta(hours=23), "alice")
        self.assertIn("24h starter timeout", str(cm.exception))
        with self.assertRaises(SwapError) as cm:
            s.refund(START + timedelta(hours=12), "bob")
        self.assertIn("12h responder timeout", str(cm.exception))
        self.assertEqual(s.status, LOCKED)

    def test_refund_at_own_deadline_gives_coins_back(self):
        s = locked_swap()
        self.assertEqual(s.refund(START + timedelta(hours=24), "alice"), 3 * K)
        self.assertEqual(s.holds, {"alice": 3 * K, "bob": 5 * K})
        self.assertEqual(s.progress[-1], f"alice refunded {3 * K} KITTY")
        # one side refunded is not the whole swap refunded
        self.assertEqual(s.status, LOCKED)

    def test_refund_twice_refused(self):
        s = locked_swap()
        s.refund(START + timedelta(hours=24), "alice")
        with self.assertRaises(SwapError) as cm:
            s.refund(START + timedelta(hours=25), "alice")
        self.assertIn("alice already refunded", str(cm.exception))

    def test_both_refunded_sets_refunded(self):
        s = locked_swap()
        self.assertEqual(s.refund(START + timedelta(hours=13), "bob"), 5 * K)
        self.assertEqual(s.status, LOCKED)
        self.assertEqual(s.refund(START + timedelta(hours=24), "alice"), 3 * K)
        self.assertEqual(s.status, REFUNDED)
        self.assertEqual(s.holds, {"alice": 3 * K, "bob": 5 * K})
        with self.assertRaises(SwapError) as cm:
            s.refund(START + timedelta(hours=30), "bob")
        self.assertIn("bob already refunded", str(cm.exception))

    def test_completed_swap_has_nothing_to_refund(self):
        s = locked_swap()
        s.claim(START + timedelta(hours=2))
        for who in ("alice", "bob"):
            with self.assertRaises(SwapError) as cm:
                s.refund(START + timedelta(hours=30), who)
            self.assertIn("swap completed; there is nothing to refund", str(cm.exception))


class RefundAllTest(unittest.TestCase):
    def test_unmatched_restores_starter_hold(self):
        s = HtlcSwap(starter_party(), START)
        self.assertEqual(s.refund_all(START + timedelta(hours=1)),
                         {"alice": 3 * K})
        self.assertEqual(s.status, REFUNDED)
        self.assertEqual(s.holds, {"alice": 3 * K})

    def test_matched_refunds_both_sides(self):
        s = locked_swap()
        self.assertEqual(s.refund_all(START + timedelta(hours=30)),
                         {"alice": 3 * K, "bob": 5 * K})
        self.assertEqual(s.status, REFUNDED)
        self.assertEqual(s.holds, {"alice": 3 * K, "bob": 5 * K})

    def test_matched_refund_all_before_deadlines_refused(self):
        s = locked_swap()
        with self.assertRaises(SwapError) as cm:
            s.refund_all(START + timedelta(hours=2))
        self.assertIn("24h starter timeout", str(cm.exception))
        self.assertEqual(s.status, LOCKED)
        self.assertEqual(s.holds, {"alice": 3 * K, "bob": 5 * K})


class SettleTest(unittest.TestCase):
    def test_settles_by_claiming_when_reachable(self):
        s = locked_swap()
        self.assertEqual(s.settle(START + timedelta(hours=2)),
                         {"alice": 5 * K, "bob": 3 * K})
        self.assertEqual(s.status, COMPLETED)

    def test_settle_keeps_holds_when_a_party_is_not_ready(self):
        s = locked_swap(responder=responder_party(online=False))
        self.assertEqual(s.settle(START + timedelta(hours=2)),
                         {"alice": 3 * K, "bob": 5 * K})
        self.assertEqual(s.status, LOCKED)
        self.assertEqual(s.holds, {"alice": 3 * K, "bob": 5 * K})

    def test_settle_refunds_all_when_expired(self):
        # §3.9 background sweep: the timeout passed, return the coins.
        s = locked_swap()
        self.assertEqual(s.settle(START + timedelta(hours=30)),
                         {"alice": 3 * K, "bob": 5 * K})
        self.assertEqual(s.status, REFUNDED)

    def test_settle_unmatched_is_not_ready(self):
        s = HtlcSwap(starter_party(), START)
        self.assertEqual(s.settle(START + timedelta(hours=30)), {"alice": 3 * K})
        self.assertEqual(s.status, OFFERED)

    def test_settle_after_offline_then_expiry_refunds(self):
        # offline past the timeouts: the expiry refuses first, then refunds.
        s = locked_swap(responder=responder_party(online=False))
        self.assertEqual(s.settle(START + timedelta(hours=30)),
                         {"alice": 3 * K, "bob": 5 * K})
        self.assertEqual(s.status, REFUNDED)


class RefundCountdownTest(unittest.TestCase):
    def test_unmatched_shows_only_the_starter(self):
        s = HtlcSwap(starter_party(), START)
        self.assertEqual(s.refund_countdown(START), {"alice": 24.0})

    def test_matched_shows_both_side_hours(self):
        s = locked_swap(locked_hours=1)
        self.assertEqual(s.refund_countdown(START + timedelta(hours=1)),
                         {"alice": 23.0, "bob": 12.0})

    def test_countdown_clamps_at_zero(self):
        s = locked_swap()
        self.assertEqual(s.refund_countdown(START + timedelta(hours=40)),
                         {"alice": 0.0, "bob": 0.0})


class CoinsTest(unittest.TestCase):
    def test_coins_before_and_after_match(self):
        s = HtlcSwap(starter_party(), START)
        self.assertEqual(s.coins(), 3 * K)
        s.match(responder_party(), START + timedelta(hours=1))
        self.assertEqual(s.coins(), 3 * K + 5 * K)

    def test_conservation_through_a_completed_swap(self):
        s = locked_swap()
        returned = s.claim(START + timedelta(hours=2))
        self.assertEqual(sum(returned.values()), s.coins())
        self.assertEqual(sum(s.holds.values()), s.coins())

    def test_conservation_through_refund_all(self):
        s = locked_swap()
        returned = s.refund_all(START + timedelta(hours=30))
        self.assertEqual(sum(returned.values()), s.coins())
        self.assertEqual(sum(s.holds.values()), s.coins())

    def test_conservation_after_a_partial_refund(self):
        s = locked_swap()
        s.refund(START + timedelta(hours=24), "alice")
        self.assertEqual(sum(s.holds.values()), s.coins())

    def test_conservation_after_settle_sweep(self):
        s = locked_swap(responder=responder_party(online=False))
        returned = s.settle(START + timedelta(hours=30))
        self.assertEqual(sum(returned.values()), s.coins())
        self.assertEqual(sum(s.holds.values()), s.coins())


if __name__ == "__main__":
    unittest.main()
