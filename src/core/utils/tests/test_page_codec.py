from unittest import TestCase

from backports import zstd

from core.shared.page_codec import HEADER_SIZE, decode_page, decoded_size, encode_page, is_encoded
from core.shared.parsed_pages import is_page_body


class PageCodecTests(TestCase):
    def test_round_trip_and_header_only_size(self):
        for raw in (b'', b'x', 'Привет'.encode('cp1251'), b'<p>A</p>' * 100_000):
            with self.subTest(length=len(raw)):
                stored = encode_page(raw)
                self.assertTrue(is_encoded(stored))
                self.assertFalse(is_page_body(stored))
                self.assertEqual(decoded_size(stored[:HEADER_SIZE], len(stored)), len(raw))
                self.assertEqual(decode_page(stored), raw)
                self.assertEqual(decode_page(raw), raw)
                self.assertEqual(decoded_size(raw[:HEADER_SIZE], len(raw)), len(raw))

    def test_rejects_bad_checksum_truncation_and_trailing_frame(self):
        stored = encode_page(b'<html>text</html>' * 200)
        changed = stored[:-1] + bytes([stored[-1] ^ 1])
        for invalid in (stored[:-1], changed, stored + stored):
            with self.assertRaises((ValueError, zstd.ZstdError)):
                decode_page(invalid)
