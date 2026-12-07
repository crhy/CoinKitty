"""Guard the never-tested vesting helpers of coinkitty_wallet.vault:
_days_in_month, _time_key and the _Tranche release schedule
(released / available / next_release).

White paper v0.3 §11.7: a vault can release in steps (10% per month) instead of
all at once, and "no one can open a vault early, including you." test_vault.py
reaches add_months / months_between / Vault.deposit only; the three names below
have ZERO refs in the test suite. Pin what the code measures; do not edit
vault.py.
"""

import unittest
from datetime import date, datetime

from coinkitty_wallet.vault import _days_in_month, _time_key, _Tranche


class DaysInMonthTest(unittest.TestCase):
    def test_february_in_a_leap_year_is_29(self):
        self.assertEqual(_days_in_month(2024, 2), 29)

    def test_february_in_a_common_year_is_28(self):
        self.assertEqual(_days_in_month(2023, 2), 28)

    def test_february_in_a_div_400_leap_year_is_29(self):
        self.assertEqual(_days_in_month(2000, 2), 29)

    def test_february_in_a_div_100_non_leap_year_is_28(self):
        self.assertEqual(_days_in_month(1900, 2), 28)

    def test_a_30_day_month_is_30(self):
        self.assertEqual(_days_in_month(2024, 4), 30)


class TimeKeyTest(unittest.TestCase):
    def test_plain_date_has_no_clock_is_zeros(self):
        self.assertEqual(_time_key(date(2024, 1, 1)), (0, 0, 0))

    def test_datetime_keeps_hour_minute_second(self):
        self.assertEqual(_time_key(datetime(2024, 1, 1, 5, 30, 15)), (5, 30, 15))


class TrancheReleasedTest(unittest.TestCase):
    def tranche(self):
        return _Tranche(1000, date(2024, 1, 1), steps=4, step_months=6)

    def test_before_unlock_releases_nothing(self):
        self.assertEqual(self.tranche().released(date(2023, 12, 31)), 0)

    def test_on_the_unlock_date_itself_releases_nothing(self):
        # elapsed 0 months -> step 0, nothing releases on the unlock date.
        self.assertEqual(self.tranche().released(date(2024, 1, 1)), 0)

    def test_partial_step_math_is_amount_times_step_over_steps(self):
        # 12 // 6 = 2 of 4 steps -> 1000 * 2 // 4 = 500.
        self.assertEqual(self.tranche().released(date(2025, 1, 1)), 500)

    def test_full_schedule_caps_at_the_amount(self):
        self.assertEqual(self.tranche().released(date(2026, 1, 1)), 1000)

    def test_single_step_short_circuits_to_the_amount_at_unlock(self):
        t = _Tranche(1000, date(2024, 1, 1), steps=1, step_months=6)
        self.assertEqual(t.released(date(2023, 12, 31)), 0)
        self.assertEqual(t.released(date(2024, 1, 1)), 1000)


class TrancheAvailableTest(unittest.TestCase):
    def test_available_is_released_minus_withdrawn(self):
        t = _Tranche(1000, date(2024, 1, 1), steps=4, step_months=6)
        self.assertEqual(t.available(date(2025, 1, 1)), 500)

    def test_available_does_not_mutate_withdrawn(self):
        t = _Tranche(1000, date(2024, 1, 1), steps=4, step_months=6)
        first = t.available(date(2025, 1, 1))
        second = t.available(date(2025, 1, 1))
        self.assertEqual((first, second), (500, 500))
        self.assertEqual(t.withdrawn, 0)

    def test_available_after_full_schedule_is_the_amount(self):
        t = _Tranche(1000, date(2024, 1, 1), steps=4, step_months=6)
        self.assertEqual(t.available(date(2026, 1, 1)), 1000)


class TrancheNextReleaseTest(unittest.TestCase):
    def test_before_unlock_next_release_is_the_unlock_date(self):
        t = _Tranche(1000, date(2024, 1, 1), steps=4, step_months=6)
        self.assertEqual(t.next_release(date(2023, 12, 31)), date(2024, 1, 1))

    def test_mid_schedule_next_release_is_the_following_step(self):
        t = _Tranche(1000, date(2024, 1, 1), steps=4, step_months=6)
        # at 2025-01-01 two steps have elapsed, so the third releases +6mo later.
        self.assertEqual(t.next_release(date(2025, 1, 1)), date(2025, 7, 1))

    def test_once_all_steps_are_out_next_release_is_none(self):
        t = _Tranche(1000, date(2024, 1, 1), steps=4, step_months=6)
        self.assertIsNone(t.next_release(date(2026, 1, 1)))

    def test_single_step_next_release_is_unlock_then_none(self):
        t = _Tranche(1000, date(2024, 1, 1), steps=1, step_months=6)
        self.assertEqual(t.next_release(date(2023, 1, 1)), date(2024, 1, 1))
        self.assertIsNone(t.next_release(date(2024, 1, 1)))


class MonthEndTrancheTest(unittest.TestCase):
    def tranche(self):
        return _Tranche(1000, date(2024, 1, 31), steps=2, step_months=1)

    def test_day_29_is_still_short_of_a_jan_31_month(self):
        # months_between sees 1 month but the day (29 < 31) clamps it back to 0.
        self.assertEqual(self.tranche().released(date(2024, 2, 29)), 0)

    def test_one_full_month_after_unlock_releases_the_first_step(self):
        self.assertEqual(self.tranche().released(date(2024, 3, 1)), 500)

    def test_before_unlock_next_release_is_the_unlock_date(self):
        self.assertEqual(self.tranche().next_release(date(2024, 1, 15)), date(2024, 1, 31))

    def test_once_all_steps_are_out_next_release_is_none(self):
        self.assertIsNone(self.tranche().next_release(date(2025, 2, 15)))


if __name__ == "__main__":
    unittest.main()
