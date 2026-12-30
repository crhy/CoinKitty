"""Tests for the CoinKitty swaps: the simulated demo swap (order book, offers,
states, backend move, UI) and the HTLC core (timeouts, matching, claim, refund,
coin conservation).

White paper v0.3 §11.6: swaps are hash time-locked contracts; the starter locks for
24 hours and the responder for 12, so the starter can always refund safely if the
other side disappears. Wallet spec §3.9: the Swap screen shows the refund countdown
and returns the coins automatically when the timeout passes.
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk, GLib

import random
import unittest
from datetime import datetime, timedelta

from coinkitty_wallet import amounts
from coinkitty_wallet.amounts import MAX_KITOSHI
from coinkitty_wallet.demo_backend import DemoBackend
from coinkitty_wallet.units import ASSETS, BTC, KITTY, KITOSHI_PER_KITTY
from coinkitty_wallet.ui.window import WalletWindow
from coinkitty_wallet.ui.swap_page import NOTE_TEXT
from coinkitty_wallet.swap import (
    COMPLETED,
    DEMO_RATE,
    LOCKED,
    OFFERED,
    REFUNDED,
    RESPONDER_TIMEOUT_HOURS,
    STARTER_TIMEOUT_HOURS,
    STEPS,
    HtlcSwap,
    Offer,
    Party,
    SimulatedSwap,
    SwapError,
    SwapExpired,
    SwapNotReady,
    best_offer,
    demo_order_book,
    quote,
)
from tests.helpers import gtk_available


class SwapLogicTest(unittest.TestCase):
    def test_order_book_within_five_percent(self):
        book = demo_order_book(random.Random(1))
        self.assertEqual(len(book), 4)
        low = DEMO_RATE * 95 // 100
        high = DEMO_RATE * 105 // 100
        for offer in book:
            self.assertGreaterEqual(offer.rate_kitoshi_per_sat, low)
            self.assertLessEqual(offer.rate_kitoshi_per_sat, high)
            self.assertTrue(offer.maker.startswith("Kitty-"))

    def test_best_offer_picks_best_rate(self):
        book = [
            Offer(id="a", sell_asset="BTC", buy_asset="KITTY",
                  rate_kitoshi_per_sat=5 * 10**20, max_sats=10**6, maker="Kitty-aaaa"),
            Offer(id="b", sell_asset="BTC", buy_asset="KITTY",
                  rate_kitoshi_per_sat=6 * 10**20, max_sats=10**6, maker="Kitty-bbbb"),
        ]
        self.assertEqual(best_offer(book, "BTC", 1000).id, "b")
        book2 = [
            Offer(id="c", sell_asset="KITTY", buy_asset="BTC",
                  rate_kitoshi_per_sat=5 * 10**20, max_sats=10**6, maker="Kitty-cccc"),
            Offer(id="d", sell_asset="KITTY", buy_asset="BTC",
                  rate_kitoshi_per_sat=4 * 10**20, max_sats=10**6, maker="Kitty-dddd"),
        ]
        self.assertEqual(best_offer(book2, "KITTY", 10**24).id, "d")

    def test_quote_integer_math_both_ways(self):
        btc_offer = Offer(id="x", sell_asset="BTC", buy_asset="KITTY",
                          rate_kitoshi_per_sat=5 * 10**20, max_sats=10**6, maker="Kitty-xxxx")
        self.assertEqual(quote(btc_offer, "BTC", 1000), 1000 * 5 * 10**20)
        kitty_offer = Offer(id="y", sell_asset="KITTY", buy_asset="BTC",
                            rate_kitoshi_per_sat=5 * 10**20, max_sats=10**6, maker="Kitty-yyyy")
        self.assertEqual(quote(kitty_offer, "KITTY", 10**24), 10**24 // (5 * 10**20))

    def test_simulated_swap_states(self):
        offer = Offer(id="s", sell_asset="BTC", buy_asset="KITTY",
                      rate_kitoshi_per_sat=5 * 10**20, max_sats=10**6, maker="Kitty-ssss")
        swap = SimulatedSwap(offer, "BTC", 1000, 5 * 10**23, 0)
        for t, expected in ((0, 0), (3, 1), (6, 2), (9, 3), (12, 4), (100, 4)):
            self.assertEqual(swap.state(t), STEPS[expected])

    def test_fail_refunds(self):
        offer = Offer(id="s", sell_asset="BTC", buy_asset="KITTY",
                      rate_kitoshi_per_sat=5 * 10**20, max_sats=10**6, maker="Kitty-ssss")
        swap = SimulatedSwap(offer, "BTC", 1000, 5 * 10**23, 0)
        swap.fail()
        self.assertEqual(swap.state(0), "Refunding")
        self.assertEqual(swap.state(24 * 3600 - 1), "Refunding")
        self.assertEqual(swap.state(24 * 3600), "Refunded")
        self.assertEqual(swap.refund_countdown(0), 24 * 3600)
        self.assertEqual(swap.refund_countdown(24 * 3600), 0)

    def test_state_accepts_float_clock(self):
        offer = Offer(id="f", sell_asset="BTC", buy_asset="KITTY",
                      rate_kitoshi_per_sat=5 * 10**20, max_sats=10**6, maker="Kitty-ffff")
        swap = SimulatedSwap(offer, "BTC", 1000, 5 * 10**23, 0)
        self.assertEqual(swap.state(1003.5), "Done")

    def test_apply_swap_all_or_nothing(self):
        backend = DemoBackend.create("/tmp/swap-test.json", random.Random(2))
        start = backend.balance("BTC")
        with self.assertRaises(ValueError):
            backend.apply_swap("BTC", start + 1, "KITTY", 1000)
        self.assertEqual(backend.balance("BTC"), start)
        with self.assertRaises(ValueError):
            backend.apply_swap("BTC", 0, "KITTY", 1000)
        with self.assertRaises(ValueError):
            backend.apply_swap("BTC", True, "KITTY", 1000)
        out, in_txn = backend.apply_swap("BTC", 1000, "KITTY", 5 * 10**23)
        self.assertEqual(backend.balance("BTC"), start - 1000)
        self.assertEqual(out.kind, "send")
        self.assertEqual(in_txn.kind, "receive")
        self.assertEqual(out.counterparty, "Simulated swap")


class SwapUiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not gtk_available():
            raise unittest.SkipTest("GTK init unavailable")
        Adw.init()

    def present(self, window):
        window.content_stack.set_transition_duration(0)
        window.present()
        ctx = GLib.MainContext.default()
        for _ in range(200):
            n = 0
            while ctx.iteration(False):
                n += 1
                if n >= 1000:
                    break

    def test_swap_applies_only_after_done(self):
        backend = DemoBackend.create("/tmp/swap-ui.json", random.Random(3))
        window = WalletWindow(None, backend)
        window.show_page("swap")
        self.present(window)
        swap = window._pages["swap"]
        holder = {"t": 0}
        swap.clock = lambda: holder["t"]
        swap._asset_code = "BTC"
        swap.amount_entry.set_text("0.0001")
        swap._update_form()
        self.assertTrue(swap.swap_button.get_sensitive())
        swap._on_swap_clicked(swap.swap_button)
        holder["t"] = 3
        swap._tick()
        self.assertEqual(backend.balance("BTC"), 150_000)
        holder["t"] = 12
        swap._tick()
        self.assertEqual(backend.balance("BTC"), 150_000 - 10_000)

    def test_swap_float_clock(self):
        backend = DemoBackend.create("/tmp/swap-ui-float.json", random.Random(5))
        window = WalletWindow(None, backend)
        window.show_page("swap")
        self.present(window)
        swap = window._pages["swap"]
        holder = {"t": 1000.7}
        swap.clock = lambda: holder["t"]
        swap._asset_code = "BTC"
        swap.amount_entry.set_text("0.0001")
        swap._update_form()
        self.assertTrue(swap.swap_button.get_sensitive())
        swap._on_swap_clicked(swap.swap_button)
        holder["t"] = 1003.9
        swap._tick()
        self.assertEqual(backend.balance("BTC"), 150_000)
        holder["t"] = 1012.1
        swap._tick()
        self.assertEqual(backend.balance("BTC"), 150_000 - 10_000)

    def test_launch_window_float_clock(self):
        backend = DemoBackend.create("/tmp/launch-ui-float.json", random.Random(6))
        window = WalletWindow(None, backend)
        window.show_page("launch-window")
        self.present(window)
        launch = window._pages["launch-window"]
        launch.clock = lambda: 1000.7
        launch._update_countdown()
        self.assertTrue(launch.countdown_label.get_text())

    def test_vault_float_clock(self):
        backend = DemoBackend.create("/tmp/vault-ui-float.json", random.Random(7))
        backend.create_vault("KITTY", 1000, 4_000_000_000)
        backend.clock = lambda: 1000.7
        window = WalletWindow(None, backend)
        window.show_page("vault")
        self.present(window)
        vault_page = window._pages["vault"]
        vault_page._refresh_vault_rows()
        self.assertIsNotNone(vault_page.vault_list.get_first_child())

    def test_over_balance_insensitive(self):
        backend = DemoBackend.create("/tmp/swap-ui2.json", random.Random(4))
        window = WalletWindow(None, backend)
        window.show_page("swap")
        self.present(window)
        swap = window._pages["swap"]
        swap._asset_code = "BTC"
        swap.amount_entry.set_text("0.002")
        swap._update_form()
        self.assertFalse(swap.swap_button.get_sensitive())

    def _pump(self):
        ctx = GLib.MainContext.default()
        for _ in range(50):
            n = 0
            while ctx.iteration(False):
                n += 1
                if n >= 1000:
                    break

    def test_amount_signal_updates_form(self):
        backend = DemoBackend.create("/tmp/swap-ui-signal.json", random.Random(11))
        window = WalletWindow(None, backend)
        window.show_page("swap")
        self.present(window)
        page = window._pages["swap"]
        page.amount_entry.set_text("2")
        self._pump()
        self.assertTrue(page.summary_label.get_text().startswith("You receive about"))
        self.assertTrue(page.swap_button.get_sensitive())
        page.amount_entry.set_text("abc")
        self._pump()
        self.assertFalse(page.swap_button.get_sensitive())

    def test_step_icons_one_stack_each(self):
        backend = DemoBackend.create("/tmp/swap-ui-icons.json", random.Random(12))
        window = WalletWindow(None, backend)
        window.show_page("swap")
        self.present(window)
        page = window._pages["swap"]
        page._asset_code = "BTC"
        page.amount_entry.set_text("0.0001")
        self._pump()
        page._on_swap_clicked(page.swap_button)
        started = page._swap.started_at
        holder = {"t": float(started)}
        page.clock = lambda: holder["t"]
        for _ in range(20):
            holder["t"] += 0.325
            page._tick()
        self.assertAlmostEqual(holder["t"], float(started) + 6.5, places=3)
        names = []
        for row in page._step_rows:
            stacks = 0
            stack = None

            def descend(widget, depth):
                nonlocal stacks, stack
                if depth > 4:
                    return
                child = widget.get_first_child()
                n = 0
                while child is not None:
                    nxt = child.get_next_sibling()
                    if isinstance(child, Gtk.Stack):
                        stacks += 1
                        stack = child
                    descend(child, depth + 1)
                    child = nxt
                    n += 1
                    if n >= 20:
                        break

            descend(row, 0)
            self.assertEqual(stacks, 1)
            names.append(stack.get_visible_child_name())
        self.assertEqual(names, ["done", "done", "current", "todo", "todo"])

    def test_progress_button_visibility(self):
        backend = DemoBackend.create("/tmp/swap-ui-vis.json", random.Random(13))
        window = WalletWindow(None, backend)
        window.show_page("swap")
        self.present(window)
        page = window._pages["swap"]
        page._asset_code = "BTC"
        page.amount_entry.set_text("0.0001")
        self._pump()
        page._on_swap_clicked(page.swap_button)
        started = page._swap.started_at
        holder = {"t": float(started)}
        page.clock = lambda: holder["t"]
        self.assertFalse(page.done_button.get_visible())
        self.assertTrue(page.fail_button.get_visible())
        holder["t"] = float(started + 12)
        page._tick()
        self.assertTrue(page.done_button.get_visible())
        self.assertFalse(page.fail_button.get_visible())

    def test_done_shows_check_on_every_step(self):
        backend = DemoBackend.create("/tmp/swap-ui-done.json", random.Random(14))
        window = WalletWindow(None, backend)
        window.show_page("swap")
        self.present(window)
        page = window._pages["swap"]
        page._asset_code = "BTC"
        page.amount_entry.set_text("0.0001")
        self._pump()
        page._on_swap_clicked(page.swap_button)
        started = page._swap.started_at
        holder = {"t": float(started)}
        page.clock = lambda: holder["t"]
        holder["t"] = float(started + 12)
        page._tick()
        for stack, _spinner in page.step_icons:
            self.assertEqual(stack.get_visible_child_name(), "done")

    def test_progress_shows_simulated_notice(self):
        backend = DemoBackend.create("/tmp/swap-ui-notice.json", random.Random(15))
        window = WalletWindow(None, backend)
        window.show_page("swap")
        self.present(window)
        page = window._pages["swap"]
        page._asset_code = "BTC"
        page.amount_entry.set_text("0.0001")
        self._pump()
        page._on_swap_clicked(page.swap_button)

        def find_notice(widget, depth):
            if depth > 6:
                return False
            child = widget.get_first_child()
            n = 0
            while child is not None:
                nxt = child.get_next_sibling()
                if isinstance(child, Gtk.Label) and child.get_text() == NOTE_TEXT:
                    return True
                if find_notice(child, depth + 1):
                    return True
                child = nxt
                n += 1
                if n >= 50:
                    break
            return False

        self.assertTrue(find_notice(page.progress_box, 0))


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
