"""Immutable run directories, durable snapshots and auditable report validation."""
import json,subprocess,time
from pathlib import Path
import evals
from evals.contracts import digest,reference_digest

VERSION='intelligence-evals/1'
STATUSES={'passed','failed','error','needs_review','not_run'}


def provenance():
    root=Path(__file__).resolve().parents[1]
    sources={str(p.relative_to(root)).replace('\\','/'):p.read_text(encoding='utf-8').replace('\r\n','\n')
             for name in ('engine','evals') for p in sorted((root/name).rglob('*.py'))}
    # Include explicitly selected catalogue extensions without exposing local paths.
    for i, directory in enumerate(evals.__path__):
        base=Path(directory).resolve()
        if base==root/'evals':continue
        for path in base.rglob('*'):
            if path.suffix in ('.py','.json') and path.is_file():
                sources[f'catalogue-{i}/{path.relative_to(base).as_posix()}']=path.read_text(encoding='utf-8')
    try:head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True,stderr=subprocess.DEVNULL).strip()
    except (OSError,subprocess.CalledProcessError):head=None
    return dict(git_head=head,source_sha256=digest(sources))


def write_json(path,value):
    path=Path(path);temporary=path.with_suffix(path.suffix+'.tmp')
    temporary.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    for attempt in range(10):
        try:
            temporary.replace(path)
            return
        except PermissionError as error:
            # Windows may briefly deny replacement while another process reads the report.
            if getattr(error,'winerror',None)!=5 or attempt==9:raise
            time.sleep(min(1.,.05*(2**attempt)))


def save(directory,report):
    from evals.scoring import summarize
    report['summary']=summarize(report['trials'])
    write_json(Path(directory)/'report.json',report)
    lines=['# Эвалы интеллектуального ядра','',f"Режим: {report['mode']}. Серия завершена: {report['completed']}.",
           '', 'Прохождение scripted/replay не является новым измерением качества модели.','',
           '| Набор | Всего | Passed | Failed | Error | Review | Not run | Доля прохождения |',
           '|---|---:|---:|---:|---:|---:|---:|---:|']
    for name,s in report['summary'].items():
        rate='—' if s['pass_rate'] is None else f"{s['pass_rate']:.1%}"
        lines.append(f"| {name} | {s['planned']} | {s['passed']} | {s['failed']} | {s['error']} | {s['needs_review']} | {s['not_run']} | {rate} |")
    if report.get('stop_reason'):lines.extend(['',f"Остановка: {report['stop_reason']}"])
    lines.extend(['','## Случаи для разбора',''])
    for row in report['trials']:
        if row['status']!='passed':
            bad=', '.join(c['name'] for c in row.get('checks',[]) if c['status']!='passed')
            lines.append(f"- `{row['case_id']}#{row['repeat']}`: {row['status']}; {bad or row.get('reason','')}.")
    (Path(directory)/'summary.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')


def index(report,*,complete=True):
    if report.get('version')!=VERSION:raise ValueError('Unsupported evaluation report version.')
    if complete and report.get('completed') is not True:raise ValueError('A partial report is not a complete baseline.')
    if not report.get('trials'):raise ValueError('An empty report is not a baseline.')
    if complete and all(r.get('status')=='not_run' for r in report['trials']):raise ValueError('An unexecuted report is not a baseline.')
    result={}
    for row in report['trials']:
        key=(row['case_id'],row['repeat'])
        if key in result or type(row['repeat']) is not int or row['repeat']<1:raise ValueError('Duplicate or invalid trial identity.')
        if row['status'] not in STATUSES:raise ValueError('Invalid trial status.')
        expected=dict(input_sha256=digest(dict(input=row['input'],conditions=row['conditions'])),
            reference_sha256=reference_digest(row['expected'],row['reference_status'],row['rationale'],row.get('reference_context')))
        if row.get('fingerprints')!=expected:raise ValueError('Report input/reference fingerprints do not match its contents.')
        for request in row.get('requests',[]):
            if not isinstance(request,dict) or ('response' in request)==('error' in request):raise ValueError('A recorded request requires exactly one response or error.')
            value=request.get('request')
            if not isinstance(value,dict) or not isinstance(value.get('system'),str) or not isinstance(value.get('data'),(dict,str) if value.get('transport')=='ollama-native' else dict) or not isinstance(value.get('schema'),dict):
                raise ValueError('Invalid recorded request structure.')
            if 'error' in request and (not isinstance(request['error'],dict) or not isinstance(request['error'].get('type'),str) or not isinstance(request['error'].get('message'),str)):
                raise ValueError('Invalid recorded error structure.')
            if request.get('request_sha256')!=digest(request.get('request')):raise ValueError('Recorded request fingerprint differs from its content.')
        result[key]=row
    return result


def read(path):
    with Path(path).open(encoding='utf-8') as handle:return json.load(handle)
