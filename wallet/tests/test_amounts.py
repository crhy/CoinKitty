"""Guard the CoinKitty amounts module: exact integer money (10**24 + 128-bit ceiling).

White paper v0.3 §9.1 (kitoshi, unsigned 128-bit amounts), §3.6 (Rain split)
and §11.3 (lottery percent share).  Every contract in the module is pinned
here, including the refusals that stop a float or a fractional kitoshi from
ever touching money.
"""

import unittest

from coinkitty_wallet import amounts
from coinkitty_wallet.amounts import (
    DECIMAL_PLACES,
    KITOSHI_PER_KITTY,
    MAX_KITOSHI,
    AmountError,
)


class ConstantsTest(unittest.TestCase):
    def test_constitutional_constants(self):
        # §9.1: 1 CoinKitty = 10**24 kitoshi, amounts are unsigned 128-bit ints.
        self.assertEqual(KITOSHI_PER_KITTY, 10**24)
        self.assertEqual(MAX_KITOSHI, 2**128 - 1)
        self.assertEqual(DECIMAL_PLACES, 24)

    def test_imports_exposed(self):
        for name in ("kitoshi", "is_kitoshi", "parse_kitoshi", "parse_kitty",
                     "format_kitoshi", "format_kitty", "split_kitty", "percent_of"):
            self.assertTrue(hasattr(amounts, name), name)


class KitoshiTest(unittest.TestCase):
    def test_in_range_int_returned(self):
        self.assertEqual(amounts.kitoshi(0), 0)
        self.assertEqual(amounts.kitoshi(1), 1)
        self.assertEqual(amounts.kitoshi(MAX_KITOSHI), MAX_KITOSHI)
        self.assertEqual(amounts.kitoshi(10**24), 10**24)

    def test_bool_rejected(self):
        # A bool is an int in Python; it is never a valid amount.
        for b in (True, False):
            with self.assertRaises(AmountError) as ctx:
                amounts.kitoshi(b)
            self.assertIn("integer count of kitoshi", str(ctx.exception))

    def test_float_rejected(self):
        # floats are never used for money.
        for f in (1.0, 0.5, float(MAX_KITOSHI), -1.0):
            with self.assertRaises(AmountError) as ctx:
                amounts.kitoshi(f)
            self.assertIn("floats are never used for money", str(ctx.exception))

    def test_negative_rejected(self):
        for v in (-1, -(10**24), -(2**127)):
            with self.assertRaises(AmountError) as ctx:
                amounts.kitoshi(v)
            self.assertIn("cannot be negative", str(ctx.exception))

    def test_overflow_rejected(self):
        for v in (MAX_KITOSHI + 1, 2**128, 10**39):
            with self.assertRaises(AmountError) as ctx:
                amounts.kitoshi(v)
            self.assertIn("exceeds the 128-bit maximum", str(ctx.exception))


class IsKitoshiTest(unittest.TestCase):
    def test_true_only_for_in_range_int(self):
        self.assertTrue(amounts.is_kitoshi(0))
        self.assertTrue(amounts.is_kitoshi(1))
        self.assertTrue(amounts.is_kitoshi(MAX_KITOSHI))

    def test_false_for_bool_and_non_int(self):
        for v in (True, False, 1.0, 0.5, "1", None, [], ()):
            self.assertFalse(amounts.is_kitoshi(v), repr(v))

    def test_false_out_of_range(self):
        self.assertFalse(amounts.is_kitoshi(-1))
        self.assertFalse(amounts.is_kitoshi(MAX_KITOSHI + 1))


class ParseKitoshiTest(unittest.TestCase):
    def test_happy_cases(self):
        self.assertEqual(amounts.parse_kitoshi("0"), 0)
        self.assertEqual(amounts.parse_kitoshi("123"), 123)
        # underscores and a leading plus are accepted.
        self.assertEqual(amounts.parse_kitoshi("1_000"), 1000)
        self.assertEqual(amounts.parse_kitoshi("+42"), 42)
        self.assertEqual(amounts.parse_kitoshi("1_0_0"), 100)
        self.assertEqual(amounts.parse_kitoshi(" 12 "), 12)

    def test_returns_kitoshi_of_int(self):
        # parse_kitoshi is kitoshi(int(s)): a big in-range value round-trips.
        v = str(MAX_KITOSHI)
        self.assertEqual(amounts.parse_kitoshi(v), MAX_KITOSHI)

    def test_bool_and_non_str_rejected(self):
        for v in (True, False, 1, 1.0, None, []):
            with self.assertRaises(AmountError) as ctx:
                amounts.parse_kitoshi(v)
            self.assertIn("given as text", str(ctx.exception))

    def test_non_digit_rejected_including_dot(self):
        # A fractional kitoshi does not exist; "." and other junk are refused.
        for bad in ("", "abc", "1.5", "1.0", ".", "1e3", "0x10", "12.0", "-", "--1"):
            with self.assertRaises(AmountError) as ctx:
                amounts.parse_kitoshi(bad)
            self.assertIn("not a whole number of kitoshi", str(ctx.exception))


