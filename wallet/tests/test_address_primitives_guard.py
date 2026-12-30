"""Guards for the never-tested Bech32m primitives in coinkitty_wallet.address.

The public encode/decode/valid/send_target path runs every address call through
three primitives that no existing test calls directly: `polymod`, `_hrp_values`
and `checksum_values`.  Those three are the correctness core, so they are
pinned here in isolation (white paper v0.3 §11.1, BIP-350).

The invariant this suite pins, from the white paper's checksum:

    for a valid address, polymod(_hrp_values(hrp) + data + checksum_values(data, hrp))
        == BECH32M_CONST

and the last six CHARSET symbols of `encode(data, hrp)` are exactly the six
values `checksum_values(data, hrp)` returns (by CHARSET.index).
"""

import unittest

from coinkitty_wallet import address
from coinkitty_wallet.address import (
    BECH32M_CONST,
    CHECKSUM_LEN,
    CHARSET,
    DEFAULT_PREFIX,
    InvalidAddress,
)

# the BIP-350 spec's own valid Bech32m strings (same set test_address.py uses)
BIP350_VALID = [
    "A1LQFN3A",
    "a1lqfn3a",
    "an83characterlonghumanreadablepartthatcontainsthetheexcludedcharactersbioandnumber11sg7hg6",
    "abcdef1l7aum6echk45nj3s0wdvt2fg8x9yrzpqzd3ryx",
    "split1checkupstagehandshakeupstreamerranterredcaperredlc445v",
    "?1v759aa",
]

# a Bech32m segwit v1 address from the BIP-350 test vectors
BC1P = "bc1p0xlxvlhemja6c4dqv22uapctqupfhlxm9h8z3k2e72q4k9hcz7vqzk5jj0"

# the human-readable part DEFAULT_PREFIX encodes to (its trailing "1" is the separator)
DEFAULT_HRP = DEFAULT_PREFIX[:-1]  # "kitty"


class PolymodGuard(unittest.TestCase):
    """The 5-bit accumulator: rejects out-of-range values, is deterministic."""

    def test_rejects_values_outside_5_bits(self):
        # -1 and 32 are exactly the bounds the task calls out
        with self.assertRaises(InvalidAddress) as cm:
            address.polymod([-1])
        self.assertIn("not a 5-bit value", str(cm.exception))
        with self.assertRaises(InvalidAddress) as cm:
            address.polymod([32])
        self.assertIn("not a 5-bit value", str(cm.exception))

    def test_rejects_any_non_5bit_value_in_a_list(self):
        for bad in (-1, 32, 33, 255, 1 << 20, -1000):
            with self.assertRaises(InvalidAddress):
                address.polymod([1, 2, bad, 3])
            with self.assertRaises(InvalidAddress):
                address.polymod([bad])

    def test_accepts_the_5_bit_boundaries(self):
        self.assertEqual(address.polymod([0]), address.polymod([0]))
        self.assertEqual(address.polymod([31]), address.polymod([31]))

    def test_empty_accumulator_is_the_seed(self):
        # no values folded in: the accumulator is still its 1 seed
        self.assertEqual(address.polymod([]), 1)

    def test_accumulator_is_deterministic_and_stable(self):
        fixed = [1, 2, 3, 4, 5, 6, 7, 8, 9]
        once = address.polymod(fixed)
        # same input, same result, and the input list is not consumed/mutated
        self.assertEqual(once, address.polymod(list(fixed)))
        self.assertEqual(fixed, [1, 2, 3, 4, 5, 6, 7, 8, 9])
        # and a fixed value, so a silent change to the algorithm would be caught
        self.assertEqual(once, 247006287)
        self.assertEqual(address.polymod([1, 1, 0, 2, 2, 3, 3, 0]), 548957580)

    def test_order_matters(self):
        # the accumulator is order-sensitive, not a mere sum
        self.assertNotEqual(address.polymod([1, 2, 3]), address.polymod([3, 2, 1]))


