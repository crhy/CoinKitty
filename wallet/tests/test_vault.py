"""Guard the time-locked vault module: no one can open a vault early, including you.

White paper v0.3 §11.7: coins in a vault with an unlock date cannot be moved
by anyone, for any reason, until that date — no owner, guardian, governance
vote or admin can open a vault early. §11.8: no confiscation, no admin
reversal. Wallet spec §3.13: a vault may release in steps (10% per month =
steps=10, step_months=1). The caller's identity is a label, never a
permission: owner, guardian, governance and admin all take the SAME path.

Every date below is fixed (date()/datetime() constants, never now()).
"""

import unittest
from datetime import date, datetime

from coinkitty_wallet import amounts
from coinkitty_wallet.amounts import MAX_KITOSHI, AmountError
from coinkitty_wallet.vault import (
    Vault,
    VaultError,
    VaultLocked,
    add_months,
    months_between,
)

UNLOCK = date(2026, 6, 1)


class AddMonthsTests(unittest.TestCase):
    def test_adds_months(self):
        self.assertEqual(add_months(date(2026, 1, 15), 1), date(2026, 2, 15))
        self.assertEqual(add_months(date(2026, 1, 31), 12), date(2027, 1, 31))

    def test_clamps_the_day_at_month_end(self):
        self.assertEqual(add_months(date(2026, 1, 31), 1), date(2026, 2, 28))
        self.assertEqual(add_months(date(2026, 5, 31), 1), date(2026, 6, 30))
        self.assertEqual(add_months(date(2024, 1, 31), 1), date(2024, 2, 29))
        self.assertEqual(add_months(date(2026, 1, 31), 2), date(2026, 3, 31))

    def test_keeps_the_time_of_a_datetime(self):
        self.assertEqual(
            add_months(datetime(2026, 1, 31, 10, 30), 1),
            datetime(2026, 2, 28, 10, 30),
        )

    def test_zero_months_is_the_same_day(self):
        self.assertEqual(add_months(date(2026, 6, 1), 0), date(2026, 6, 1))

    def test_refuses_bad_month_counts(self):
        for bad in (True, False, 1.0, "1", -1):
            with self.subTest(bad=bad):
                with self.assertRaises(VaultError) as cm:
                    add_months(date(2026, 6, 1), bad)
                self.assertIn("bad number of months", str(cm.exception))


class MonthsBetweenTests(unittest.TestCase):
    def test_equal_dates_make_zero_months(self):
        self.assertEqual(months_between(UNLOCK, UNLOCK), 0)

    def test_end_earlier_than_start_is_zero(self):
        self.assertEqual(months_between(UNLOCK, date(2026, 5, 1)), 0)
        self.assertEqual(months_between(UNLOCK, date(2025, 12, 31)), 0)

    def test_counts_whole_calendar_months(self):
        self.assertEqual(months_between(date(2026, 1, 31), date(2026, 3, 1)), 1)
        self.assertEqual(months_between(UNLOCK, date(2026, 7, 1)), 1)
        self.assertEqual(months_between(UNLOCK, date(2027, 4, 1)), 10)

    def test_month_end_clamping_cases(self):
        # the 31st needs a full 31 more days before the month counts
        self.assertEqual(months_between(date(2026, 1, 31), date(2026, 2, 28)), 0)
        self.assertEqual(months_between(date(2026, 1, 31), date(2026, 3, 30)), 1)
        self.assertEqual(months_between(date(2026, 1, 31), date(2026, 3, 31)), 2)

    def test_datetimes_compare_the_clock_too(self):
        start = datetime(2026, 6, 1, 9, 0)
        self.assertEqual(months_between(start, datetime(2026, 7, 1, 8, 59)), 0)
        self.assertEqual(months_between(start, datetime(2026, 7, 1, 9, 0)), 1)