class ParseKittyTest(unittest.TestCase):
    def test_happy_cases(self):
        self.assertEqual(amounts.parse_kitty("1"), 10**24)
        # "1.5" -> 1.5 * 10**24 == 15 * 10**23 exactly.
        self.assertEqual(amounts.parse_kitty("1.5"), 15 * 10**23)
        self.assertEqual(amounts.parse_kitty("0.5"), 5 * 10**23)
        self.assertEqual(amounts.parse_kitty(".5"), 5 * 10**23)
        self.assertEqual(amounts.parse_kitty("0.000000000000000000000001"), 1)
        self.assertEqual(amounts.parse_kitty("1_000.5"), 1000 * 10**24 + 5 * 10**23)
        self.assertEqual(amounts.parse_kitty("+2.25"), 225 * 10**22)

    def test_exactly_24_frac_digits_ok(self):
        # 24 fractional digits is the smallest unit (one kitoshi); accepted.
        self.assertEqual(amounts.parse_kitty("0." + "0" * 23 + "1"), 1)

    def test_bool_and_non_str_rejected(self):
        for v in (True, False, 1, 1.0, None, []):
            with self.assertRaises(AmountError) as ctx:
                amounts.parse_kitty(v)
            self.assertIn("given as text", str(ctx.exception))

    def test_empty_and_lone_dot_rejected(self):
        for bad in ("", ".", "1.", "+", " ", "abc"):
            with self.assertRaises(AmountError) as ctx:
                amounts.parse_kitty(bad)
            self.assertIn("not an amount of KITTY", str(ctx.exception))

    def test_too_finerejected_refused_not_rounded(self):
        # More than 24 digits after the point is finer than a kitoshi: refused,
        # never rounded. This is the "no amount silently rounded" proof.
        for bad in ("1." + "0" * 25, "0.0000000000000000000000001", "1.1234567890123456789012345"):
            with self.assertRaises(AmountError) as ctx:
                amounts.parse_kitty(bad)
            msg = str(ctx.exception)
            self.assertIn("finer than", msg)
            self.assertIn("refused", msg)


class FormatKitoshiTest(unittest.TestCase):
    def test_str_of_kitoshi(self):
        self.assertEqual(amounts.format_kitoshi(0), "0")
        self.assertEqual(amounts.format_kitoshi(123), "123")
        self.assertEqual(amounts.format_kitoshi(MAX_KITOSHI), str(MAX_KITOSHI))

    def test_rejects_bad_input(self):
        with self.assertRaises(AmountError):
            amounts.format_kitoshi(True)
        with self.assertRaises(AmountError):
            amounts.format_kitoshi(-1)


class FormatKittyTest(unittest.TestCase):
    def test_whole_when_frac_zero(self):
        self.assertEqual(amounts.format_kitty(10**24), "1")
        self.assertEqual(amounts.format_kitty(2 * 10**24), "2")
        self.assertEqual(amounts.format_kitty(0), "0")

    def test_trailing_zeros_trimmed(self):
        self.assertEqual(amounts.format_kitty(15 * 10**23), "1.5")
        self.assertEqual(amounts.format_kitty(10**24 + 1), "1.000000000000000000000001")
        self.assertEqual(amounts.format_kitty(5 * 10**23), "0.5")

    def test_never_rounds(self):
        # One kitoshi below a whole unit keeps all 24 nines, no rounding up.
        v = 2 * 10**24 - 1
        self.assertEqual(amounts.format_kitty(v), "1.999999999999999999999999")

    def test_group_inserts_only_thin_spaces_no_digit_changes(self):
        THIN = "\u00a0"
        v = 1234567890123 * KITOSHI_PER_KITTY + 5 * 10**23
        plain = amounts.format_kitty(v)
        grouped = amounts.format_kitty(v, group=True)
        # Only U+00A0 separators may have been added; every digit is identical.
        self.assertEqual(grouped.replace(THIN, ""), plain)
        self.assertNotIn(THIN, plain)
        self.assertIn(THIN, grouped)
        # Thin space (U+00A0), never an ordinary space.
        self.assertNotIn(" ", grouped)
        # Grouped whole part groups every three digits.
        whole_part = grouped.partition(".")[0]
        self.assertEqual(whole_part.replace(THIN, ""), "1234567890123")
        # Each group between separators is 3 digits except the leading one.
        groups = whole_part.split(THIN)
        self.assertEqual(len(groups[0]), 1)  # 1234567890123 -> 1,234,567,890,123
        self.assertTrue(all(len(g) == 3 for g in groups[1:]))

    def test_group_matches_manual_formatting(self):
        v = 1234567890 * KITOSHI_PER_KITTY
        self.assertEqual(amounts.format_kitty(v, group=True),
                         "1\u00a0234\u00a0567\u00a0890")


