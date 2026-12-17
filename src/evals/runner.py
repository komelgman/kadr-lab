"""One model owner and durable per-case results for every intellectual-core suite."""
import copy,time
from contextlib import nullcontext, contextmanager
from datetime import datetime,timezone
from pathlib import Path
from engine.audio_translation.translation.provider import MODEL
from engine.shared.measurements import snapshot
from evals.contracts import fingerprints,digest
from evals.scoring import grade
from evals.suites import invoke
from evals.transport import RecordedTranslator,ReplayMismatch
from evals.reporting import VERSION,provenance,save,index,read


@contextmanager
def reason_model(mode,directory):
    if mode=='scripted':
        yield None
        return
    from engine.media.backends.runtime import ModelRuntime
    from engine.audio_translation.translation.transport import make_translator
    owner=ModelRuntime(directory)
    owner.acquire_gpu()
    try:
        model=make_translator(directory,lambda:None)
        try:
            model.preload()
            yield model
        finally:model.close()
    finally:owner.release_gpu()


def trial(case,repeat):
    return dict(case_id=case.id,revision=case.revision,suite=case.suite,repeat=repeat,
        origin=case.origin,rationale=case.rationale,reference_status=case.reference_status,issue_id=case.issue_id,reference_context=copy.deepcopy(case.reference_context),
        input=copy.deepcopy(case.input),conditions=copy.deepcopy(case.conditions),expected=[e.model_dump() for e in case.expected],
        fingerprints=fingerprints(case),target=case.target,status='not_run',reason='pending',
        measurement_kind='not_measured',requests=[],checks=[],actual=None,measurements={})


def load_recording(path,cases):
    report=read(path)
    try:rows=index(report)
    except (ValueError,KeyError,TypeError) as error:raise ReplayMismatch(str(error)) from None
    count=report.get('repeat',1)
    if type(count) is not int or count<1:raise ReplayMismatch('Invalid recorded repetition count.')
    wanted={(c.id,n):c for n in range(1,count+1) for c in cases}
    if set(wanted)!=set(rows):raise ReplayMismatch('Selected cases/repetitions differ from the recording.')
    for key,case in wanted.items():
        row=rows[key]
        if row['fingerprints']!=fingerprints(case) or row['revision']!=case.revision or row['suite']!=case.suite:
            raise ReplayMismatch('Recorded case input, conditions or reference changed.')
    original=report.get('recording',{}).get('original_mode',report['mode'])
    if original not in ('local','remote','scripted'):raise ReplayMismatch('Unknown recording origin.')
    return report,rows,count,dict(original_mode=original,report_sha256=digest(report),source_provenance=report.get('provenance'))


