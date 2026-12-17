"""A local lab installation, no public tracker or real server."""
import ipaddress
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch, MagicMock
from urllib.parse import parse_qs, urlsplit

from lab.application import Application
from lab.features.playback import sources
from lab.features.playback import managed

HASH='a'*40
LINK='magnet:?xt=urn:btih:'+HASH
HTTP=LINK+'&tr=https%3A%2F%2Ftracker.example.org%2Fannounce'


class OwnedTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        (self.root/'bin').mkdir()
        (self.root/'bin/TorrServer-windows-amd64.exe').write_bytes(b'wrong')
        self.app=Application(self.root/'data',self.root)

    def test_first_install_and_explicit_consent(self):
        app=self.app
        self.assertEqual(app.dispatch('settings',{})['torrserver_mode'],'safe')
        for consent in (False,1,'true'):
            with self.assertRaises(ValueError):
                app.dispatch('settings/save',dict(torrserver_mode='standard',accept_risks=consent))
        app.dispatch('settings/save',dict(torrserver_mode='standard',accept_risks=True))
        self.assertEqual(Application(self.root/'data',self.root).settings.read()['torrserver_mode'],'standard')
        with patch.object(app.torrserver,'stop') as stop:
            app.dispatch('settings/save',dict(torrserver_mode='safe'))
            stop.assert_called_once()
        with self.assertRaises(ValueError):
            app.dispatch('settings/save',dict(torrserver_mode='standard'))

    def test_old_install_with_address_remains_external(self):
        self.app.settings.path.write_text(json.dumps({'torrserver_url':'http://localhost:8090'}))
        self.assertEqual(self.app.settings.read()['torrserver_mode'],'external')

    def test_revoke_missing_binary(self):
        self.app.dispatch('settings/save',dict(torrserver_mode='standard',accept_risks=True))
        self.app.settings.torrserver_exe.rename(self.root/'removed.exe')
        result=self.app.dispatch('settings/revoke',{})
        self.assertFalse(result['network_consent'])
        self.assertNotEqual(result['torrserver_mode'],'standard')

    def test_stale_tab_cannot_switch_to_standard_at_start(self):
        self.app.dispatch('settings/save',dict(torrserver_mode='standard',accept_risks=True))
        with patch.object(self.app.torrserver,'client') as start:
            with self.assertRaisesRegex(ValueError,'Режим'):
                self.app.dispatch('play/start',dict(kind='torrent',source=HTTP,target='browser',expected_mode='safe'))
            start.assert_not_called()

    def test_revocation_while_echo_blocked(self):
        app=self.app
        app.dispatch('settings/save',dict(torrserver_mode='standard',accept_risks=True))
        owner=app.torrserver
        entered,release,stopped=threading.Event(),threading.Event(),threading.Event()
        client=MagicMock()
        def echo(**kwargs):
            entered.set()
            release.wait(4)
            return 'MatriX.152'
        client.request.side_effect=echo
        child=MagicMock()
        child.poll.return_value=None
        child.terminate.side_effect=stopped.set
        def spawn(mode):
            owner.process,owner.connection,owner.port,owner.mode=child,client,8090,mode
        with patch.object(owner,'_spawn',spawn),patch.object(managed,'listening',return_value=True):
            app.start('torrent',HTTP,'browser')
            self.assertTrue(entered.wait(2))
            revoke=threading.Thread(target=lambda:app.dispatch('settings/save',dict(torrserver_mode='safe')))
            revoke.start()
            try:self.assertTrue(stopped.wait(1))
            finally:
                release.set()
                revoke.join(3)
            client.resolve.assert_not_called()
            self.assertEqual(app.state()['playback']['stage'],'cancelled')

    def test_browser_relay_checks_owner_on_each_request(self):
        from lab.features.playback.browser import serve_remote
        handler,client=MagicMock(),MagicMock()
        handler.headers={}
        handler.command='GET'
        client.check_owner.side_effect=ValueError('stopped')
        with patch('lab.features.playback.browser.build_opener') as opener:
            serve_remote(handler,MagicMock(),dict(client=client,remote_url='http://localhost/stream',remote_headers={}))
            opener.assert_not_called()
            handler.send.assert_called_once()

    def test_standard_uses_vendor_flags_only_and_needs_saved_consent(self):
        with patch.object(managed.socket, 'socket'):
            args, port, client = managed.configuration(self.root,'standard')
        self.assertEqual(args,['--path',str(self.root)])
        self.assertEqual(port,8090)
        self.assertFalse(client.headers)
        self.app.settings.path.write_text(json.dumps({'torrserver_mode':'standard'}))
        with self.assertRaisesRegex(ValueError,'риски'):
            self.app.torrserver.client('standard',threading.Event())

    def test_safe_rejects_wildcard_even_if_local_http_is_ready(self):
        child=MagicMock(pid=980)
        child.poll.return_value=None
        loop=('tcp',ipaddress.ip_address('127.0.0.1'),7000)
        for kind,host in [('tcp','::'),('udp','0.0.0.0')]:
            with patch.object(managed,'endpoints',return_value=[loop,(kind,ipaddress.ip_address(host),1234)]):
                with self.assertRaisesRegex(ValueError,'привязк'):
                    managed.listening(child,'safe',7000)
                self.assertTrue(managed.listening(child,'standard',7000))

    def test_dead_server_cannot_send_magnet_to_replacement_listener(self):
        owner=self.app.torrserver
        child=MagicMock(pid=980)
        child.poll.return_value=None
        client=sources.TorrServer(dict(torrserver_url='http://localhost:8090',username='',password=''))
        owner.process,owner.connection,owner.port,owner.mode=child,client,8090,'safe'
        with patch.object(managed,'listening',return_value=True):
            current=owner.client('safe',threading.Event())
        child.poll.return_value=1
        with patch.object(sources,'build_opener') as opener:
            with self.assertRaises(ValueError):
                current.request({'action':'add','link':HTTP})
            opener.assert_not_called()

    def test_late_cancelled_resolver_leaves_current_server_running(self):
        owner=self.app.torrserver
        child=MagicMock()
        child.poll.return_value=None
        owner.process,owner.mode=child,'safe'
        stale=threading.Event()
        stale.set()
        with self.assertRaises(sources.Cancelled):
            owner.client('safe',stale)
        child.terminate.assert_not_called()
        self.assertIs(owner.process,child)

    def test_cancel_during_buffer_does_not_launch_player(self):
        client=MagicMock()
        client.resolve.return_value=(HASH,[dict(name='demo.mp4',index=1,size=1024)])
        def interrupted(key,index,size,cancelled,progress):
            progress(7,size)
            self.app.stop()
        client.prebuffer.side_effect=interrupted
        def sync(job,work):
            try:work()
            except sources.Cancelled:pass
        with patch.object(self.app.torrserver,'client',return_value=client),patch.object(self.app.playback,'run',sync):
            view=self.app.start('torrent',HTTP,'browser')['playback']
            self.assertEqual(view['stage'],'cancelled')
            self.assertNotIn('media_url',view)

    def test_safe_rebuilds_magnet_or_rejects_it_before_start(self):
        for suffix in ('','&tr=udp://t.example:80','&tr=wss://x.example','&tr=http://localhost:123/'):
            with self.assertRaisesRegex(ValueError,'HTTP'):
                self.app.start('torrent',LINK+suffix,'browser')
        query=parse_qs(urlsplit(sources.safe_magnet(HTTP+'&tr=udp://test:80&ws=http://example.org/&x.pe=a&xs=bad')).query)
        self.assertEqual(query,{'xt':['urn:btih:'+HASH],'tr':['https://tracker.example.org/announce']})

    def test_modified_executable_rejected_before_launch(self):
        with patch('subprocess.Popen') as popen:
            with self.assertRaisesRegex(ValueError,'SHA-256'):
                self.app.torrserver.client('safe',threading.Event())
            popen.assert_not_called()

    def test_preload_requires_observed_bytes(self):
        client=sources.TorrServer(dict(torrserver_url='http://localhost:8090',username='',password=''))
        stream=MagicMock()
        stream.__enter__.return_value=stream
        stream.status=206
        stream.read.side_effect=[b'x'*33,b'x'*67]
        stream.headers={'Content-Range':'bytes 0-99/100'}
        progress=[]
        with patch.object(sources,'build_opener') as opener:
            opener.return_value.open.return_value=stream
            client.prebuffer(HASH,1,100,threading.Event(),lambda n,total:progress.append((n,total)))
        self.assertEqual(progress,[(0,100),(33,100),(100,100)])
        self.assertEqual(opener.return_value.open.call_args.args[0].get_header('Range'),'bytes=0-99')