class HrpValuesGuard(unittest.TestCase):
    """The expanded HRP: high bits, zero separator, low bits, ASCII range."""

    def test_default_hrp_expands_to_highs_zero_lows(self):
        self.assertEqual(
            address._hrp_values("kitty1"),
            [3, 3, 3, 3, 3, 1] + [0] + [11, 9, 20, 20, 25, 17],
        )

    def test_shape_is_highs_then_zero_then_lows(self):
        values = address._hrp_values("kitty1")
        # one value per character, one zero separator, one per character again
        self.assertEqual(len(values), 2 * len("kitty1") + 1)
        self.assertEqual(values[len("kitty1")], 0)
        for high, char in zip(values[: len("kitty1")], "kitty1"):
            self.assertEqual(high, ord(char) >> 5)
        for low, char in zip(values[len("kitty1") + 1:], "kitty1"):
            self.assertEqual(low, ord(char) & 31)

    def test_rejects_char_outside_ascii_range(self):
        # ord 0 (below 1) and ord 128 / non-ASCII (above 127) are refused
        for bad in (chr(0), chr(128), chr(233), "\u00e9"):
            with self.assertRaises(InvalidAddress) as cm:
                address._hrp_values("kitty" + bad)
            self.assertIn("human-readable part out of range", str(cm.exception))

    def test_accepts_the_ascii_boundaries(self):
        # ord 1 and ord 127 are the inclusive ends of the accepted range
        self.assertEqual(address._hrp_values(chr(1)), [0, 0, 1])
        self.assertEqual(address._hrp_values(chr(127)), [3, 0, 31])


class ChecksumValuesGuard(unittest.TestCase):
    """The 6 checksum values: length, range, the Bech32m invariant, and consistency."""

    def test_returns_exactly_checksum_len_values_in_range(self):
        for data in ([1, 2, 3], [31] * 8, list(range(32)), address.convertbits(b"hi kitty", 8, 5)):
            values = address.checksum_values(data, DEFAULT_HRP)
            self.assertEqual(len(values), CHECKSUM_LEN)
            for value in values:
                self.assertIn(value, range(32))

    def test_bech32m_invariant_for_default_prefix(self):
        for data in ([1, 2, 3], [31] * 10, list(range(32))):
            values = address.checksum_values(data, DEFAULT_HRP)
            self.assertEqual(
                address.polymod(address._hrp_values(DEFAULT_HRP) + list(data) + values),
                BECH32M_CONST,
            )

    def test_bech32m_invariant_for_bip350_valid_strings(self):
        for text in BIP350_VALID:
            hrp, data = address.decode(text, prefix=None)
            values = address.checksum_values(data, hrp)
            self.assertEqual(
                address.polymod(address._hrp_values(hrp) + list(data) + values),
                BECH32M_CONST,
                text,
            )
            # the primitives agree with the string's own last six symbols
            lowered = text.lower()
            body = lowered[lowered.rfind("1") + 1:]
            self.assertEqual(
                [CHARSET.index(ch) for ch in body[-CHECKSUM_LEN:]],
                values,
                text,
            )

    def test_bech32m_invariant_for_segwit_v1_vector(self):
        hrp, data = address.decode(BC1P, prefix="bc1")
        values = address.checksum_values(data, hrp)
        self.assertEqual(
            address.polymod(address._hrp_values(hrp) + list(data) + values),
            BECH32M_CONST,
        )

    def test_values_match_encode_last_six_symbols(self):
        # encode(data, hrp+"1") appends exactly the checksum_values symbols at its tail
        cases = (
            ([1, 2, 3], "kitty"),
            ([31] * 10, "kitty"),
            (list(range(32)), "kitty"),
            (list(range(32)), "bc"),
            ([1, 2, 3], "split"),
        )
        for data, hrp in cases:
            encoded = address.encode(list(data), hrp + "1")
            values = address.checksum_values(list(data), hrp)
            tail = [CHARSET.index(ch) for ch in encoded[-CHECKSUM_LEN:]]
            self.assertEqual(tail, values, encoded)
            # and feeding them back keeps the accumulator at the Bech32m constant
            self.assertEqual(
                address.polymod(address._hrp_values(hrp) + list(data) + values),
                BECH32M_CONST,
            )


if __name__ == "__main__":
    unittest.main()
