"""Guard the never-tested refund path itself: ClaimablePayment._refund.

The entry points that reach the shared `_refund` helper -- claim, expire,
cancel, settle -- are already pinned by test_payments.py, but nothing pins
what the helper itself returns and mutates: the (back_to_sender, share)
split, the strict CANCELLED-vs-EXPIRED boundary, the escrow zeroing and the
lottery-pool share source (white paper v0.3 §11.3/§11.4).

§11.3: an unclaimed payment returns amount - amount*2//100 to the sender and
amount*2//100 to the Launch Window lottery pool; cancellations and
expirations are treated the same way.  §11.4 names the pool source
"claimable-payment:<recipient>".

Like test_payments.py, this is pure Python (.address + .amounts only): no
GTK, no network, no display, in-memory objects only.  Every instant below is
a fixed datetime()/timedelta(), never now().
"""

import unittest
from datetime import datetime, timedelta

from coinkitty_wallet import address, amounts
from coinkitty_wallet.payments import (
    CANCELLED,
    CLAIMED,
    DEFAULT_EXPIRY_DAYS,
    EXPIRED,
    ClaimablePayment,
    LotteryPool,
    PaymentError,
)

K = amounts.KITOSHI_PER_KITTY

# a valid recipient: bech32m, prefix "kitty1" (address.encode_bytes -> send_target)
RECIPIENT = address.encode_bytes(b"alice")

CREATED = datetime(2026, 1, 1)
AMOUNT = 1000 * K  # 1000 CoinKitty, exact kitoshi


def payment(amount=AMOUNT, *, created_at=CREATED, expiry_days=DEFAULT_EXPIRY_DAYS, pool=None):
    """A well-formed pending claimable payment."""
    return ClaimablePayment(
        RECIPIENT, amount, created_at=created_at, expiry_days=expiry_days, pool=pool
    )


class RefundSplitTests(unittest.TestCase):
    def test_refund_returns_amount_minus_share_plus_share(self):
        # one second before the expiry: the (back_to_sender, share) split is
        # (amount - share, share) -- the share never appears twice.
        p = payment(pool=LotteryPool())
        self.assertEqual(p.lottery_share, 20 * K)  # LOTTERY_SHARE percent of 1000 K
        self.assertEqual(
            p._refund(p.expires_at - timedelta(seconds=1)),
            (980 * K, 20 * K),
        )

    def test_refund_zeroes_escrow_and_funds_the_pool(self):
        p = payment(pool=LotteryPool())
        p._refund(p.expires_at - timedelta(seconds=1))
        self.assertEqual(p.escrow, 0)
        self.assertEqual(p.pool.total, 20 * K)

    def test_pool_source_is_named_after_the_payment(self):
        # §11.4: pool source string is exactly "claimable-payment:<recipient>".
        p = payment(pool=LotteryPool())
        p._refund(p.expires_at - timedelta(seconds=1))
        self.assertEqual(
            p.pool.sources,
            [(f"claimable-payment:{RECIPIENT}", 20 * K)],
        )
        self.assertEqual(
            p.pool.sources,
            [("claimable-payment:kitty1v9kxjcm9sq3mpd", 20 * K)],
        )

    def test_refund_conserves_the_full_amount(self):
        # nothing else can make coins disappear: sender refund + share == amount.
        p = payment(pool=LotteryPool())
        back_to_sender, share = p._refund(p.expires_at - timedelta(seconds=1))
        self.assertEqual(back_to_sender + share, p.amount)


class RefundBoundaryTests(unittest.TestCase):
    def test_one_second_before_expiry_is_a_cancellation(self):
        p = payment()
        p._refund(p.expires_at - timedelta(seconds=1))
        self.assertEqual(p.status, CANCELLED)

    def test_exactly_at_expiry_is_an_expiration(self):
        # the boundary is strict: now == expires_at is already the expiry.
        p = payment()
        self.assertEqual(
            p._refund(p.expires_at),
            (980 * K, 20 * K),
        )
        self.assertEqual(p.status, EXPIRED)
        self.assertEqual(p.escrow, 0)


class RefusedRefundTests(unittest.TestCase):
    def test_refund_of_an_already_cancelled_payment_refused(self):
        p = payment(pool=LotteryPool())
        p._refund(p.expires_at - timedelta(seconds=1))
        with self.assertRaises(PaymentError) as cm:
            p._refund(p.expires_at)
        self.assertEqual(
            str(cm.exception), "payment is already cancelled; it cannot be refunded"
        )

    def test_refused_refund_changes_nothing_after_a_cancellation(self):
        p = payment(pool=LotteryPool())
        p._refund(p.expires_at - timedelta(seconds=1))
        with self.assertRaises(PaymentError):
            p._refund(p.expires_at)
        self.assertEqual(p.status, CANCELLED)
        self.assertEqual(p.escrow, 0)
        self.assertEqual(p.pool.total, 20 * K)
        self.assertEqual(p.pool.sources, [(f"claimable-payment:{RECIPIENT}", 20 * K)])

    def test_refund_of_an_already_claimed_payment_refused(self):
        p = payment(pool=LotteryPool())
        p.claim(CREATED + timedelta(days=1))
        with self.assertRaises(PaymentError) as cm:
            p._refund(p.expires_at)
        self.assertEqual(
            str(cm.exception), "payment is already claimed; it cannot be refunded"
        )

    def test_refused_refund_changes_nothing_after_a_claim(self):
        p = payment(pool=LotteryPool())
        p.claim(CREATED + timedelta(days=1))
        with self.assertRaises(PaymentError):
            p._refund(p.expires_at)
        self.assertEqual(p.status, CLAIMED)
        self.assertEqual(p.escrow, 0)
        self.assertEqual(p.pool.total, 0)
        self.assertEqual(p.pool.sources, [])


class SharedPoolAccountingTests(unittest.TestCase):
    def test_two_refunds_into_one_pool_add_the_share_once_per_payment(self):
        pool = LotteryPool()
        first = payment(pool=pool)
        second = payment(pool=pool)
        first._refund(first.expires_at - timedelta(seconds=1))
        second._refund(second.expires_at - timedelta(seconds=1))
        self.assertEqual(pool.total, 40 * K)
        self.assertEqual(
            pool.sources,
            [
                (f"claimable-payment:{RECIPIENT}", 20 * K),
                (f"claimable-payment:{RECIPIENT}", 20 * K),
            ],
        )


if __name__ == "__main__":
    unittest.main()