class SplitKittyTest(unittest.TestCase):
    def test_bad_parts_rejected(self):
        for parts in (True, False, 0, -1, 1.5, "2", None):
            with self.assertRaises(AmountError) as ctx:
                amounts.split_kitty(10, parts)
            self.assertIn("cannot split among", str(ctx.exception))

    def test_shares_sum_exactly_back(self):
        # Rain §3.6: no kitoshi created or destroyed.
        for a, n in [(10, 3), (10**24, 7), (MAX_KITOSHI, 5), (0, 3),
                     (1, 4), (5, 5), (2 * 10**24 + 1, 6)]:
            shares = amounts.split_kitty(a, n)
            self.assertEqual(len(shares), n)
            self.assertEqual(sum(shares), a, (a, n))

    def test_shares_differ_by_at_most_one(self):
        for a, n in [(10, 3), (10**24, 7), (1, 4), (3, 7), (0, 3)]:
            shares = amounts.split_kitty(a, n)
            self.assertLessEqual(max(shares) - min(shares), 1, (a, n))

    def test_a_less_than_n_still_exact(self):
        # Fewer kitoshi than recipients: some get one, some get zero.
        shares = amounts.split_kitty(2, 5)
        self.assertEqual(sorted(shares), [0, 0, 0, 1, 1])
        self.assertEqual(sum(shares), 2)

    def test_remainder_distribution(self):
        # base + (1 if i < rem else 0): first `rem` shares get the extra.
        self.assertEqual(amounts.split_kitty(10, 3), (4, 3, 3))
        self.assertEqual(amounts.split_kitty(9, 3), (3, 3, 3))
        self.assertEqual(amounts.split_kitty(1, 3), (1, 0, 0))


class PercentOfTest(unittest.TestCase):
    def test_lottery_share(self):
        # §11.3: lottery share = amount * 2 // 100 (proposed 2%).
        for a in (10**24, MAX_KITOSHI, 999, 0, 1):
            self.assertEqual(amounts.percent_of(a, 2), a * 2 // 100)

    def test_floor_division(self):
        self.assertEqual(amounts.percent_of(100, 2), 2)
        self.assertEqual(amounts.percent_of(99, 2), 1)   # 99*2//100 = 1
        self.assertEqual(amounts.percent_of(10**24 + 50, 1, 3), (10**24 + 50) * 1 // 3)

    def test_bad_numerator_rejected(self):
        for num in (True, False, 1.0, -1, None, "2"):
            with self.assertRaises(AmountError) as ctx:
                amounts.percent_of(100, num)
            self.assertIn("bad percentage numerator", str(ctx.exception))

    def test_bad_denominator_rejected(self):
        for den in (True, False, 0, -1, 1.0, None, "100"):
            with self.assertRaises(AmountError) as ctx:
                amounts.percent_of(100, 2, den)
            self.assertIn("bad percentage denominator", str(ctx.exception))

    def test_numerator_gt_denominator_rejected(self):
        for num, den in [(101, 100), (2, 1), (MAX_KITOSHI, 1)]:
            with self.assertRaises(AmountError) as ctx:
                amounts.percent_of(100, num, den)
            self.assertIn("more than the whole amount", str(ctx.exception))

    def test_rejects_bad_amount(self):
        with self.assertRaises(AmountError):
            amounts.percent_of(True, 2)
        with self.assertRaises(AmountError):
            amounts.percent_of(-1, 2)


class RoundTripTest(unittest.TestCase):
    def test_format_parse_round_trip(self):
        self.assertEqual(amounts.format_kitty(amounts.parse_kitty("1.5")), "1.5")
        self.assertEqual(amounts.format_kitty(amounts.parse_kitty("0.5")), "0.5")
        self.assertEqual(amounts.format_kitty(amounts.parse_kitty("12.34")), "12.34")
        self.assertEqual(amounts.format_kitty(amounts.parse_kitty("123")), "123")

    def test_exactness_no_rounding_on_parse(self):
        # "1.5" parses to an exact integer of kitoshi, not a float.
        v = amounts.parse_kitty("1.5")
        self.assertIsInstance(v, int)
        self.assertEqual(v, 15 * 10**23)
        # And the next-smallest thing (25th digit) is refused, so nothing is rounded.
        with self.assertRaises(AmountError):
            amounts.parse_kitty("1." + "0" * 24 + "1")  # 25 fractional digits


if __name__ == "__main__":
    unittest.main()