class DepositRefusalTests(unittest.TestCase):
    def test_amounts_delegate_to_the_amounts_module(self):
        bad_amounts = [True, False, 1000.0, "1000", -1, MAX_KITOSHI + 1]
        for bad in bad_amounts:
            with self.subTest(bad=bad):
                with self.assertRaises(AmountError):
                    Vault().deposit(bad, UNLOCK)

    def test_zero_amount_refused(self):
        with self.assertRaises(VaultError) as cm:
            Vault().deposit(0, UNLOCK)
        self.assertIn("a vault holds a positive amount", str(cm.exception))
        with self.assertRaises(VaultError) as cm:
            Vault(0, UNLOCK)  # __init__ takes the same path
        self.assertIn("a vault holds a positive amount", str(cm.exception))

    def test_unlock_date_is_mandatory(self):
        with self.assertRaises(VaultError) as cm:
            Vault().deposit(1000, None)
        self.assertIn("a vault needs an unlock date", str(cm.exception))

    def test_step_months_must_be_whole_positive_months(self):
        for bad in (True, False, 0, -1, 1.0, "1"):
            with self.subTest(bad=bad):
                with self.assertRaises(VaultError) as cm:
                    Vault().deposit(1000, UNLOCK, step_months=bad)
                self.assertIn("step releases need whole months", str(cm.exception))

    def test_steps_must_be_at_least_one_whole_step(self):
        for bad in (True, False, 0, -1, 1.5, "10"):
            with self.subTest(bad=bad):
                with self.assertRaises(VaultError) as cm:
                    Vault().deposit(1000, UNLOCK, steps=bad)
                self.assertIn("releases in at least one step", str(cm.exception))

    def test_deposit_returns_the_locked_total(self):
        vault = Vault()
        self.assertEqual(vault.deposit(700, UNLOCK), 700)
        self.assertEqual(vault.deposit(300, date(2026, 7, 1)), 1000)
        self.assertEqual(vault.locked_total(), 1000)


class EarlyWithdrawTests(unittest.TestCase):
    """§11.7: no caller label is a permission; all four take the same path."""

    def setUp(self):
        self.vault = Vault(1000, UNLOCK, steps=10, step_months=1)

    def test_available_is_zero_before_the_unlock_date(self):
        self.assertEqual(self.vault.available(date(2026, 5, 31)), 0)

    def test_every_caller_label_takes_the_same_path(self):
        for label in ("owner", "guardian", "governance", "admin"):
            with self.subTest(caller=label):
                with self.assertRaises(VaultLocked) as cm:
                    self.vault.withdraw(1, date(2026, 5, 31), caller=label)
                message = str(cm.exception)
                self.assertIn(
                    "no owner, guardian, governance vote or admin", message
                )
                self.assertIn("open a vault early (§11.7)", message)
                self.assertEqual(cm.exception.release_at, UNLOCK)

    def test_default_caller_is_refused_too(self):
        with self.assertRaises(VaultLocked):
            self.vault.withdraw(1, date(2026, 5, 31))

    def test_more_than_released_is_a_plain_vault_error(self):
        # 100 released at 2026-07-01, asking for 101 is not a lock, it's a bad ask
        with self.assertRaises(VaultError) as cm:
            self.vault.withdraw(101, date(2026, 7, 1))
        self.assertNotIsInstance(cm.exception, VaultLocked)
        self.assertIn("the vault has released", str(cm.exception))
        self.assertIn("cannot withdraw", str(cm.exception))

    def test_withdrawing_zero_or_a_bad_amount_is_refused(self):
        with self.assertRaises(VaultError) as cm:
            self.vault.withdraw(0, date(2026, 7, 1))
        self.assertIn("positive amount", str(cm.exception))
        with self.assertRaises(AmountError):
            self.vault.withdraw(1.0, date(2026, 7, 1))
        with self.assertRaises(AmountError):
            self.vault.withdraw(True, date(2026, 7, 1))