def run(cases,output,mode='scripted',repeat=1,recording=None,model_factory=None,model_metadata=None):
    cases=list(cases);output=Path(output)
    if not cases or len({c.id for c in cases})!=len(cases):raise ValueError('Select nonempty cases with unique IDs.')
    if mode not in ('scripted','local','remote','recorded') or type(repeat) is not int or repeat<1:raise ValueError('Invalid mode or repetition count.')
    if (mode=='recorded')!=(recording is not None):raise ValueError('Only recorded mode requires a recording.')
    if model_metadata is not None and (mode not in ('local','remote') or not isinstance(model_metadata,dict) or not isinstance(model_metadata.get('id'),str) or not model_metadata['id']):
        raise ValueError('Explicit model metadata requires a model run and model ID.')
    if mode=='remote' and (model_factory is None or model_metadata is None):raise ValueError('Remote runs require an explicit runtime and model identity.')
    previous={};origin=None;original_mode=mode;source=None
    if mode=='recorded':
        if repeat!=1:raise ValueError('Recorded mode preserves original repetitions.')
        source,previous,repeat,origin=load_recording(recording,cases);original_mode=origin['original_mode']
    output.mkdir(parents=True,exist_ok=False)
    rows=[trial(c,n) for n in range(1,repeat+1) for c in cases]
    grader=digest(Path(__file__).with_name('scoring.py').read_text(encoding='utf8'))
    report=dict(version=VERSION,grader=grader,mode=mode,repeat=repeat,completed=False,stop_reason=None,
        started_at=datetime.now(timezone.utc).isoformat(),model=source['model'] if source else
            copy.deepcopy(model_metadata) if model_metadata is not None else
            dict(id=MODEL,artifact_sha256=None,parameters=dict(temperature=0,max_tokens=1800,requested_context=4096)) if mode=='local' else None,
        provenance=provenance(),trials=rows)
    if origin:report['recording']=origin
    save(output,report)
    eligible_model=mode in ('local','remote') and any(c.target=='model' and c.conditions.get('implemented',True) and c.conditions.get('local_eligible',True) for c in cases)
    if model_factory is None:
        model_factory=reason_model
    if eligible_model:(output/'runtime').mkdir()
    owner=model_factory(mode,output/'runtime') if eligible_model else nullcontext(None)
    try:
        with owner as model:
            if eligible_model and model_metadata is not None and getattr(model,'model_id',None)!=model_metadata['id']:
                raise ValueError('Runtime model does not match reported model ID.')
            for row in rows:
                case=next(c for c in cases if c.id==row['case_id'])
                if case.conditions.get('implemented') is False:
                    row['reason']=case.conditions.get('not_run_reason','tool_not_implemented');save(output,report);continue
                if original_mode in ('local','remote') and not case.conditions.get('local_eligible',True):
                    row['reason']='scripted_fault_control_not_a_model_probe';save(output,report);continue
                records=previous[(case.id,row['repeat'])]['requests'] if mode=='recorded' else None
                chat=RecordedTranslator(model=model if case.target=='model' else None,responses=case.scripted_responses,
                                        recorded=records,original_mode=original_mode if case.target=='model' else 'scripted')
                began=time.monotonic()
                try:
                    actual=invoke(case.suite,copy.deepcopy(case.input),copy.deepcopy(case.conditions),chat)
                    chat.finish();row['actual']=actual;row['status'],row['checks']=grade(case,actual)
                    row.pop('reason',None)
                except ReplayMismatch:
                    report['stop_reason']='incompatible_recording';raise
                except KeyboardInterrupt:
                    row['reason']='interrupted';report['stop_reason']='interrupted';break
                except Exception as error:
                    if mode=='recorded':chat.finish()
                    row.update(status='error',reason=type(error).__name__,error=dict(type=type(error).__name__,message=str(error)))
                finally:
                    row['requests']=chat.calls
                    row['measurements']=dict(elapsed_wall_s=time.monotonic()-began,request_wall_s=chat.latencies,
                        llm_calls=len(chat.calls) if mode in ('local','remote') and case.target=='model' else 0,
                        diagnostics=snapshot(chat.measurements))
                    row['measurement_kind']='model_quality' if mode in ('local','remote') and case.target=='model' and chat.calls else \
                        'replayed_model' if mode=='recorded' and original_mode in ('local','remote') and case.target=='model' and chat.calls else 'mechanics'
                    save(output,report)
                print(f"{row['repeat']} {case.id}: {row['status']}",flush=True)
            else:
                report['completed']=any(r['status']!='not_run' for r in rows)
                if not report['completed']:report['stop_reason']='no_executable_cases'
    except ReplayMismatch:
        report['stop_reason']='incompatible_recording'
        save(output,report);raise
    except KeyboardInterrupt:report['stop_reason']='interrupted'
    except Exception as error:
        report['completed']=False;report['stop_reason']='model_start_or_close_failed'
        report['runtime_error']=dict(type=type(error).__name__,message=str(error))
    finally:
        report['ended_at']=datetime.now(timezone.utc).isoformat();save(output,report)
    return report
