import contextlib
import io
import json
import os
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers.BSSIDApple_pb2 import BSSIDResp
from rich._emoji_codes import EMOJI


PROJECT_DIR = Path(__file__).resolve().parents[1]
SCRIPT = Path(os.environ.get('GEOWIFI_SCRIPT', PROJECT_DIR / 'geowifi.py'))
REMOVED_EMOJI = ['cd', 'ab', 'ox', 'wc', 'cl', 'id', 'sa', 'vs', 'o2', 'on', 'tm']
BSSIDS = ['00:23:CD:12:34:56', '00:23:CD:12:34:57']


def apple_content(entries):
    message = BSSIDResp()
    for bssid, latitude, longitude in entries:
        wifi = message.wifi.add()
        wifi.bssid = bssid
        wifi.location.lat = latitude
        wifi.location.lon = longitude
    return b'\0' * 10 + message.SerializeToString()


class FakeResponse:
    status_code = 200
    text = 'Test Vendor'

    def __init__(self, url, apple_entries):
        self.url = url
        self.content = apple_content(apple_entries) if 'gs-loc.apple.com' in url else b''

    def json(self):
        if 'wigle.net' in self.url:
            return {'success': False, 'message': 'API key required'}
        if 'mylnikov.org' in self.url:
            return {'result': 404, 'desc': 'Object was not found'}
        if 'googleapis.com' in self.url or 'combain.com' in self.url:
            return {'error': {'message': 'API key required'}}
        if 'wifidb.net' in self.url:
            return {'features': []}
        if 'openwifimap.net' in self.url:
            return {'rows': []}
        if 'freifunk-karte.de' in self.url:
            return {'allTheRouters': []}
        return {}

    def raise_for_status(self):
        return None


class AppleBatchTests(unittest.TestCase):
    def run_cli(self, arguments, apple_entries):
        calls = []
        emoji_values = {name: EMOJI[name] for name in REMOVED_EMOJI}

        def request(url, **kwargs):
            calls.append((url, kwargs))
            return FakeResponse(url, apple_entries)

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
                output_files = list(Path(temporary_directory, 'results').iterdir())
                return calls, output_files[0].read_text()
            finally:
                EMOJI.update(emoji_values)
                sys.argv = previous_argv
                os.chdir(previous_cwd)

    @staticmethod
    def apple_calls(calls):
        return [call for call in calls if 'gs-loc.apple.com' in call[0]]

    def test_multiple_bssids_are_sent_in_one_apple_request(self):
        calls, contents = self.run_cli(
            ['-s', 'bssid', '-o', 'json', *BSSIDS],
            [(BSSIDS[0], 3357184400, -1050000000), (BSSIDS[1], -1234567800, 9876543200)],
        )

        apple_calls = self.apple_calls(calls)
        self.assertEqual(1, len(apple_calls))
        payload = apple_calls[0][1]['data']
        for bssid in BSSIDS:
            self.assertIn(bssid.encode(), payload)

        apple_results = {
            result['bssid']: result
            for result in json.loads(contents)
            if result['module'] == 'apple'
        }
        self.assertEqual(33.571844, apple_results[BSSIDS[0]]['latitude'])
        self.assertEqual(-10.5, apple_results[BSSIDS[0]]['longitude'])
        self.assertEqual(-12.345678, apple_results[BSSIDS[1]]['latitude'])
        self.assertEqual(98.765432, apple_results[BSSIDS[1]]['longitude'])

    def test_large_bssid_list_is_split_into_batches(self):
        bssids = [f'00:23:CD:12:34:{index:02X}' for index in range(13)]
        calls, _ = self.run_cli(
            ['-s', 'bssid', '-o', 'json', *bssids],
            [(bssid, 33571844, -105000000) for bssid in bssids],
        )

        self.assertEqual(2, len(self.apple_calls(calls)))

    def test_unresolved_bssid_is_reported_without_dropping_the_others(self):
        _, contents = self.run_cli(
            ['-s', 'bssid', '-o', 'json', *BSSIDS],
            [(BSSIDS[0], 3357184400, -1050000000)],
        )

        apple_results = {
            result['bssid']: result
            for result in json.loads(contents)
            if result['module'] == 'apple'
        }
        self.assertEqual(33.571844, apple_results[BSSIDS[0]]['latitude'])
        self.assertIn('error', apple_results[BSSIDS[1]])


if __name__ == '__main__':
    unittest.main()
