"""The lab evaluates frozen snapshots, without models or access to engine state."""
import copy
from contextlib import closing
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest


def digest(data):
    return hashlib.sha256(data).hexdigest()


def reference(uid, start, end, speaker='A', gender='female', addressee='B', addressee_gender='male'):
    return dict(id=uid, clip_id='clip', start_seconds=start, end_seconds=end,
                source_start_seconds=810+start, source_end_seconds=810+end,
                speaker_id=speaker, accepted_speaker_ids=[speaker], speaker_grammatical_gender=gender,
                addressee_id=addressee, addressee_grammatical_gender=addressee_gender,
                evaluation_masks=dict(speaker=True, speaker_gender=True, addressee=True,
                                      addressee_gender=True, exact_boundary=True),
                expected_action='translate_and_voice', event_kind='speech', clip_edge_truncated=False,
                original_text='REFERENCE MUST STAY IN THE LAB')


def output(uid, start, end, speaker='p', gender='female', addressee='q', addressee_gender='male', text=True):
    return dict(utterance_id=uid, start_s=start, end_s=end, speaker_id=speaker,
                grammatical_gender=gender, addressee_id=addressee,
                addressee_grammatical_gender=addressee_gender, asr_has_text=text,
                original_text='PRIVATE ENGINE TRANSCRIPT')


class ReleaseFixture:
    def __init__(self, root):
        self.root=Path(root)
        self.rows=[reference('r1',1,2), reference('r2',3,4,'B','male','A','female'), reference('r3',5,6)]
        self.events=[dict(id='control',clip_id='clip',kind='non_speech',start_seconds=10,end_seconds=11)]
        self.skips={'control':True}
        self.original=b'original-video';self.preview=b'preview-video'
        self.publish()

    def publish(self):
        def encoded(value):return json.dumps(value,ensure_ascii=False).encode()
        def jsonl(values):return b''.join(encoded(value)+b'\n' for value in values)
        annotations=[]
        for r in self.rows:
            annotations.append(dict(id=r['id'],clip_id='clip',kind='speech',
                metrics=dict(target_action=dict(status='ready')),
                expected=dict(action=dict(expected_action=r['expected_action']))))
        for e in self.events:
            annotations.append(dict(id=e['id'],clip_id='clip',kind='event',
                metrics=dict(target_action=dict(status='ready')),
                expected=dict(action=dict(skip_entire_window_allowed=self.skips.get(e['id'],False)))))
        videos=[]
        for name,data in [('original.mkv',self.original),('preview.mp4',self.preview)]:
            videos.append(dict(path='media/clip/'+name,output_sha256=digest(data),checks=dict(
                audio_packets_identical=True,audio_timestamps_identical=True,decoded_audio_identical=True,
                maximum_video_pts_delta_seconds=0,duration_delta_seconds=0,
                audio_streams=[dict(index=1,type='audio',codec='flac' if name.endswith('mkv') else 'aac',
                                    sample_rate=48000,channels=2,playback_start_seconds=0,
                                    playback_duration_seconds=14)])))
        files={'dataset/reference.jsonl':jsonl(self.rows),'dataset/events.jsonl':jsonl(self.events),
               'dataset/metrics/annotations.jsonl':jsonl(annotations),
               'dataset/inputs.json':encoded([dict(id='clip',media='media/clip/original.mkv',
                   media_sha256=digest(self.original),duration_seconds=14,source_start_seconds=810)]),
               'media/index.json':encoded({'clip':dict(video='media/clip/preview.mp4')}),
               'VIDEO-CHECKS.json':encoded(dict(settings=dict(copyts=True,audio='copy'),files=videos)),
               'media/clip/original.mkv':self.original,'media/clip/preview.mp4':self.preview,
               'dataset/comparison.jsonl':jsonl(self.rows[2:])}
        for rel,data in files.items():
            path=self.root/rel;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
        manifest=dict(dataset_id='test-golden',edition='360p',prepared_date='2026-12-05',
                      reference_sha256=digest(files['dataset/reference.jsonl']),
                      files=[dict(path=rel,bytes=len(data),sha256=digest(data)) for rel,data in files.items()])
        (self.root/'manifest.json').write_bytes(encoded(manifest))


