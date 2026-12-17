"""Public minimal controls for the first V5 stream, no transcript or audio."""
from evals import source_annotations
from evals.contracts import Assertion,Case


def cases(suite='v5_stream'):
    cases=[]
    for key,words,turns,expected in [
        ('orphan_article',[(' les',0,.02),(' enfants',.02,.6)],[(1,.02,.6)],['les enfants']),
        ('contraction',[(' J',0,.32),("'aime",.32,.8)],[(1,.32,.8)],["J'aime"]),
        ('speaker_cut',[(' Bye',0,.32),(' now',.32,.8)],[(1,0,.32),(2,.32,.8)],['Bye','now']),
        ('pause',[(' les',0,.02),(' enfants',.45,.9)],[(1,.45,.9)],['les','enfants']),
        ('question',[(' Oui ?',0,.32),(' Non.',.32,.8)],[(1,.32,.8)],['Oui ?','Non.'])]:
        cases.append(Case(id=suite+'.'+key,suite=suite,target='mechanics',
            origin='Synthetic word boundaries from V5 run, 12 December 2026',
            rationale='Preserve contiguous orphan fragments without crossing a speaker change, pause or completed sentence.',
            issue_id='kadr-v5-fragment-001',
            input=dict(words=[list(x) for x in words],turns=[list(x) for x in turns]),conditions={},
            expected=[Assertion(name='spoken units',path=['texts'],value=expected)]))
    cases.append(Case(id=suite+'.runner_500',suite=suite,target='mechanics',
        origin='Synthetic runner failure during playback',
        rationale='A local runner restart must not destroy an already buffered playback session.',
        issue_id='kadr-v5-runner-001',
        input=dict(http_statuses=[500,200]),conditions={},
        expected=[Assertion(name='result after runner restart',path=['translated'],value=True)]))
    cases.append(Case(id=suite+'.prefetch_cap',suite=suite,target='mechanics',
        origin='Synthetic playback with a long lead',
        rationale='A 118 s lead must not truncate a fully available 10 s read at the former two-minute horizon.',
        issue_id='kadr-v5-horizon-001',
        input=dict(lead=118.,rate=1.,span=10.),conditions={},
        expected=[Assertion(name='available span',path=['seconds'],value=10.)]))
    for code,example,expected,why in [
        ('voice',dict(voice=dict(speaker_id='A',overlap=False,acoustic_class='male',
              source_analysis=dict(availability='available',basis='original_audio',acoustic_score=.99))),
              'male','A clear voice was lost before translation in two runs.'),
        ('copy',dict(source='Get it done!',draft='Get it done!'),'source_copy',
              'An untranslated English sentence must be checked.'),
        ('expansion',dict(source='Oui ?',draft='Ты закончил?'),'unsupported_expansion',
              'Check an unsupported participant and action in a short reply.'),
        ('budget',dict(past=12),'past-11',
              'Long scene memory prevented role extraction within the playback reserve.')]:
        cases.append(Case(id=suite+'.'+code,suite=suite,target='mechanics',
            origin='Safe reproduction of V5 playback, 12 December 2026',
            rationale=why,issue_id='kadr-v5-'+code+'-001',
            input=example,conditions={},expected=[Assertion(name=code,path=['result'],value=expected)]))
    cases.append(Case(id=suite+'.no_edit',suite=suite,target='mechanics',
        origin='Q8 review reported an issue but returned the unchanged draft, 12 December 2026',
        rationale='An unaddressed issue is not a successful verification.',issue_id='kadr-v5-no-edit-001',
        input=dict(decision=dict(issue='meaning',text='Да.')),conditions={},
        expected=[Assertion(name='review outcome',path=['result'],value='unresolved')]))
    for key,codes,expected in [('focus',['en','pl'],'pl'),('conflict',['pl','ru'],'unknown')]:
        cases.append(Case(id=suite+'.subtitles_'+key,suite=suite,target='mechanics',
            origin='V5 multilingual handoff, synthetic aligned local subtitles',
            rationale='Keep grammatical clues in the bounded input and reject contradictory gender hints.',
            issue_id='kadr-v5-subtitles-'+key,
            input=dict(subtitle_case=key,languages=codes),conditions={},
            expected=[Assertion(name='selection',path=['result'],value=expected)]))
    cases.append(Case(id=suite+'.voice_span',suite=suite,target='mechanics',
        origin='WebVTT voice tag removed by the previous parser',
        rationale='Retain the authored voice label separately from speech without inventing a voice ID.',
        issue_id='kadr-v5-caption-voice',
        input=dict(vtt='WEBVTT\n\n00:01.000 --> 00:03.000\n<v Anna>Wait!'),conditions={},
        expected=[Assertion(name='authored speaker',path=['result'],value=['Anna','Wait!'])]))
    cases.append(Case(id=suite+'.whispered_speech',suite=suite,target='mechanics',
        origin='Q8 classified a spoken Polish subtitle with a delivery note as sound',
        rationale='Keep an explicit past-tense marker even when the model misses the text after a direction.',
        issue_id='kadr-v5-caption-whisper',
        input=dict(whisper='Byłam gotowa.'),conditions={},
        expected=[Assertion(name='local gender clue',path=['result'],value='female')]))
    for name,raw,following,limit,tempo in [
            ('pause_after',.733333,148.8,150.,1.0),
            ('next_voice',1.,143.967846,150.,2.0),
            ('window_limit',1.,148.8,143.967846,2.0)]:
        cases.append(Case(id=suite+'.fit_'+name,suite=suite,target='mechanics',
            origin='Sintel LAB-07, article and noun split across a pause at 143.47 s.',
            rationale='Preserve onset, use the following pause, respect speech and the observed boundary.',
            issue_id='kadr-v5-tts-slot-001',
            input=dict(fit_cue=[143.467846,143.907846,raw,following,limit]),conditions={},
            expected=[Assertion(name='Start and tempo',path=['result'],value=[143.467846,tempo])]))
    cases.append(Case(id=suite+'.isolated_word_voice',suite=suite,target='mechanics',
        origin='Sintel playback at 143.47 s, ZONOS3-Mini seed 42, isolated lowercase word truncated.',
        rationale='Send sentence case to the voice for a standalone Russian word. Do not rewrite an ongoing phrase.',
        issue_id='kadr-v5-tts-word-001',
        input=dict(voice_text=['дракон.', 'спасибо!', 'дракона.', 'Дракон.', 'и потом...', 'кВт', 'он...']),
        conditions={},expected=[Assertion(name='Input to voice',path=['result'],
            value=['Дракон.', 'Спасибо!', 'Дракона.', 'Дракон.', 'и потом...', 'кВт', 'он...'])]))
    cases.append(Case(id=suite+'.seek_during_progress',suite=suite,target='mechanics',
        origin='Sintel, seek from an active mix to 90.21 s, 13 December 2026.',
        rationale='A generation change in the progress callback cancels only that request. Drain its reply.',
        issue_id='kadr-v5-seek-progress-001',
        input=dict(seek_during_progress=True),conditions={},
        expected=[Assertion(name='Cancelled and drained',path=['result'],value=[True,True,True])]))
    for name,first,second,cost in [('cold',5.87,.58,.58),('warm',.48,None,.48),('slow',5.87,6.1,6.1)]:
        cases.append(Case(id=suite+'.reason_probe_'+name,suite=suite,target='mechanics',
            origin='Qwen V5 calibration on Sintel, 13 December 2026. Slow and warm controls are synthetic.',
            rationale='Separate initial prompt latency from warmed decision cost. Retain slow warm measurements.',
            issue_id='kadr-v5-reason-cold-001',
            input=dict(first_reason_s=first,repeat_s=second),conditions={},
            expected=[Assertion(name='Budget and calls',path=['result'],value=[cost,1 if second is None else 2])]))
    for name,duration,spans,expected in [
            ('missing_onset',8.,[[2.816,5.12],[7.392,8.]],6.492),
            ('short_duplicate',10.,[[4.992,6.784],[9.184,10.]],8.284),
            ('continuous',10.,[[2.,10.]],10.),
            ('short_pause',8.,[[3.,7.1],[7.392,8.]],8.),
            ('ended',8.,[[6.4,7.65]],8.)]:
        cases.append(Case(id=suite+'.cut_'+name,suite=suite,target='mechanics',
            origin='Sintel at 112.25 s and 154.21 s, measured speech intervals and counterexamples.',
            rationale='Keep a short speech onset at a window edge with the next chunk, without moving PCM.',
            issue_id='kadr-v5-asr-boundary-001',
            input=dict(window_s=duration,voice_intervals=spans),conditions={},
            expected=[Assertion(name='Cut inside previous silence',path=['seconds'],value=expected)]))
    for key,data,expected,why in [
        ('resume_prefix',dict(lead=2.,starts=[2.,8.],current=0,through=8.,extra=.8),False,
         'Resolving A inside submission of B must reserve the translation of B before A can be handed to synthesis.'),
        ('held_prefix',dict(lead=2.,starts=[2.,8.],current=1,extra=1.),False,
         'B cannot spend the time needed to release A when both must finish before the next publication.'),
        ('media_reserve',dict(lead=4.65,starts=[8.77],extra=2.4,recognition=5.8),False,
         'Sintel 152.87 s: a new non-preemptible analysis can block synthesis after a wait.'),
        ('long_lead',dict(lead=65.,starts=[69.],span=8.,extra=12.),True,
         'Available playout slack can pay for a long refinement regardless of read size.'),
        ('short_read',dict(lead=65.,starts=[69.],span=1.,extra=12.),True,
         'A short read cannot revoke the same available slack.'),
        ('tight_queue',dict(lead=3.,starts=[3.,3.2,3.4],span=12.,extra=1.),False,
         'A refinement before the first line must not delay the last line.'),
        ('statement',dict(text='I thought you had already told him.'),True,
         'An unresolved addressee in ADD example 17 can justify waiting even without a question mark.'),
        ('pause',dict(position=60.,at=70.,now=100.),True,
         'A paused player must not spend the ten remaining seconds of playback.'),
        ('spike',dict(samples=[.4]*12+[17.44]+[.5]*4),True,
         'A single retry must not set the cost of the next 64 translations.')]:
        cases.append(Case(id=suite+'.playout_'+key,suite=suite,target='mechanics',
            origin='Synthetic playback queue control.',
            rationale=why,issue_id='kadr-v5-playout-'+key,
            input=dict(budget_probe=key,**data),conditions={},
            expected=[Assertion(name='Playout budget',path=['result'],value=expected)]))
    for key, lead, wait, slow, reason in [
        ('clear', 16., 0., 0, 'admitted'),
        ('contention', 16., 8.64, 0, 'admitted'),
        ('short', 1., 0., 0, 'insufficient_time'),
        ('empty', 0., 8.64, 0, 'no_ready_audio'),
        ('retry', 16., 8.64, 1, 'admitted'),
        ('overload', 16., 0., 4, 'insufficient_time')]:
        cases.append(Case(id=suite+'.opera_'+key,suite=suite,target='mechanics',
            origin='Controlled replay with synthetic text and clocks.',
            rationale='Charge measured execution separately from media contention. Audit admission even without Reason.',
            issue_id='kadr-v5-opera-admission',
            input=dict(opera_lead=lead,wait=wait,slow=slow),conditions={},
            expected=[Assertion(name='V5 budget and tool calls',path=['result'],
                value=[reason, ['reason','reconcile','translate'] if reason=='admitted' else ['translate'], .5, wait])]))
    cases.append(Case(id=suite+'.reset_edit',suite=suite,target='mechanics',
        origin='V5 local review, simulated Ollama disconnect after a positive check.',
        rationale='Record the failed optional edit and translate the original ASR once.',
        issue_id='kadr-v5-reset-edit-1215',
        input=dict(opera_lead=16.,wait=0.,slow=0,reset_edit=True),conditions={},
        expected=[Assertion(name='Keep ASR',path=['result'],
            value=[['reason','reconcile','translate','Tu es là ?'],['reconcile'],'Ты здесь?'])]))
    for issue, mode, texts, expected in [
        ('V5-SLOTS-VOICE-1215','voice',['Before.', 'We saw', 'land.'], 'B'),
        ('V5-SLOTS-CANCEL-1215','cancel',['First.', 'Second.'], True),
    ]:
        cases.append(Case(id=suite+'.slots_'+mode,suite=suite,target='mechanics',
            origin='V5 dual-slot review, 15 December 2026',
            rationale='Preserve speaker identity across assembly and interrupt pending Reason on sibling failure.',
            issue_id=issue,
            input=dict(slots_probe=mode,texts=texts),conditions={},
            expected=[Assertion(name=issue,path=['result'],value=expected)]))
    cases.append(Case(id=suite+'.language_694',suite=suite,target='mechanics',
        origin='Synthetic language labels for independent audio tracks.',
        rationale='Keep the first known source language with speech per audio track across seeks.',
        issue_id='V5-LANG-694-1215',
        input=dict(language_blocks=[[0,'en',False],[0,'und',True],[0,'ko',True],
                                    [0,'en',True],[1,'fr',True],[0,'en',True]]),conditions={},
        expected=[Assertion(name='Source language',path=['result'],value=['en','und','ko','ko','fr','ko'])]))
    return source_annotations(cases)


