"""From src: python -m evals --suite all --mode scripted --output <private directory>."""
import argparse,json
from pathlib import Path
from evals.suites import cases
from evals.runner import run
from evals.comparison import compare
from evals.reporting import read,write_json


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--suite',default='all')
    parser.add_argument('--case',help='Comma-separated stable case IDs.')
    parser.add_argument('--mode',choices=['scripted','local','recorded'],default='scripted',
                        help='Set absolute KADR_OLLAMA_DIR and OLLAMA_MODELS paths for local runs.')
    parser.add_argument('--repeat',type=int,default=1)
    parser.add_argument('--recorded',type=Path)
    parser.add_argument('--compare',type=Path,nargs=2,metavar=('BASELINE','CANDIDATE'))
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args(argv)
    try:
        if args.compare:
            if args.case or args.recorded or args.mode!='scripted' or args.repeat!=1 or args.suite!='all':
                parser.error('Comparison cannot be combined with execution options.')
            report=compare(*(read(p) for p in args.compare));args.output.mkdir(parents=True,exist_ok=False)
            write_json(args.output/'comparison.json',report)
            text=f"# Сравнение эвалов\n\nСопоставимы: {report['comparable']}.\n\n"
            panel=report['quality']
            delta='нет оценки' if panel['delta_pp'] is None else f"{panel['delta_pp']:+.2f} п. п."
            text+=f"Оценено в обеих версиях {panel['paired']}. Изменение доли успешных проверок {delta}.\n\n"
            for name in ('new_errors','new_missing'):
                text+=f"{name}: {', '.join(panel[name]) or '—'}\n\n"
            for name in ('reasons','lost_coverage','gained_coverage','regressions','check_regressions','improvements','check_improvements','added','removed','incompatible'):
                text+=f"{name}: {', '.join(report[name]) or '—'}\n\n"
            (args.output/'summary.md').write_text(text,encoding='utf-8')
            print(text)
            return int(not report['comparable'] or any(panel[k] for k in
                ('new_errors','new_missing','lost_coverage','regressions'))
                or bool(report['check_quality']['lost_coverage']) or bool(report['check_regressions']))
        selected=cases(args.suite)
        if args.case:
            ids=args.case.split(',');available={c.id for c in selected}
            if len(set(ids))!=len(ids) or set(ids)-available:parser.error('Unknown or duplicate case ID in selected suites.')
            selected=[c for c in selected if c.id in ids]
        report=run(selected,args.output,mode=args.mode,repeat=args.repeat,recording=args.recorded)
    except (ValueError,OSError,KeyError,TypeError) as error:parser.error(str(error))
    print(json.dumps(report['summary'],ensure_ascii=False))
    return int(not report['completed'] or any(r['status'] in ('failed','error','needs_review') for r in report['trials']))


if __name__=='__main__':raise SystemExit(main())