class StepLadderTests(unittest.TestCase):
    """10% per month over 10 months releases exactly the deposit, never early."""

    def setUp(self):
        self.vault = Vault(1000, UNLOCK, steps=10, step_months=1)

    def test_one_tenth_at_the_first_month(self):
        self.assertEqual(self.vault.available(date(2026, 7, 1)), 100)

    def test_ladder_reaches_exactly_the_deposit(self):
        boundaries = [
            date(2026, 7, 1), date(2026, 8, 1), date(2026, 9, 1),
            date(2026, 10, 1), date(2026, 11, 1), date(2026, 12, 1),
            date(2027, 1, 1), date(2027, 2, 1), date(2027, 3, 1),
            date(2027, 4, 1),
        ]
        self.assertEqual(
            [self.vault.available(d) for d in boundaries],
            [100, 200, 300, 400, 500, 600, 700, 800, 900, 1000],
        )
        withdrawn = 0
        for d in boundaries:
            step = self.vault.available(d)
            withdrawn += self.vault.withdraw(step, d)
        self.assertEqual(withdrawn, 1000)
        self.assertEqual(self.vault.balance(date(2027, 4, 1)), 0)

    def test_nothing_releases_between_the_steps(self):
        self.assertEqual(self.vault.available(date(2026, 6, 1)), 0)
        self.assertEqual(self.vault.available(date(2026, 6, 30)), 0)
        self.assertEqual(self.vault.available(date(2026, 7, 1)), 100)

    def test_next_release_advances_monthly_then_returns_none(self):
        self.assertEqual(self.vault.next_release(date(2026, 5, 31)), UNLOCK)
        self.assertEqual(self.vault.next_release(date(2026, 7, 1)), date(2026, 8, 1))
        self.assertEqual(self.vault.next_release(date(2027, 3, 1)), date(2027, 4, 1))
        self.assertIsNone(self.vault.next_release(date(2027, 4, 1)))

    def test_balance_drops_only_by_actual_withdrawals(self):
        self.assertEqual(self.vault.balance(date(2026, 7, 1)), 1000)
        self.assertEqual(self.vault.withdraw(100, date(2026, 7, 1)), 100)
        self.assertEqual(self.vault.balance(date(2026, 7, 1)), 900)

    def test_steps_never_round_up(self):
        vault = Vault(1001, UNLOCK, steps=10, step_months=1)
        self.assertEqual(vault.available(date(2026, 7, 1)), 100)  # 1001*1//10
        self.assertEqual(vault.available(date(2027, 4, 1)), 1001)  # 1001*10//10


class TrancheTests(unittest.TestCase):
    """Two deposits release independently and a withdraw spans them."""

    def setUp(self):
        self.vault = Vault(1000, UNLOCK, steps=10, step_months=1)
        self.vault.deposit(500, date(2026, 7, 1))  # second tranche, all at once

    def test_tranches_unlock_on_their_own_dates(self):
        self.assertEqual(self.vault.available(date(2026, 6, 15)), 0)
        self.assertEqual(self.vault.available(date(2026, 7, 1)), 600)  # 100 + 500
        self.assertEqual(self.vault.available(date(2026, 8, 1)), 700)  # 200 + 500

    def test_next_release_is_the_earliest_pending_one(self):
        self.assertEqual(self.vault.next_release(date(2026, 6, 15)), date(2026, 7, 1))

    def test_withdraw_spans_tranches(self):
        self.assertEqual(self.vault.withdraw(300, date(2026, 7, 1)), 300)
        self.assertEqual(self.vault.available(date(2026, 7, 1)), 300)
        self.assertEqual(self.vault.balance(date(2026, 7, 1)), 1200)
        # tranche 1 gave all its 100; tranche 2 gave the other 200
        self.assertEqual(self.vault.withdraw(300, date(2026, 7, 1)), 300)
        with self.assertRaises(VaultError):
            self.vault.withdraw(1, date(2026, 7, 1))

    def test_deposit_counts_every_locked_kitoshi(self):
        self.assertEqual(self.vault.locked_total(), 1500)


class DrainedVaultTests(unittest.TestCase):
    """Withdrawing from a vault that already gave everything must refuse."""

    def test_extra_withdrawal_from_a_drained_vault_refuses(self):
        vault = Vault(100, UNLOCK)
        self.assertEqual(vault.withdraw(100, UNLOCK), 100)
        with self.assertRaises(VaultError) as cm:
            vault.withdraw(1, UNLOCK)
        self.assertNotIsInstance(cm.exception, VaultLocked)
        self.assertIn("no coins left", str(cm.exception))
        self.assertIsNone(vault.next_release(UNLOCK))


if __name__ == "__main__":
    unittest.main()