def invoke(inputs,conditions,translator):
    from evals.suites import dialogue_probes as v5
    if 'language_blocks' in inputs:
        from engine.audio_translation.playback.source import source_language
        languages={}
        return dict(result=[source_language(languages,*block) for block in inputs['language_blocks']])
    if 'slots_probe' in inputs:
        from evals.suites.slot_control import replay
        return replay(**inputs)
    if 'opera_lead' in inputs:
        from evals.suites.playout_control import replay
        return replay(**inputs)
    if 'budget_probe' in inputs:
        probe=inputs['budget_probe']
        if probe=='statement':
            data=dict(target=dict(text=inputs['text'],speaker_id='A'),facts={},subtitles=[])
            return dict(result='wait_context' in v5.candidates(data,['wait_context'],{'extract_facts'}))
        if probe=='pause':
            from engine.audio_translation.playback.queue import Deadlines
            from engine.audio_translation.playback.deadline import PlaybackClock
            from unittest.mock import patch
            clock=PlaybackClock(dict(position_s=inputs['position'],paused=True,rate=1.),inputs['now'])
            with patch('time.monotonic',return_value=inputs['now']):
                return dict(result=Deadlines(0.,0.).due(inputs['at'],clock)==inputs['now']+inputs['at']-inputs['position'])
        if probe=='spike':
            from engine.audio_translation.reasoning.adaptive_costs import AdaptiveCosts
            costs=AdaptiveCosts(playout=True)
            for value in inputs['samples']:costs.record('m','translate',value)
            return dict(result=costs.estimate('m','translate')<1.)
        from engine.audio_translation.playback.playout_budget import Work,queue_limit
        tasks={i:Work(at) for i,at in enumerate(inputs['starts'])}
        if inputs.get('current')==1:tasks[0]=Work(inputs['starts'][0],True)
        if 'recognition' in inputs:
            import threading
            from types import SimpleNamespace
            from engine.audio_translation.playback.playout_budget import PlayoutBudget
            from engine.audio_translation.playback.deadline import PlaybackClock
            from engine.audio_translation.playback.queue import Deadlines
            from engine.audio_translation.reasoning.adaptive_costs import AdaptiveCosts
            costs=AdaptiveCosts(playout=True)
            for key,value in [('recognition',inputs['recognition']),('tts',.3),('translate',.7)]:
                costs.record('m',key,value)
            clock=PlaybackClock(dict(position_s=1.,rate=1.,paused=False),0.)
            budget=PlayoutBudget(threading.RLock(),costs,'m',Deadlines(0.,0.),dict(playback_clock=clock),
                                 dict(ready_until_s=1.+inputs['lead']),lambda:0.)
            budget.recognized(tasks)
            cycle=SimpleNamespace(trace_id=0,data=dict(target=dict(start_s=tasks[0].start)),job={},translation=None)
            budget.refresh(cycle)
            until=cycle.job['_optional_until']
        else:
            opts={'through':inputs['through']} if 'through' in inputs else {}
            until=queue_limit(0.,inputs['lead'],tasks,inputs.get('current',0),float,.7,.3,.05,**opts)
        return dict(result=until>inputs['extra']+1.)
    if 'voice_intervals' in inputs:
        from engine.media.recognition.speech_boundary import choose_end
        return dict(seconds=round(choose_end(inputs['window_s'],inputs['voice_intervals']),4))
    if 'first_reason_s' in inputs:
        from engine.audio_translation.reasoning.calibration import reason_probe
        from engine.audio_translation.reasoning.adaptive_costs import AdaptiveCosts
        costs=AdaptiveCosts()
        calls=[]
        def probe(name,operation):
            calls.append(name)
            costs.record('local',name,inputs['first_reason_s'] if len(calls)==1 else inputs['repeat_s'])
        recheck=reason_probe(costs,'local',probe,lambda:None)
        if recheck:probe('reason',None)
        return dict(result=[costs.estimate('local','reason'),len(calls)])
    if 'seek_during_progress' in inputs:
        import time,threading
        from types import SimpleNamespace
        from engine.shared.process import Worker
        worker=Worker('fixture',None)
        worker.cancel=threading.Event()
        replies=iter([('progress',(('mix',),{})),('result',None),('result','next')])
        worker.pipe=SimpleNamespace(poll=lambda _:True,recv=lambda:next(replies))
        def report(message):
            raise InterruptedError()
        kind,result=worker._receive(time.monotonic()+1,lambda:None,report,{})
        return dict(result=[worker.cancel.is_set(),kind=='failure' and result.kind=='InterruptedError',
                            next(replies)==('result','next')])
    if 'voice_text' in inputs:
        from engine.media.synthesis.service import voice_text
        return dict(result=[voice_text(t) for t in inputs['voice_text']])
    if 'fit_cue' in inputs:
        from engine.media.mixing.timing import placement
        start,end,raw,following,limit=inputs['fit_cue']
        rate=44100
        left,_,tempo=placement(dict(start_s=start,end_s=end),start,round((limit-start)*rate),
                               following,round(raw*rate),rate)
        return dict(result=[start+left/rate,round(tempo,4)])
    if 'whisper' in inputs:
        from engine.context.subtitles.multilingual import signals
        from types import SimpleNamespace
        line=dict(id=1,source_id='a',speaker_id='A',text='I was ready.',start_s=0.,end_s=2.)
        subtitle=dict(source_kind='subtitle',source_id='sub-pl:0',language='pl',translated_hint=True,
            start_s=0.,end_s=2.,speaker_id=None,text=inputs['whisper'],annotations=dict(speaker='Anna',directions=['whispering']))
        return dict(result=next((gender for role,gender,_ in signals(subtitle) if role=='speaker_gender'),None))
    if 'vtt' in inputs:
        from engine.context.subtitles.text import parse
        cue=parse(inputs['vtt'].encode(),'.vtt')[0]
        return dict(result=[(cue.annotations or {}).get('speaker'),cue.text])
    if 'subtitle_case' in inputs:
        from engine.context.subtitles.multilingual import role_clues
        texts=dict(en='I left.',pl='Wyszłam.',ru='Я ушёл.')
        value=dict(language='en',target=dict(start_s=0.,end_s=1.,text=texts['en']),observations=[],
            subtitles=[dict(language=k,source_id='sub-'+k+':0',text=texts[k],start_s=0.,end_s=1.) for k in inputs['languages']])
        if inputs['subtitle_case']=='focus':return dict(result=v5.focus_sources(value,None)[0]['language'])
        return dict(result=role_clues(value).get('speaker_gender',{}).get('value','unknown'))
    if 'decision' in inputs:
        from types import SimpleNamespace
        model=SimpleNamespace(_chat=lambda *args:inputs['decision'])
        result=v5.review(model,dict(lines=[dict(source='No.',draft='Да.')]))
        return dict(result=result['status'])
    if 'voice' in inputs:
        from engine.audio_translation.reasoning.v5 import voice_hint
        return dict(result=(voice_hint(inputs['voice']) or {}).get('gender'))
    if 'source' in inputs:
        target=dict(text=inputs['source'])
        return dict(result=v5.review_risk(dict(target=target,subtitles=[],facts={}),target,inputs['draft'],None))
    if 'past' in inputs:
        rows=[dict(source_id=f'past-{i}',start_s=i,end_s=i+1,speaker_id='A') for i in range(inputs['past'])]
        context=dict(target=dict(start_s=12,end_s=13,speaker_id='A'),observations=rows,subtitles=[])
        return dict(result=v5.focus_sources(context,None)[0]['source_id'])
    if 'lead' in inputs:
        from engine.media.pcm import available
        from engine.media.recognition.speech_boundary import stream_end
        position=inputs['lead']
        end=stream_end(position,0.,available({},300.,300.),300.,inputs['span'],44100)
        return dict(seconds=end-position)
    if 'http_statuses' in inputs:
        from engine.audio_translation.translation.transport import RunnerError, required_translation
        statuses=iter(inputs['http_statuses'])
        def request():
            code=next(statuses)
            if code!=200:raise RunnerError(code)
            return dict(translated=True)
        return required_translation(request,lambda:None)
    from types import SimpleNamespace
    from engine.media.recognition.words import group_words
    words=[SimpleNamespace(word=w,start=a,end=b) for w,a,b in inputs['words']]
    segment=SimpleNamespace(words=words,no_speech_prob=.01,avg_logprob=-.1)
    turns=[dict(speaker=s,start=a,end=b) for s,a,b in inputs['turns']]
    return dict(texts=[r['text'] for r in group_words([segment],turns,0,1.,join_orphans=True)])
