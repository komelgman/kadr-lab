"""Player decisions with real controller state transitions, no process/GPU needed."""
import copy,threading,unittest
class Player:
    def __init__(self):
        self.commands=[];self.values={'time-pos':10,'duration':600,'pause':True,'speed':1,'aid':1,'seek_count':0,
            'track-list':[{'id':1,'type':'audio','ff-index':1},{'id':2,'type':'audio','ff-index':3}]}
    def snapshot(self):return copy.deepcopy(self.values)
    def command(self,args,**kwargs):
        self.commands.append(args)
        if args[0]=='get_property':return self.values.get(args[1])
        if args[0]=='set_property':self.values[args[1]]=args[2]
        if args[0]=='audio-add':self.values['track-list'].append({'id':8,'type':'audio','external':True,'external-filename':args[1]});self.values['aid']=8
        if args[0]=='audio-remove':self.values['track-list']=[t for t in self.values['track-list'] if t['id']!=args[1]]
        if args[0]=='seek':self.values['time-pos']=args[1];self.values['seek_count']+=1
class Engine:
    def __init__(self):
        self.commands=[];self.current='session';self.source_id='job';self.connection={'url':'http://127.0.0.1:1234'}
        self.view=dict(continuous=True,state='processing',session_id='session',generation=1,audio_start_s=10,ready_until_s=10,
                       source_duration_s=600,playback=dict(position_s=10,rate=1,paused=False),audio_stream_index=1,
                       audio_url='/engine/api/v1/sessions/session/audio/1?key=x',message='Preparing')
    def state(self):return copy.deepcopy(self.view)
    def playback(self,values,source_id=None):
        self.commands.append(values);self.view['playback'].update({k:v for k,v in values.items() if k in self.view['playback']})
        if values.get('action') in ('seek','select_audio_stream'):
            self.view['generation']+=1;self.view['ready_until_s']=self.view['playback']['position_s'];self.view['audio_start_s']=self.view['playback']['position_s']
            self.view['audio_url']=f"/engine/api/v1/sessions/session/audio/{self.view['generation']}?key=x"
        if 'audio_stream_index' in values:self.view['audio_stream_index']=values['audio_stream_index']
        return self.state()
