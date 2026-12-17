import json,unittest
from unittest.mock import patch
from engine.context.subtitles.catalogs import Catalogs,SubtitleError

class CatalogTests(unittest.TestCase):
    def test_no_network_permission_by_default_even_with_key(self):
        catalog=Catalogs(request=self.request,api_key='test')
        for name in ('gestdown','opensubtitles'):
            with self.subTest(name=name),self.assertRaises(SubtitleError) as error:
                catalog.search(self.payload(name))
            self.assertEqual((error.exception.status,error.exception.code),(403,'catalog_not_allowed'))
        self.assertFalse(self.calls)
        self.assertFalse(any(p['allowed'] or p['available'] for p in catalog.providers()))

    def test_only_configured_adapter_can_search_or_download(self):
        catalog=Catalogs(request=self.request,allowed=['gestdown'],api_key='test')
        with self.assertRaises(SubtitleError):
            catalog.search(self.payload('opensubtitles'))
        self.assertFalse(self.calls)
        item=catalog.search(self.payload())['items'][0]
        other=Catalogs(request=self.request)
        other.candidates.update(catalog.candidates)
        self.calls.clear()
        with self.assertRaises(SubtitleError) as error:other.download(item['candidate_id'])
        self.assertEqual(error.exception.code,'catalog_not_allowed')
        self.assertFalse(self.calls)

    def test_download_stays_with_selected_provider_even_when_both_allowed(self):
        def response(url,**kwargs):
            if url.endswith('/download'):return b'{"link":"https://api.gestdown.info/file.srt"}'
            return self.request(url,**kwargs)
        catalog=Catalogs(request=response,allowed=['gestdown','opensubtitles'],api_key='test')
        item=catalog.search(self.payload('opensubtitles'))['items'][0]
        with self.assertRaises(SubtitleError):catalog.download(item['candidate_id'])
        self.assertFalse(any('gestdown' in url for url,_ in self.calls))

    def test_malformed_catalog_data_is_a_controlled_failure(self):
        for raw in (b'{"shows":[null]}',b'{"shows":"wrong"}',b'{"shows":[{"name":42}]}',
                    b'{"shows":[{"name":"Example Show","id":"x"}],"other":NaN}'):
            catalog=Catalogs(request=lambda *a,**kw:raw,allowed=['gestdown'])
            with self.subTest(data=raw),self.assertRaises(SubtitleError) as error:catalog.search(self.payload())
            self.assertEqual(error.exception.code,'catalog_invalid_response')
            self.assertFalse(catalog.candidates)

    def test_invalid_remote_ids_are_not_converted_to_download_candidates(self):
        for field,value in [('id',None),('id',False),('subtitleId',False),('subtitleId',None)]:
            def malformed(url,**kwargs):
                result=json.loads(self.request(url,**kwargs))
                if field=='id' and 'shows' in result:result['shows'][0][field]=value
                elif 'matchingSubtitles' in result:result['matchingSubtitles'][0][field]=value
                return json.dumps(result).encode()
            self.calls.clear()
            catalog=Catalogs(request=malformed,allowed=['gestdown'])
            with self.subTest(field=field,value=value):
                with self.assertRaises(SubtitleError) as error:catalog.search(self.payload())
                self.assertEqual(error.exception.code,'catalog_invalid_response')
                self.assertFalse(catalog.candidates)
                self.assertEqual(len(self.calls),1 if field=='id' else 2)

    def setUp(self):self.calls=[]
    def payload(self,catalog='gestdown'):
        return dict(catalog=catalog,title='Example Show',season=1,episode=2,languages=['en'])
    def request(self,url,**kwargs):
        self.calls.append((url,kwargs))
        if '/shows/search/' in url:return json.dumps(dict(shows=[dict(id='abc123',name='Example Show')])).encode()
        if '/subtitles/get/' in url:return json.dumps(dict(episode=dict(season=1,number=2,show='Example Show'),matchingSubtitles=[
            dict(subtitleId='complete123',version='WEB',completed=True),dict(subtitleId='partial',completed=False)])).encode()
        if '/subtitles/download/' in url:return b'1\n00:00:01,000 --> 00:00:02,000\nHello.\n'
        if '/subtitles?' in url:return json.dumps(dict(data=[dict(attributes=dict(language='en',release='WEB',feature_details=dict(title='Example Show',season_number=1,episode_number=2),files=[dict(file_id=42,file_name='episode.srt')]))])).encode()
        if url.endswith('/download'):return json.dumps(dict(link='https://dl.opensubtitles.com/one.srt',file_name='one.srt')).encode()
        if url=='https://dl.opensubtitles.com/one.srt':return b'1\n00:00:01,000 --> 00:00:02,000\nHello.\n'
        raise AssertionError(url)

    def test_gestdown_search_selection_download_and_public_metadata(self):
        catalog=Catalogs(allowed=['gestdown','opensubtitles'],request=self.request);result=catalog.search(self.payload())
        self.assertEqual(result['status'],'found');self.assertEqual(len(result['items']),1)
        item=result['items'][0];self.assertEqual(item['language'],'en');self.assertEqual(item['episode'],2)
        self.assertNotIn('download_url',item)
        raw,suffix,metadata=catalog.download(item['candidate_id'])
        self.assertIn(b'Hello',raw);self.assertEqual(suffix,'.srt');self.assertEqual(metadata['provider'],'gestdown')
        with self.assertRaises(SubtitleError):catalog.download('f'*32)

    def test_no_matches_is_distinct_from_busy_and_rate_limit(self):
        empty=Catalogs(allowed=['gestdown','opensubtitles'],request=lambda *_a,**_k:b'{"shows":[]}')
        self.assertEqual(empty.search(self.payload())['status'],'empty')
        for status,code in [(423,'catalog_busy'),(429,'catalog_rate_limit'),(503,'catalog_unavailable')]:
            def fail(*_a,**_k):raise SubtitleError('Отказ каталога.',status,code)
            with self.subTest(status=status),self.assertRaises(SubtitleError) as error:Catalogs(allowed=['gestdown','opensubtitles'],request=fail).search(self.payload())
            self.assertEqual(error.exception.code,code)

    def test_wrong_episode_or_show_is_not_a_match(self):
        def wrong(url,**kwargs):
            value=self.request(url,**kwargs)
            if '/subtitles/get/' in url:value=value.replace(b'"number": 2',b'"number": 9')
            return value
        self.assertEqual(Catalogs(allowed=['gestdown','opensubtitles'],request=wrong).search(self.payload())['items'],[])

    def test_opensubtitles_key_is_required_and_never_forwarded_to_download_host(self):
        with patch.dict('os.environ',{},clear=True),self.assertRaises(SubtitleError) as error:Catalogs(allowed=['gestdown','opensubtitles'],request=self.request).search(self.payload('opensubtitles'))
        self.assertEqual(error.exception.code,'catalog_key_required')
        catalog=Catalogs(allowed=['gestdown','opensubtitles'],request=self.request,api_key='private-key')
        result=catalog.search(self.payload('opensubtitles'));catalog.download(result['items'][0]['candidate_id'])
        self.assertEqual(self.calls[0][1]['headers']['Api-Key'],'private-key')
        self.assertNotIn('Api-Key',self.calls[-1][1].get('headers',{}))
        self.assertNotIn('private-key',json.dumps(result))

    def test_download_link_cannot_target_localhost_and_candidates_expire(self):
        def malicious(url,**kwargs):
            if url.endswith('/download'):return b'{"link":"http://127.0.0.1/private","file_name":"x.srt"}'
            return self.request(url,**kwargs)
        catalog=Catalogs(allowed=['gestdown','opensubtitles'],request=malicious,api_key='key');item=catalog.search(self.payload('opensubtitles'))['items'][0]
        with self.assertRaises(SubtitleError):catalog.download(item['candidate_id'])
        with patch('engine.context.subtitles.catalogs.time.monotonic',return_value=10**15),self.assertRaises(SubtitleError):catalog.download(item['candidate_id'])

    def test_machine_translation_and_wrong_episode_are_filtered(self):
        def generated(url,**kwargs):
            raw=self.request(url,**kwargs)
            return raw.replace(b'"language": "en"',b'"machine_translated": true, "language": "en"')
        self.assertEqual(Catalogs(allowed=['gestdown','opensubtitles'],request=generated,api_key='key').search(self.payload('opensubtitles'))['status'],'empty')

if __name__=='__main__':unittest.main()
