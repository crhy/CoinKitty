"""Guards for coinkitty_wallet.address (white paper v0.3 11.1, BIP-350).

Valid strings first, then every refusal the wallet relies on.
"""

import unittest

from coinkitty_wallet import address
from coinkitty_wallet.address import CHARSET, InvalidAddress

# the BIP-350 spec's own valid Bech32m strings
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


class ValidAddresses(unittest.TestCase):
    """BIP-350 valid strings decode; the module's output round-trips."""

    def test_bip350_spec_strings_decode(self):
        for text in BIP350_VALID:
            hrp, _data = address.decode(text, prefix=None)
            self.assertEqual(hrp, text[: text.rfind("1")].lower())

    def test_bip350_spec_strings_are_valid(self):
        for text in BIP350_VALID:
            self.assertTrue(address.valid(text, prefix=None), text)

    def test_segwit_v1_vector_decodes_under_bc_prefix(self):
        hrp, data = address.decode(BC1P, prefix="bc1")
        self.assertEqual(hrp, "bc")
        self.assertEqual(data[0], 1)  # witness version 1
        self.assertTrue(address.valid(BC1P, prefix="bc1"))

    def test_segwit_v1_payload_decodes_to_key_bytes(self):
        # the witness program is the payload after the witness version
        _hrp, values = address.decode(BC1P, prefix="bc1")
        key = bytes(address.convertbits(list(values)[1:], 5, 8, pad=False))
        self.assertEqual(
            key.hex(),
            "79be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798",
        )

    def test_encode_decode_round_trip(self):
        for payload in (
            [1, 2, 3],
            [31] * 10,
            list(range(32)),
            address.convertbits(b"hello kitty", 8, 5),
        ):
            text = address.encode(payload)
            self.assertTrue(text.startswith("kitty1"))
            hrp, data = address.decode(text)
            self.assertEqual(hrp, "kitty")
            self.assertEqual(data, tuple(payload))

    def test_encode_bytes_decode_bytes_round_trip(self):
        for payload in (b"\x00\x11\x22", b"hello kitty", b"\xff", b"\x7f" * 40):
            text = address.encode_bytes(payload)
            self.assertEqual(address.decode_bytes(text), payload)

    def test_encode_upper_prefix_stays_upper(self):
        text = address.encode([1, 2, 3], prefix="KITTY1")
        self.assertTrue(text.startswith("KITTY1"))
        self.assertEqual(address.decode(text, prefix="KITTY1")[1], (1, 2, 3))


class RefusedAddresses(unittest.TestCase):
    """Every form the wallet must refuse, pinned to its message."""

    def test_single_character_tamper_refused(self):
        text = address.encode_bytes(b"tamper me")
        for pos in (6, 8, 11, len(text) - 2, len(text) - 1):
            for ch in CHARSET:
                if ch == text[pos]:
                    continue
                bad = text[:pos] + ch + text[pos + 1:]
                with self.assertRaises(InvalidAddress) as cm:
                    address.decode(bad)
                self.assertIn("checksum does not match", str(cm.exception))
                self.assertFalse(address.valid(bad))
                break  # one tampered char per position is enough

    def test_valid_bc1_string_refused_under_kitty_prefix(self):
        with self.assertRaises(InvalidAddress) as cm:
            address.decode(BC1P)
        self.assertIn("is not a kitty1 address", str(cm.exception))
        self.assertFalse(address.valid(BC1P))

    def test_valid_kitty_string_refused_under_bc_prefix(self):
        text = address.encode([1, 2, 3])
        with self.assertRaises(InvalidAddress) as cm:
            address.decode(text, prefix="bc1")
        self.assertIn("is not a bc1 address", str(cm.exception))

    def test_mixed_case_refused(self):
        text = address.encode_bytes(b"case test")
        mixed = text[0].upper() + text[1:]
        with self.assertRaises(InvalidAddress) as cm:
            address.decode(mixed)
        self.assertIn("address mixes upper and lower case", str(cm.exception))
        self.assertFalse(address.valid(mixed))

    def test_empty_and_non_text_refused(self):
        with self.assertRaises(InvalidAddress) as cm:
            address.decode("")
        self.assertIn("empty address", str(cm.exception))
        self.assertFalse(address.valid(""))
        for bad in (None, 123, b"kitty1aaaaaa"):
            with self.assertRaises(InvalidAddress) as cm:
                address.decode(bad)
            self.assertIn("address must be text", str(cm.exception))
            self.assertFalse(address.valid(bad))

    def test_no_separator_refused(self):
        for bad in ("kitty", "abcdef", "1"):
            with self.assertRaises(InvalidAddress) as cm:
                address.decode(bad)
            self.assertIn("no separator in the address", str(cm.exception))
            self.assertFalse(address.valid(bad))

    def test_short_body_refused(self):
        with self.assertRaises(InvalidAddress) as cm:
            address.decode("kitty1abcde")
        self.assertIn("too short to hold a checksum", str(cm.exception))
        self.assertFalse(address.valid("kitty1abcde"))

    def test_character_outside_charset_refused(self):
        with self.assertRaises(InvalidAddress) as cm:
            address.decode("kitty1q2p3b4")
        self.assertIn("is not in the Bech32 charset", str(cm.exception))
        self.assertFalse(address.valid("kitty1q2p3b4"))

    def test_long_hrp_refused(self):
        bad = "a" * 91 + "1aaaaaa"
        with self.assertRaises(InvalidAddress) as cm:
            address.decode(bad)
        self.assertIn("human-readable part is longer than 90 characters", str(cm.exception))
        self.assertFalse(address.valid(bad))

    def test_long_address_refused(self):
        bad = "kitty1" + "q" * (address.MAX_LEN - 5)
        with self.assertRaises(InvalidAddress) as cm:
            address.decode(bad)
        self.assertIn("address is longer than 1024 characters", str(cm.exception))
        self.assertFalse(address.valid(bad))


class SendTarget(unittest.TestCase):
    """The send path takes only the canonical lower-case string."""

    def test_returns_canonical_lowercase(self):
        text = address.encode_bytes(b"send me")
        self.assertEqual(address.send_target(text), text)
        self.assertEqual(address.send_target(text.upper()), text)

    def test_refuses_every_refused_form(self):
        text = address.encode_bytes(b"send me")
        tampered = text[:6] + ("q" if text[6] != "q" else "p") + text[7:]
        refused = [
            "",
            None,
            "kitty",
            "kitty1abcde",
            "kitty1q2p3b4",
            "a" * 91 + "1aaaaaa",
            "kitty1" + "q" * address.MAX_LEN,
            (text[0].upper() + text[1:]),
            BC1P,
            tampered,
        ]
        for bad in refused:
            with self.assertRaises(InvalidAddress):
                address.send_target(bad)


if __name__ == "__main__":
    unittest.main()