class WatchTests(unittest.TestCase):
    def setUp(self):
        from lab.features.processing.mpv import MPVWatch
        self.player=Player();self.engine=Engine();self.updates=[]
        self.watch=MPVWatch(self.player,self.engine,'job',threading.Event(),lambda **v:self.updates.append(v),start_thread=False)
    def test_v5_start_does_not_spend_background_before_first_speech_is_ready(self):
        self.engine.view.update(state='active',ready_until_s=13.6,utterances=[],
            scheduling=dict(policy='react_v5',prepared_until_s=10.,analyzed_until_s=18.))
        self.watch.tick()
        self.assertTrue(self.player.values['pause'])
        self.engine.view['scheduling']['prepared_until_s']=18.
        self.watch.tick()
        self.assertTrue(self.player.values['pause'])
        self.engine.view.update(ready_until_s=18.,utterances=[dict(start_s=13.6)])
        self.watch.tick()
        self.assertFalse(self.player.values['pause'])

    def test_fully_prepared_tail_plays_to_natural_end(self):
        self.engine.view.update(state='active',ready_until_s=600)
        self.player.values['time-pos']=599.90
        self.watch.tick();self.watch.tick()
        self.assertFalse(self.player.values['pause']);self.assertFalse(self.watch.held)
    def test_native_seek_event_before_position_update_is_not_lost(self):
        self.engine.view.update(state='active',ready_until_s=34);self.watch.tick();self.watch.tick()
        self.player.values['seek_count']+=1;self.watch.tick()
        self.player.values['time-pos']=180;self.watch.tick()
        seeks=[c for c in self.engine.commands if c.get('action')=='seek']
        self.assertEqual(len(seeks),1);self.assertEqual(seeks[0]['position_s'],180)
    def test_native_half_second_seek_creates_one_generation(self):
        self.engine.view.update(state='active',ready_until_s=34);self.watch.tick();self.watch.tick()
        self.player.values['seek_count']+=1;self.player.values['time-pos']=10.5;self.watch.tick();self.watch.tick()
        seeks=[c for c in self.engine.commands if c.get('action')=='seek']
        self.assertEqual(len(seeks),1);self.assertEqual(seeks[0]['position_s'],10.5)
    def test_native_stream_choice_during_initial_wait_is_used(self):
        self.player.values['aid']=2;self.watch.tick()
        self.assertEqual(self.engine.view['audio_stream_index'],3)
    def test_native_pause_after_own_resume_wins_before_poll_or_mode_change(self):
        self.engine.view.update(state='active',ready_until_s=34);self.watch.tick()
        self.player.values['pause']=True
        self.watch.set_mode('original');self.watch.tick()
        self.assertTrue(self.player.values['pause']);self.assertFalse(self.watch.intent)
    def test_overlay_publishes_only_progress_and_follows_seek_and_stop(self):
        self.engine.view.update(waiting_reason='source_data',stage='recognition',
                                message='private transcript',profile=dict(id='ru-single-voice-react',version='5'))
        self.watch.tick()
        key='user-data/kadr-dubbing-status'
        status=self.player.values[key]
        self.assertEqual(status['phase'],'source')
        self.assertTrue(status['waiting'])
        self.assertNotIn('private',str(status))
        self.assertNotIn('key=x',str(status))
        self.engine.view.update(waiting_reason=None,ready_until_s=30,state='active')
        self.watch.tick()
        self.assertEqual(self.player.values[key]['ready_until_s'],30)
        self.assertFalse(self.player.values[key]['waiting'])
        self.watch.request(dict(action='seek',position_s=300.,paused=False))
        self.assertEqual(self.player.values[key]['generation'],2)
        self.assertEqual(self.player.values[key]['ready_until_s'],300)
        self.watch.close(restore=True)
        self.assertFalse(self.player.values[key].get('active'))

    def test_player_shortcut_switches_once_and_preserves_user_pause(self):
        self.engine.view.update(state='active',ready_until_s=34)
        self.watch.tick()
        self.watch.request(dict(paused=True))
        self.player.values['user-data/kadr-lab-toggle']=1
        self.watch.tick();self.watch.tick()
        self.assertEqual(self.watch.mode,'original')
        self.assertTrue(self.player.values['pause'])
        self.player.values['user-data/kadr-lab-toggle']=2
        self.watch.tick();self.watch.tick()
        self.assertEqual(self.watch.mode,'mix')
        self.assertTrue(self.player.values['pause'])

    def test_paused_launch_stays_paused_when_sound_is_ready(self):
        self.engine.view.update(state='active',ready_until_s=34,playback=dict(position_s=10,rate=1,paused=True))
        self.watch.tick();self.watch.tick()
        self.assertTrue(self.player.values['pause'])
        self.assertTrue(self.engine.view['playback']['paused'])

    def test_overlay_failure_does_not_block_audio(self):
        send=self.player.command
        def fail_overlay(args,**kwargs):
            if args[1]=='user-data/kadr-dubbing-status':raise ValueError('no OSD')
            return send(args,**kwargs)
        self.player.command=fail_overlay
        self.engine.view.update(state='active',ready_until_s=34)
        self.watch.tick();self.watch.tick()
        self.assertFalse(self.player.values['pause'])
        self.assertTrue(self.watch.attached)

    def test_wait_attach_offset_and_resume(self):
        self.watch.tick();self.assertTrue(self.player.values['pause'])
        self.engine.view.update(state='active',ready_until_s=34);self.watch.tick();self.watch.tick()
        self.assertEqual(self.player.values['audio-delay'],10);self.assertEqual(self.player.values['aid'],8)
        self.assertFalse(self.player.values['pause']);self.assertEqual(sum(c[0]=='audio-add' for c in self.player.commands),1)
    def test_user_pause_survives_new_ready_audio(self):
        self.engine.view.update(state='active',ready_until_s=34);self.watch.tick();self.watch.tick()
        self.watch.request({'paused':True});self.engine.view['ready_until_s']=58;self.watch.tick()
        self.assertTrue(self.player.values['pause']);self.assertTrue(self.engine.view['playback']['paused'])
        self.watch.request({'paused':False});self.watch.tick();self.assertFalse(self.player.values['pause'])
    def test_seek_is_forwarded_once_and_old_audio_removed(self):
        self.engine.view.update(state='active',ready_until_s=34);self.watch.tick();self.watch.tick()
        self.watch.request({'action':'seek','position_s':300});self.watch.tick();self.watch.tick()
        self.assertEqual(sum(c.get('action')=='seek' for c in self.engine.commands),1)
        self.assertTrue(self.player.values['pause']);self.assertEqual(self.engine.view['generation'],2)
        self.assertFalse(any(t.get('external') for t in self.player.values['track-list']))
    def test_external_attachment_is_not_source_track_change(self):
        self.engine.view.update(state='active',ready_until_s=34);self.watch.tick();self.watch.tick();self.watch.tick()
        self.assertFalse(any(c.get('action')=='select_audio_stream' for c in self.engine.commands))
    def test_original_selects_real_container_index(self):
        self.watch.request({'action':'select_audio_stream','audio_stream_index':3});self.watch.set_mode('original');self.watch.tick()
        self.assertEqual(self.player.values['aid'],2);self.assertEqual(self.player.values['audio-delay'],0)
        self.assertFalse(self.player.values['pause'])
    def test_video_and_audio_track_ids_are_separate_namespaces(self):
        self.player.values['track-list'].insert(0,{'id':1,'type':'video','ff-index':0})
        self.watch.set_mode('original');self.watch.tick()
        self.assertEqual(self.engine.view['audio_stream_index'],1)
    def test_failure_holds_video_until_user_chooses_original(self):
        self.engine.view.update(state='failed',message='Translation failed');self.watch.tick()
        self.assertTrue(self.player.values['pause']);self.watch.set_mode('original');self.watch.tick()
        self.assertFalse(self.player.values['pause'])
if __name__=='__main__':unittest.main()
