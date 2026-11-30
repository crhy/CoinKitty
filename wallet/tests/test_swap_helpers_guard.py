"""Guard the never-tested swap helpers of coinkitty_wallet.swap: Party.__post_init__,
HtlcSwap._named and HtlcSwap._deadline_label.

White paper v0.3 §11.6: a party must offer a positive amount; only the two
named swap participants may act, and each side refunds only after their own
timeout (starter 24 h, responder 12 h).  These three helpers enforce exactly
that, and test_swap.py reaches them only through match/claim/refund.  Pin what
the code measures; do not edit swap.py.
"""

import unittest
from datetime import datetime

from coinkitty_wallet import amounts
from coinkitty_wallet.swap import HtlcSwap, Party, SwapError

START = datetime(2026, 11, 29, 12, 0)


def starter_party():
    return Party("alice", "KITTY", 10)


def responder_party():
    return Party("bob", "LTC", 5)


def matched_swap():
    """A swap whose offer alice matched with bob."""
    s = HtlcSwap(starter_party(), START)
    s.match(responder_party(), START)
    return s


class PartyPostInitTest(unittest.TestCase):
    def test_positive_int_amount_kept_as_kitoshi(self):
        # amounts.kitoshi passes an already-exact positive int straight through.
        self.assertEqual(Party("a", "KITTY", 10).amount, 10)

    def test_zero_amount_raises_swap_error(self):
        with self.assertRaises(SwapError) as cm:
            Party("a", "KITTY", 0)
        self.assertEqual(str(cm.exception), "a must offer a positive amount")

    def test_negative_or_str_amount_raises_amount_error_not_swap_error(self):
        # amounts.kitoshi rejects these before the positive check runs; the
        # amounts guard owns that message, so only the exception type is pinned.
        for bad in (-1, "10"):
            with self.assertRaises(amounts.AmountError):
                Party("a", "KITTY", bad)


class NamedTest(unittest.TestCase):
    def test_named_returns_the_party_by_name(self):
        s = matched_swap()
        self.assertIs(s._named("alice"), s.starter)
        self.assertIs(s._named("bob"), s.responder)

    def test_unknown_name_raises_swap_error(self):
        s = matched_swap()
        with self.assertRaises(SwapError) as cm:
            s._named("carol")
        self.assertEqual(str(cm.exception), "unknown swap participant: 'carol'")


class DeadlineLabelTest(unittest.TestCase):
    def test_starter_is_24h_starter_timeout(self):
        s = matched_swap()
        self.assertEqual(s._deadline_label(s.starter), "24h starter timeout")

    def test_responder_is_12h_responder_timeout(self):
        s = matched_swap()
        self.assertEqual(s._deadline_label(s.responder), "12h responder timeout")

    def test_unrelated_party_is_12h_responder_timeout(self):
        s = matched_swap()
        self.assertEqual(s._deadline_label(Party("carol", "X", 1)),
                         "12h responder timeout")


if __name__ == "__main__":
    unittest.main()
