import json
import unittest

from backend.mobster.video_provider_admission import verify_peer, peer_refresh_hint, verify_archive

UID = '7a7a7a7a-1234-4123-8123-123456789abc'
ORIGIN = 'https://media.example.org'
URL = ORIGIN + '/videos/watch/' + UID
HIT = {'url': URL, 'provider_video_uuid': UID}


def metadata(**changes):
    data = {'uuid': UID, 'url': URL, 'name': 'Ocean currents',
            'isLocal': True, 'nsfw': False, 'isLive': False,
            'state': {'id': 1}, 'privacy': {'id': 1},
            'licence': {'id': 1}, 'thumbnailPath': '/static/thumb.jpg',
            'duration': 180}
    data.update(changes)
    return data


class ProviderAdmissionTests(unittest.TestCase):
    def verify(self, data, robots=b'User-agent: *\nDisallow:'):
        calls = []
        def fetcher(url, origin, size, **kwargs):
            calls.append(url)
            return robots if url.endswith('/robots.txt') else json.dumps(data).encode()
        record = verify_peer(HIT, fetcher=fetcher, sleeper=lambda _: None)
        return record, calls

    def test_independent_public_api_record(self):
        record, calls = self.verify(metadata())
        self.assertEqual(record[1], URL)
        self.assertEqual(record[4], 'Ocean currents')
        self.assertEqual(calls, [ORIGIN+'/robots.txt', ORIGIN+'/api/v1/videos/'+UID])

    def test_private_unlicensed_mature_stale_or_wrong_identity(self):
        for changes in ({'nsfw': True}, {'nsfw': None}, {'privacy': {'id': 2}},
                        {'licence': {'id': 0}}, {'isLocal': False},
                        {'isLive': True}, {'state': {'id': 2}}, {'duration': 0},
                        {'isFamilyFriendly': False}, {'uuid': 'invalid'},
                        {'url': ORIGIN+'/videos/watch/other'},
                        {'thumbnailPath': '//other.example.org/file.jpg'}):
            with self.subTest(changes=changes):
                self.assertIsNone(self.verify(metadata(**changes))[0])

    def test_renewal_identity_is_bound_to_original_instance(self):
        api = ORIGIN+'/api/v1/videos/'+UID
        self.assertEqual(peer_refresh_hint(URL, api), HIT)
        self.assertEqual(peer_refresh_hint(ORIGIN+'/w/abcd1234', api)['provider_video_uuid'], UID)
        for endpoint in (api+'?token=private', api+'#fragment', api.replace(ORIGIN, 'https://other.example.org'),
                         api+'/extra', api.replace(UID, 'invalid')):
            self.assertIsNone(peer_refresh_hint(URL, endpoint))
        self.assertIsNone(peer_refresh_hint(ORIGIN+'/videos/watch/not-the-id', api))

    def test_robots_denial_blocks_api(self):
        record, calls = self.verify(metadata(), b'User-agent: *\nDisallow: /api/')
        self.assertIsNone(record)
        self.assertEqual(calls, [ORIGIN+'/robots.txt'])



class ArchiveAdmissionTests(unittest.TestCase):
    def verify(self, *, changes=None, files=None, url='https://archive.org/details/ocean-test', robots=b'User-agent: *\nDisallow:'):
        meta = {'identifier': 'ocean-test', 'mediatype': 'movies', 'title': 'Ocean currents',
                'licenseurl': 'https://creativecommons.org/licenses/by/4.0/'}
        meta.update(changes or {})
        data = {'metadata': meta, 'files': files if files is not None else [
            {'name': 'movie.mp4', 'length': '180.25'}]}
        calls = []
        def fetcher(target, origin, size, **kwargs):
            calls.append(target)
            return robots if target.endswith('/robots.txt') else json.dumps(data).encode()
        return verify_archive({'url': url}, fetcher=fetcher, sleeper=lambda _: None), calls

    def test_public_metadata_verified_without_fetching_media(self):
        record, calls = self.verify()
        self.assertEqual(record[4], 'Ocean currents')
        self.assertEqual(record[6], 180)
        self.assertEqual(calls, ['https://archive.org/robots.txt',
                                 'https://archive.org/metadata/ocean-test'])

    def test_verified_archive_description_is_bounded_publisher_metadata(self):
        record,_=self.verify(changes={'description':'Glaciers shape valleys'})
        self.assertEqual(record[10],'Glaciers shape valleys')
        record,_=self.verify(changes={'description':'x'*1025})
        self.assertIsNone(record[10])

    def test_public_metadata_does_not_require_media_reuse_license(self):
        for license_url in (None, 'https://creativecommons.org/licenses/by-nc/4.0/'):
            with self.subTest(license_url=license_url):
                record, calls = self.verify(changes={'licenseurl': license_url})
                self.assertEqual(record[4], 'Ocean currents')
                self.assertEqual(len(calls), 2)

    def test_reject_restricted_wrong_identity_or_nonmovie(self):
        for changes in ({'access-restricted-item': 'true'},
                        {'identifier': 'other'}, {'mediatype': 'texts'}, {'private': True}):
            with self.subTest(changes=changes):
                self.assertIsNone(self.verify(changes=changes)[0])
        for files in ([], [{'name': 'book.pdf', 'length': '180'}],
                      [{'name': 'movie.mp4', 'length': '180', 'private': 'true'}],
                      [{'name': 'a.mp4', 'length': '180'}, {'name': 'b.mp4', 'length': '400'}]):
            self.assertIsNone(self.verify(files=files)[0])

    def test_reject_noncanonical_url_and_robots_denial(self):
        for url in ('https://archive.org/details/..', 'https://archive.org/details/ocean-test?x=1',
                    'https://other.example.org/details/ocean-test'):
            self.assertEqual(self.verify(url=url), (None, []))
        self.assertEqual(self.verify(robots=b'User-agent: *\nDisallow: /metadata/'),
                         (None, ['https://archive.org/robots.txt']))


if __name__ == '__main__':
    unittest.main()
