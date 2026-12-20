import contextlib
import io
import json
import os
import runpy
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from rich._emoji_codes import EMOJI


PROJECT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_DIR))

from helpers.BSSIDApple_pb2 import BSSIDResp  # noqa: E402


SCRIPT = Path(os.environ.get('GEOWIFI_SCRIPT', PROJECT_DIR / 'geowifi.py'))
REMOVED_EMOJI = ['cd', 'ab', 'ox', 'wc', 'cl', 'id', 'sa', 'vs', 'o2', 'on', 'tm']
APPLE_URL = 'https://gs-loc.apple.com/clls/wloc'
BSSIDS = ['00:23:CD:12:34:56', 'AA:BB:CC:DD:EE:FF']
BASE_LATITUDE = 3360981540
BASE_LONGITUDE = -1123456789


def apple_content(bssids):
    """Builds a wloc response body containing one wifi entry per BSSID."""
    response = BSSIDResp()
    for offset, bssid in enumerate(bssids):
        wifi = response.wifi.add()
        wifi.bssid = bssid.lower()
        wifi.location.lat = BASE_LATITUDE + offset
        wifi.location.lon = BASE_LONGITUDE + offset
    # The client skips the 10-byte wloc wrapper before the protobuf payload.
    return b'\x00' * 10 + response.SerializeToString()


class FakeResponse:
    status_code = 200
    text = 'Test Vendor'

    def __init__(self, url, content=b'\0' * 10):
        self.url = url
        self.content = content

    def json(self):
        if 'wigle.net' in self.url:
            return {'success': False, 'message': 'API key required'}
        if 'mylnikov.org' in self.url:
            return {'result': 404, 'desc': 'Object was not found'}
        if 'googleapis.com' in self.url or 'combain.com' in self.url:
            return {'error': {'message': 'API key required'}}
        if 'wifidb.net' in self.url:
            return {'features': []}
        return {}

    def raise_for_status(self):
        return None


class AppleBatchTests(unittest.TestCase):
    def run_cli(self, arguments, apple_bssids=BSSIDS, parse_json=True):
        calls = []
        emoji_values = {name: EMOJI[name] for name in REMOVED_EMOJI}

        def request(url, **kwargs):
            calls.append((url, kwargs))
            if url == APPLE_URL:
                return FakeResponse(url, apple_content(apple_bssids))
            return FakeResponse(url)

        with tempfile.TemporaryDirectory() as temporary_directory:
            previous_cwd = os.getcwd()
            previous_argv = sys.argv
            os.chdir(temporary_directory)
            sys.argv = [str(SCRIPT), *arguments]
            try:
                with mock.patch('requests.get', side_effect=request), \
                        mock.patch('requests.post', side_effect=request), \
                        contextlib.redirect_stdout(io.StringIO()):
                    runpy.run_path(str(SCRIPT), run_name='__main__')
                output_file = next(Path(temporary_directory, 'results').iterdir())
                contents = output_file.read_text()
                return calls, json.loads(contents) if parse_json else contents
            finally:
                EMOJI.update(emoji_values)
                sys.argv = previous_argv
                os.chdir(previous_cwd)

    def apple_posts(self, calls):
        return [kwargs for url, kwargs in calls if url == APPLE_URL]

    def test_multiple_bssids_are_sent_in_one_apple_request(self):
        calls, _ = self.run_cli(['-s', 'bssid', '-o', 'json', *BSSIDS])
        posts = self.apple_posts(calls)

        self.assertEqual(1, len(posts))
        payload = posts[0]['data']
        entries = b''.join(
            b'\x12\x13\n\x11' + bssid.encode() + b'\x18\x00\x20\x01'
            for bssid in BSSIDS
        )
        self.assertTrue(payload.endswith(entries))
        length_offset = len(payload) - len(entries) - 4
        self.assertEqual(struct.pack('>I', len(entries)), payload[length_offset:length_offset + 4])

    def test_large_lists_are_split_into_batches(self):
        bssids = [f'00:00:00:00:00:{index:02X}' for index in range(11)]
        calls, _ = self.run_cli(['-s', 'bssid', '-o', 'json', *bssids], apple_bssids=bssids)
        posts = self.apple_posts(calls)

        self.assertEqual(2, len(posts))
        # 46-byte preamble plus the 4-byte payload length.
        self.assertEqual(25 * 10, len(posts[0]['data']) - 50)
        self.assertEqual(25 * 1, len(posts[1]['data']) - 50)

    def test_single_bssid_payload_matches_the_legacy_request(self):
        calls, _ = self.run_cli(['-s', 'bssid', '-o', 'json', BSSIDS[0]])
        payload = self.apple_posts(calls)[0]['data']

        entry = b'\x12\x13\n\x11' + BSSIDS[0].encode() + b'\x18\x00\x20\x01'
        legacy = (
            b'\x00\x01\x00\x05en_US\x00\x13com.apple.locationd\x00\x0a8.1.12B411'
            b'\x00\x00\x00\x01\x00\x00\x00' + bytes([len(entry)]) + entry
        )
        self.assertEqual(legacy, payload)

    def test_batched_apple_locations_are_mapped_to_their_network(self):
        _, results = self.run_cli(['-s', 'bssid', '-o', 'json', *BSSIDS])
        apple = [result for result in results if result['module'] == 'apple']

        self.assertEqual({bssid.lower() for bssid in BSSIDS}, {result['bssid'].lower() for result in apple})
        for result in apple:
            offset = BSSIDS.index(result['bssid'])
            self.assertAlmostEqual((BASE_LATITUDE + offset) / 1e8, result['latitude'])
            self.assertAlmostEqual((BASE_LONGITUDE + offset) / 1e8, result['longitude'])

    def test_map_output_works_with_multiple_bssids(self):
        _, contents = self.run_cli(['-s', 'bssid', *BSSIDS], parse_json=False)

        self.assertIn('<!DOCTYPE html>', contents)

    def test_missing_apple_entry_only_errors_for_that_network(self):
        _, results = self.run_cli(
            ['-s', 'bssid', '-o', 'json', *BSSIDS], apple_bssids=[BSSIDS[0]]
        )
        apple = {result['bssid']: result for result in results if result['module'] == 'apple'}

        self.assertIn('latitude', apple[BSSIDS[0]])
        self.assertIn('error', apple[BSSIDS[1]])


if __name__ == '__main__':
    unittest.main()