class EvaluationTests(unittest.TestCase):
    def test_only_descriptive_comparison_is_available(self):
        from lab.features.evaluation.commands import Evaluations
        report=dict(report_id='r',source=dict(sha256='a'*64),range=dict(from_s=0,to_s=1),
                    reference=dict(sha256='b'*64,clip_id='clip',manifest_sha256='c'*64),
                    protocol=dict(sha256='d'*64),metrics={},cases=[])
        self.assertEqual(Evaluations.compare(report,report)['comparison_mode'],'descriptive')
        with self.assertRaisesRegex(ValueError,'Недоступный режим'):
            Evaluations.compare(report,report,'policy')

    def test_runtime_metadata_and_history_health_are_preserved(self):
        from lab.features.evaluation.service import evaluate
        with tempfile.TemporaryDirectory() as temp:
            fixture=ReleaseFixture(temp)
            experiment=dict(experiment_id='a'*32,conditions_sha256='c'*64,execution=dict(session_id='s',snapshot=dict(model_warmup='cold')),
                conditions=dict(source=dict(sha256=digest(fixture.original),audio_stream_index=1),range=dict(from_s=0,to_s=14),experiment=dict(lookahead_s=10),
                    profile=dict(id='ru-single-voice-react',version='5'),configuration=dict(engine_version='0.15')))
            session=dict(session_id='s',stage='complete',range=dict(from_s=0,to_s=14),audio_stream_index=1,utterances=[],execution_environment=dict(accelerator='GPU'))
            report=evaluate(experiment,session,temp,'clip')
            scene=dict(from_s=.001,to_s=13.99899)
            framed=dict(experiment,conditions=dict(experiment['conditions'],contract_version='scene-experiment/2',range=scene))
            import math
            expected=dict(from_s=math.ceil(.001*44100)/44100,to_s=math.floor(13.99899*44100)/44100)
            self.assertEqual(evaluate(framed,dict(session,range=expected),temp,'clip')['range'],scene)
            with self.assertRaises(ValueError):
                evaluate(framed,dict(session,range=dict(expected,from_s=46/44100)),temp,'clip')
            self.assertEqual(report.get('profile'),experiment['conditions']['profile'])
            self.assertEqual(report.get('configuration'),experiment['conditions']['configuration'])
            self.assertEqual(report['execution']['snapshot'],experiment['execution']['snapshot'])
            self.assertEqual(report['execution']['environment'],session['execution_environment'])
            session['history']=dict(status='partial')
            with self.assertRaises(ValueError):evaluate(experiment,session,temp,'clip')

    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('lab.features.evaluation'),
                             'Independent lab evaluator is not implemented')
        from lab.features.evaluation.dataset import GoldenRelease
        from lab.features.evaluation.service import evaluate
        from lab.features.evaluation.store import ReportStore
        self.GoldenRelease=GoldenRelease;self.evaluate=evaluate;self.ReportStore=ReportStore
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.release=ReleaseFixture(self.root/'golden')
        self.experiment=dict(experiment_id='e1',conditions_sha256='c'*64,execution=dict(session_id='s1'),
            conditions=dict(source=dict(sha256=digest(self.release.original),audio_stream_index=1),
                            range=dict(from_s=0,to_s=14),recording=dict(save_text=False)))
        self.session=dict(session_id='s1',stage='complete',state='ready',archive_status='closed',
                          range=dict(from_s=0,to_s=14),utterances=[])

    def run_evaluation(self):
        return self.evaluate(self.experiment,self.session,str(self.release.root),'clip')

    def test_independent_fields_include_comparative_and_do_not_disclose_transcript(self):
        self.session['utterances']=[output('u1',1,2),output('u2',3,4,'q','female','p','male'),
                                    output('u3',5,6,None,'female',None,'unknown',False),
                                    output('hallucination',10.1,10.9)]
        report=self.run_evaluation();m=report['metrics']
        for name,want in [('speaker',(2,2,3,2/3)),('speaker_gender',(2,3,3,1)),
                          ('addressee',(2,2,3,2/3)),('addressee_gender',(1,2,3,2/3))]:
            with self.subTest(metric=name):
                self.assertEqual((m[name]['numerator'],m[name]['denominator'],m[name]['eligible'],m[name]['coverage']),want)
        self.assertEqual((m['asr_miss']['numerator'],m['asr_miss']['denominator']),(1,3))
        self.assertEqual((m['asr_hallucination']['numerator'],m['asr_hallucination']['denominator']),(1,1))
        self.assertNotIn('PRIVATE ENGINE TRANSCRIPT',json.dumps(report))
        self.assertEqual(report['speaker_mapping'],{'p':'A','q':'B'})
        self.assertEqual(report['cases'][0]['checks']['speaker']['status'],'correct')
        self.assertEqual(report['cases'][1]['checks']['speaker_gender']['status'],'incorrect')
        self.assertEqual(report['cases'][2]['checks']['speaker']['status'],'unknown')

    def test_mapping_is_one_optimal_assignment_shared_by_both_roles(self):
        self.release.rows[2]['evaluation_masks']['addressee']=False;self.release.publish()
        self.session['utterances']=[output('u1',1,2,'p','female','p'),
                                    output('u2',3,4,'q','male','q'),output('u3',5,6)]
        r=self.run_evaluation()
        self.assertEqual(r['speaker_mapping'],{'p':'A','q':'B'})
        self.assertEqual(r['metrics']['speaker']['numerator'],3)
        self.assertEqual(r['metrics']['addressee']['numerator'],0)

    def test_split_and_merged_final_hypotheses_and_duplicate_revisions(self):
        self.session['utterances']=[output('old',1,1.4,text=False),output('old',1,1.4),
                                   output('split',1.4,2),output('merged',3,6,'q','male','p','female')]
        r=self.run_evaluation()
        self.assertEqual(r['metrics']['asr_miss']['numerator'],0)
        self.assertEqual(r['metrics']['asr_miss']['denominator'],3)
        self.assertEqual(r['cases'][0]['utterance_ids'],['old','split'])
        self.assertEqual(r['metrics']['speaker']['answered'],3)
        self.assertEqual(r['metrics']['speaker']['numerator'],2)

    def test_conflicting_split_labels_count_as_issued_incorrect_answer(self):
        self.session['utterances']=[output('a',1,1.5),output('b',1.5,2,'q'),output('c',3,4,'q','male')]
        r=self.run_evaluation();m=r['metrics']['speaker']
        self.assertEqual((m['answered'],m['numerator'],m['eligible']),(2,1,3))
        self.assertEqual(r['cases'][0]['checks']['speaker']['status'],'conflicting')

    def test_masks_gender_groups_and_empty_denominators_stay_independent(self):
        for r in self.release.rows:
            r['evaluation_masks'].update(speaker=False,addressee=False)
            r['speaker_grammatical_gender']='mixed';r['addressee_grammatical_gender']='not_required_or_unspecified'
        self.release.publish();r=self.run_evaluation();m=r['metrics']
        for name in ('speaker','speaker_gender','addressee','addressee_gender'):
            self.assertEqual(m[name]['eligible'],0);self.assertIsNone(m[name]['value']);self.assertIsNone(m[name]['coverage'])
        self.assertEqual(m['speaker']['excluded']['mask_not_admitted'],3)
        self.assertEqual(m['speaker_gender']['excluded']['gender_not_applicable'],3)

    def test_reference_overlap_and_scene_edges_are_explicit_exclusions(self):
        self.release.rows[1]['start_seconds']=1.5;self.release.rows[1]['source_start_seconds']=811.5
        self.release.publish();self.experiment['conditions']['range']['to_s']=5.5;self.session['range']['to_s']=5.5
        r=self.run_evaluation();m=r['metrics']['asr_miss']
        self.assertIsNone(m['value']);self.assertEqual(m['excluded']['ambiguous_reference_overlap'],2)
        self.assertEqual(m['excluded']['scene_boundary'],1)

    def test_control_requires_no_words_not_merely_a_background_action(self):
        self.release.events += [dict(id='mixed',clip_id='clip',kind='non_speech',start_seconds=3,end_seconds=4),
            dict(id='near',clip_id='clip',kind='non_speech',start_seconds=6.1,end_seconds=6.4),
            dict(id='song-control',clip_id='clip',kind='non_speech',start_seconds=12,end_seconds=13),
            dict(id='background-song',clip_id='clip',kind='background_singing',start_seconds=12,end_seconds=13)]
        self.release.skips.update(mixed=False,near=True,**{'song-control':True,'background-song':True})
        self.release.publish();self.session['utterances']=[output('real',3,4),output('song',12,13)]
        m=self.run_evaluation()['metrics']['asr_hallucination']
        self.assertEqual((m['numerator'],m['denominator']),(0,1))
        self.assertEqual(m['excluded']['speech_or_singing_nearby'],2)

    def test_tiny_incidental_overlap_is_not_an_asr_match_and_words_are_not_compared(self):
        self.session['utterances']=[output('tail',.8,1.1),output('wrong-words',3,4),output('empty',5,6,text=False)]
        self.assertEqual(self.run_evaluation()['metrics']['asr_miss']['numerator'],2)

    def test_complete_session_binding_and_source_hash_are_required(self):
        for section,key,value in [(self.session,'stage','translate'),(self.session,'archive_status','interrupted'),
                                  (self.session,'session_id','another'),
                                  (self.experiment['conditions']['source'],'sha256',None),
                                  (self.experiment['conditions']['source'],'sha256','f'*64)]:
            previous=section[key];section[key]=value
            with self.subTest(key=key,value=value),self.assertRaises(ValueError):self.run_evaluation()
            section[key]=previous
        self.session['utterances']=[dict(utterance_id='unrecorded',start_s=1,end_s=2,original_text=None)]
        with self.assertRaises(ValueError):self.run_evaluation()

    def test_manifest_verified_preview_is_a_valid_variant_but_wrong_track_is_not(self):
        scenes=self.GoldenRelease(self.release.root).scenes()
        self.assertEqual(scenes[0]['clip_id'],'clip');self.assertEqual(scenes[0]['duration_s'],14)
        self.assertEqual({v['sha256'] for v in scenes[0]['variants']},{digest(self.release.original),digest(self.release.preview)})
        self.experiment['conditions']['source']['sha256']=digest(self.release.preview)
        self.assertEqual(self.run_evaluation()['source']['variant'],'preview')
        self.experiment['conditions']['source']['audio_stream_index']=2
        with self.assertRaises(ValueError):self.run_evaluation()

    def test_tampered_reference_or_manifest_media_metadata_is_rejected(self):
        p=self.release.root/'dataset/reference.jsonl';p.write_bytes(p.read_bytes()+b'\n')
        with self.assertRaises(ValueError):self.GoldenRelease(self.release.root)
        self.release.publish()
        p=self.release.root/'VIDEO-CHECKS.json';data=json.loads(p.read_text());data['files'][1]['checks']['duration_delta_seconds']=1
        p.write_text(json.dumps(data));manifest=json.loads((self.release.root/'manifest.json').read_text())
        entry=next(x for x in manifest['files'] if x['path']=='VIDEO-CHECKS.json')
        entry.update(bytes=p.stat().st_size,sha256=digest(p.read_bytes()))
        (self.release.root/'manifest.json').write_text(json.dumps(manifest))
        self.experiment['conditions']['source']['sha256']=digest(self.release.preview)
        with self.assertRaises(ValueError):self.run_evaluation()

    def test_report_is_immutable_and_survives_restart_without_gold_or_media(self):
        store=self.ReportStore(self.root/'reports');saved=store.save(self.run_evaluation())
        self.assertTrue(saved['report_id']);self.assertTrue(saved['created_at']);self.assertTrue(saved['report_sha256'])
        self.assertEqual(store.save(saved),saved)
        changed=copy.deepcopy(saved);changed['metrics']['speaker']['value']=.9
        with self.assertRaises(ValueError):store.save(changed)
        shutil.rmtree(self.release.root)
        store=self.ReportStore(self.root/'reports')
        self.assertEqual(store.get(saved['report_id']),saved)
        self.assertEqual(store.list('e1')['items'][0]['report_id'],saved['report_id'])
        self.assertEqual(store.list('another')['items'],[])

    def test_store_rejects_foreign_or_future_database_without_changes(self):
        directory=self.root/'reports';directory.mkdir()
        with closing(sqlite3.connect(directory/'evaluation.sqlite3')) as db,db:
            db.execute('CREATE TABLE private_data(value TEXT)');db.execute("INSERT INTO private_data VALUES('keep')")
        with self.assertRaises(ValueError):self.ReportStore(directory)
        with closing(sqlite3.connect(directory/'evaluation.sqlite3')) as db:
            self.assertEqual(db.execute('SELECT value FROM private_data').fetchone()[0],'keep')

    def test_null_masks_exclude_only_the_affected_fields(self):
        self.release.rows[1]['evaluation_masks']['speaker']=None
        self.release.rows[2]['evaluation_masks']=None;self.release.publish()
        metrics=self.run_evaluation()['metrics']
        self.assertEqual(metrics['speaker']['eligible'],1)
        self.assertEqual(metrics['speaker_gender']['eligible'],2)
        self.assertEqual(metrics['speaker']['excluded']['mask_not_admitted'],2)

    def test_h_changes_and_late_answers_are_diagnostics_not_timely_success(self):
        self.experiment['conditions']['experiment']=dict(lookahead_s=5)
        self.session['archive_status']='active'
        self.session['experiment']=dict(lookahead_s=2,audio_access_until_s=12,max_opened_until_s=14,
            changes=[dict(previous=5,lookahead_s=2,position_s=9,private='PRIVATE H TRACE')])
        row=output('late',1,2);row.update(available_until_s=14,decision_position_s=9,synthesis_ready_position_s=10,published_position_s=11)
        self.session['utterances']=[row];r=self.run_evaluation()
        self.assertEqual(r['execution']['lookahead_changes'],[dict(previous=5,lookahead_s=2,position_s=9)])
        self.assertFalse(r['execution']['constant_lookahead'])
        self.assertTrue(r['delivery_diagnostics'][0]['first_answer_after_reference_end'])
        entry=r['delivery_diagnostics'][0]
        self.assertEqual(entry['first_decision_position_s'],9)
        self.assertEqual(entry['deliveries'][0]['synthesis_ready_position_s'],10)
        self.assertEqual(entry['deliveries'][0]['published_position_s'],11)
        self.assertNotIn('PRIVATE H TRACE',json.dumps(r))
        self.assertEqual(r['metrics']['speaker']['numerator'],1)

    def test_overlapping_control_annotations_are_one_interval_not_two_errors(self):
        self.release.events.append(dict(id='same-control',clip_id='clip',kind='non_speech',start_seconds=10.5,end_seconds=11.5))
        self.release.skips['same-control']=True;self.release.publish()
        self.session['utterances']=[output('hallucination',10.6,10.7)]
        r=self.run_evaluation();m=r['metrics']['asr_hallucination']
        self.assertEqual((m['numerator'],m['denominator'],m['control_seconds']),(1,1,1.5))
        self.assertEqual(r['cases'][-1]['reference_ids'],['control','same-control'])

    def test_no_controls_is_no_data_while_complete_empty_asr_is_full_omission(self):
        self.release.events=[];self.release.publish();r=self.run_evaluation()
        self.assertIsNone(r['metrics']['asr_hallucination']['value'])
        self.assertEqual(r['metrics']['asr_hallucination']['denominator'],0)
        self.assertEqual(r['metrics']['asr_miss']['value'],1)

    def test_optimal_id_mapping_beats_greedy_and_scales_beyond_bitmask_search(self):
        self.release.rows=[reference('a',1,4),reference('b',4.5,6.5,'B'),reference('c',7,9)]
        for row in self.release.rows:row['evaluation_masks']['addressee']=False
        self.release.publish()
        self.session['utterances']=[output('p-long',1,4),output('p-short',4.5,6.5),output('q-short',7,9,'q')]
        r=self.run_evaluation()
        self.assertEqual(r['speaker_mapping'],{'p':'B','q':'A'})
        self.assertEqual(r['metrics']['speaker']['numerator'],2)
        self.release.rows=[];self.session['utterances']=[]
        for i in range(40):
            start=1+i*.2;end=start+.1
            row=reference('r'+str(i),start,end,'G'+str(i));row['evaluation_masks']['addressee']=False
            self.release.rows.append(row);self.session['utterances'].append(output('u'+str(i),start,end,'p'+str(i)))
        self.release.publish();r=self.run_evaluation()
        self.assertEqual(len(r['speaker_mapping']),40);self.assertEqual(r['metrics']['speaker']['numerator'],40)

    def test_store_rejects_newer_own_schema_and_detects_changed_report_bytes(self):
        store=self.ReportStore(self.root/'reports');saved=store.save(self.run_evaluation())
        with closing(sqlite3.connect(store.path)) as db,db:
            damaged=copy.deepcopy(saved);damaged['metrics']['speaker']['numerator']=999
            db.execute('UPDATE reports SET report_json=?',(json.dumps(damaged),))
        with self.assertRaises(ValueError):store.get(saved['report_id'])
        with self.assertRaises(ValueError):store.list()
        with closing(sqlite3.connect(store.path)) as db,db:db.execute('PRAGMA user_version=99')
        with self.assertRaises(ValueError):self.ReportStore(self.root/'reports')


if __name__=='__main__':unittest.main()
