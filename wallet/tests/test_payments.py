"""Guard the claimable-payment module: an unclaimed payment always returns the
coins minus the 2% lottery share.

White paper v0.3 §11.3: to pay someone who has NOT activated an account the
sender creates a claimable payment (recipient, amount, expiry default 30 days,
maximum 365); the coins sit in protocol-held escrow.  If the payment is not
claimed -- expired, or cancelled before the claim -- the sender gets it back
MINUS a lottery share (2%) that goes to the Launch Window lottery pool (§11.8).
"Treating cancellations and expirations the same way means no one can dodge the
share by cancelling at the last minute."

So the refund is always amount - amount*2//100 to the sender and
amount*2//100 to the pool, the share floored (never rounded up).  Nothing else
can make coins disappear.  This is the module's first suite: it is pure Python
(imports only .address + .amounts), so no GTK, network or display.

Every instant below is a fixed datetime()/timedelta(), never now().
"""

import unittest
from datetime import datetime, timedelta

from coinkitty_wallet import address, amounts
from coinkitty_wallet.payments import (
    CANCELLED,
    CLAIMED,
    DEFAULT_EXPIRY_DAYS,
    EXPIRED,
    LOTTERY_SHARE,
    MAX_EXPIRY_DAYS,
    PENDING,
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


class ConstantsTests(unittest.TestCase):
    def test_proposed_expiry_and_share(self):
        # §11.3: expiry default 30 days, maximum 365; lottery share 2%.
        self.assertEqual(DEFAULT_EXPIRY_DAYS, 30)
        self.assertEqual(MAX_EXPIRY_DAYS, 365)
        self.assertEqual(LOTTERY_SHARE, (2, 100))

    def test_status_names(self):
        self.assertEqual(
            (PENDING, CLAIMED, EXPIRED, CANCELLED),
            ("pending", "claimed", "expired", "cancelled"),
        )

    def test_payment_error_is_a_value_error(self):
        self.assertTrue(issubclass(PaymentError, ValueError))


class ConstructorRefusalTests(unittest.TestCase):
    def test_zero_amount_refused(self):
        with self.assertRaises(PaymentError) as cm:
            payment(amount=0)
        self.assertIn("a claimable payment must carry some coins", str(cm.exception))

    def test_negative_amount_refused_by_amounts(self):
        # the amount path is amounts.kitoshi: negatives arrive through it.
        with self.assertRaises(amounts.AmountError):
            payment(amount=-1)

    def test_expiry_must_be_a_whole_number_of_days(self):
        for bad in (True, False, 30.0, "30", None):
            with self.subTest(bad=bad):
                with self.assertRaises(PaymentError) as cm:
                    payment(expiry_days=bad)
                self.assertIn("expiry must be a whole number of days", str(cm.exception))

    def test_expiry_outside_one_to_max_refused(self):
        for bad in (0, -1, MAX_EXPIRY_DAYS + 1, 366):
            with self.subTest(bad=bad):
                with self.assertRaises(PaymentError) as cm:
                    payment(expiry_days=bad)
                self.assertIn(
                    f"expiry must be between 1 and {MAX_EXPIRY_DAYS} days", str(cm.exception)
                )

    def test_activated_recipient_must_use_an_ordinary_transfer(self):
        with self.assertRaises(PaymentError) as cm:
            ClaimablePayment(RECIPIENT, AMOUNT, created_at=CREATED, recipient_activated=True)
        message = str(cm.exception)
        self.assertIn("already activated", message)
        self.assertIn("ordinary transfer", message)
        self.assertIn("§11.2", message)

    def test_valid_payment_starts_pending_in_full_escrow(self):
        p = payment()
        self.assertEqual(p.status, PENDING)
        self.assertEqual(p.escrow, AMOUNT)
        self.assertEqual(p.recipient, address.send_target(RECIPIENT))
        self.assertEqual(p.expires_at, CREATED + timedelta(days=DEFAULT_EXPIRY_DAYS))

    def test_expiry_days_sets_the_deadline(self):
        p = payment(expiry_days=MAX_EXPIRY_DAYS)
        self.assertEqual(p.expires_at, CREATED + timedelta(days=MAX_EXPIRY_DAYS))


class LotteryShareTests(unittest.TestCase):
    def test_share_is_two_percent_floored(self):
        p = payment()
        # §11.8: the share the sender agreed to, floored not rounded up.
        self.assertEqual(p.lottery_share, 20 * K)
        num, den = LOTTERY_SHARE
        self.assertEqual(p.lottery_share, amounts.percent_of(AMOUNT, num, den))
        self.assertEqual(p.lottery_share, AMOUNT * 2 // 100)

    def test_share_never_rounds_up(self):
        # 199 kitoshi -> 3, not 4: the fraction is dropped, never carried up.
        p = payment(amount=199)
        self.assertEqual(p.lottery_share, 3)
        self.assertEqual(p.lottery_share, 199 * 2 // 100)


class ClaimTests(unittest.TestCase):
    def test_claim_before_expiry_pays_the_full_amount(self):
        p = payment()
        self.assertEqual(p.claim(CREATED + timedelta(days=10)), AMOUNT)
        self.assertEqual(p.status, CLAIMED)
        self.assertEqual(p.escrow, 0)

    def test_claim_just_before_expiry_succeeds(self):
        p = payment()
        self.assertEqual(p.claim(p.expires_at - timedelta(seconds=1)), AMOUNT)
        self.assertEqual(p.status, CLAIMED)

    def test_claim_at_expiry_refunds_then_raises(self):
        # now >= expires_at: it first refunds (paying the share) then refuses.
        pool = LotteryPool()
        p = payment(pool=pool)
        with self.assertRaises(PaymentError) as cm:
            p.claim(p.expires_at)
        self.assertIn(
            "payment expired before the claim; the sender got the refund", str(cm.exception)
        )
        self.assertEqual(p.status, EXPIRED)
        self.assertEqual(p.escrow, 0)
        self.assertEqual(pool.total, 20 * K)  # the share was paid before the refusal

    def test_claim_after_expiry_refunds_then_raises(self):
        p = payment()
        with self.assertRaises(PaymentError) as cm:
            p.claim(CREATED + timedelta(days=31))
        self.assertIn("payment expired before the claim", str(cm.exception))
        self.assertEqual(p.status, EXPIRED)

    def test_claim_on_a_claimed_payment_refused(self):
        p = payment()
        p.claim(CREATED + timedelta(days=1))
        with self.assertRaises(PaymentError) as cm:
            p.claim(CREATED + timedelta(days=2))
        self.assertIn("already claimed", str(cm.exception))
        self.assertIn("cannot be claimed", str(cm.exception))

    def test_claim_on_a_cancelled_payment_refused(self):
        p = payment()
        p.cancel(CREATED + timedelta(days=1))
        with self.assertRaises(PaymentError) as cm:
            p.claim(CREATED + timedelta(days=2))
        self.assertIn("already cancelled", str(cm.exception))
        self.assertIn("cannot be claimed", str(cm.exception))


class RefundLadderTests(unittest.TestCase):
    def test_expire_returns_exact_kitoshi_numbers(self):
        pool = LotteryPool()
        p = payment(pool=pool)
        # (back_to_sender, share) == (980 CoinKitty, 20 CoinKitty)
        self.assertEqual(
            p.expire(CREATED + timedelta(days=31)), (980 * K, 20 * K)
        )
        self.assertEqual(p.status, EXPIRED)
        self.assertEqual(p.escrow, 0)

    def test_pool_funded_once_with_recipient_source(self):
        pool = LotteryPool()
        p = payment(pool=pool)
        p.expire(CREATED + timedelta(days=31))
        source = f"claimable-payment:{p.recipient}"
        self.assertEqual(pool.sources, [(source, 20 * K)])  # add_share called once
        self.assertEqual(pool.total, 20 * K)

    def test_cancel_and_expire_are_identical_apart_from_status(self):
        pool_a, pool_b = LotteryPool(), LotteryPool()
        a = payment(pool=pool_a)
        b = payment(pool=pool_b)
        # cancel well before the expiry still pays the whole share
        refund_cancel = a.cancel(CREATED + timedelta(days=10))
        refund_expire = b.expire(CREATED + timedelta(days=31))
        self.assertEqual(refund_cancel, refund_expire)  # identical ladder
        self.assertEqual((a.status, b.status), (CANCELLED, EXPIRED))
        self.assertEqual(a.escrow, 0)
        self.assertEqual(b.escrow, 0)
        self.assertEqual(pool_a.total, pool_b.total)

    def test_cancel_before_expiry_still_pays_the_share(self):
        pool = LotteryPool()
        p = payment(pool=pool)
        back, share = p.cancel(CREATED + timedelta(days=1))
        self.assertEqual((back, share), (980 * K, 20 * K))
        self.assertEqual(pool.total, 20 * K)

    def test_refund_on_a_non_pending_payment_refused(self):
        p = payment()
        p.claim(CREATED + timedelta(days=1))
        for method in (p.expire, p.cancel):
            with self.assertRaises(PaymentError) as cm:
                method(CREATED + timedelta(days=31))
            self.assertIn("already claimed", str(cm.exception))
            self.assertIn("cannot be refunded", str(cm.exception))

    def test_two_payments_share_one_pool_additively(self):
        pool = LotteryPool()
        a = ClaimablePayment(RECIPIENT, 1000 * K, created_at=CREATED, pool=pool)
        b = ClaimablePayment(RECIPIENT, 500 * K, created_at=CREATED, pool=pool)
        a.expire(CREATED + timedelta(days=31))
        b.expire(CREATED + timedelta(days=31))
        # 20 CoinKitty + 10 CoinKitty, two separate sources
        self.assertEqual(pool.total, 30 * K)
        self.assertEqual(len(pool.sources), 2)
        self.assertEqual(
            [share for _src, share in pool.sources], [20 * K, 10 * K]
        )

    def test_default_pool_is_private_to_the_payment(self):
        p = payment()
        p.expire(CREATED + timedelta(days=31))
        self.assertEqual(p.pool.total, 20 * K)


class SettleTests(unittest.TestCase):
    def test_settle_returns_zero_while_pending_and_not_expired(self):
        p = payment()
        self.assertEqual(p.settle(CREATED + timedelta(days=1)), (0, 0))
        self.assertEqual(p.status, PENDING)
        self.assertEqual(p.escrow, AMOUNT)

    def test_settle_refunds_exactly_once_past_the_expiry(self):
        pool = LotteryPool()
        p = payment(pool=pool)
        self.assertEqual(p.settle(CREATED + timedelta(days=31)), (980 * K, 20 * K))
        self.assertEqual(p.status, EXPIRED)
        self.assertEqual(p.escrow, 0)
        self.assertEqual(pool.total, 20 * K)
        # a second sweep cannot double-pay the sender
        self.assertEqual(p.settle(CREATED + timedelta(days=32)), (0, 0))
        self.assertEqual(pool.total, 20 * K)

    def test_settle_before_the_expiry_is_a_no_op(self):
        p = payment()
        self.assertEqual(p.settle(p.expires_at - timedelta(seconds=1)), (0, 0))
        self.assertEqual(p.status, PENDING)

    def test_settle_after_a_claim_is_a_no_op(self):
        p = payment()
        p.claim(CREATED + timedelta(days=1))
        self.assertEqual(p.settle(CREATED + timedelta(days=31)), (0, 0))
        self.assertEqual(p.status, CLAIMED)


if __name__ == "__main__":
    unittest.main()
