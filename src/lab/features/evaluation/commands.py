"""Lab-only evaluation reads snapshots; no reference enters engine requests."""
from pathlib import Path
import copy
from lab.features.evaluation.dataset import GoldenRelease,valid_hash
from lab.features.evaluation.service import evaluate
from lab.features.evaluation.store import ReportStore

class Evaluations:
    def __init__(self,directory,engine,playback):
        self.directory,self.engine,self.playback=Path(directory),engine,playback
        self.reports=None

    def store(self):
        if self.reports is None:self.reports=ReportStore(self.directory)
        return self.reports

    def dispatch(self,action,args):
        allowed={'evaluation/scenes':{'root'},'evaluation/select':set(),'evaluation/run':{'experiment_id','root','clip_id','manifest_sha256'},
                 'evaluation/list':{'experiment_id'},'evaluation/get':{'report_id'},'evaluation/compare':{'before_id','after_id','comparison_mode'}}
        if action not in allowed or set(args)-allowed[action]:raise ValueError('Неверная команда оценщика.')
        if action=='evaluation/select':
            from lab.adapters.picker import select_file
            if not self.playback.picker_lock.acquire(blocking=False):raise ValueError('Окно выбора уже открыто.')
            try:
                value=select_file('Выберите manifest.json Golden Dataset',"Манифест JSON\0*.json\0\0")
                return dict(root=str(Path(value).parent) if value else None)
            finally:self.playback.picker_lock.release()
        if action=='evaluation/scenes':
            release=GoldenRelease(args.get('root'))
            return dict(scenes=release.scenes(),manifest_sha256=release.manifest_sha256)
        if action=='evaluation/run':
            if not valid_hash(args.get('manifest_sha256')):raise ValueError('Сначала выберите и проверьте выпуск Golden Dataset.')
            engine=self.engine();experiment=engine.experiment_get(args.get('experiment_id'))
            if not experiment.get('execution'):raise ValueError('Сначала выполните строгий опыт.')
            session=engine.history_session(experiment['execution']['session_id'])
            if session.get('history',{}).get('status') in ('partial','unavailable'):raise ValueError('История опыта неполна; достоверный отчёт недоступен.')
            return self.store().save(evaluate(experiment,session,args.get('root'),args.get('clip_id'),manifest_sha256=args['manifest_sha256']))
        if action=='evaluation/list':
            result=self.store().list(args.get('experiment_id'))
            return dict(items=[{k:v for k,v in value.items() if k not in ('cases','speaker_mapping','delivery_diagnostics')} for value in result['items']],next_cursor=None)
        if action=='evaluation/get':return self.store().get(args.get('report_id'))
        return self.compare(self.store().get(args.get('before_id')),self.store().get(args.get('after_id')),args.get('comparison_mode','descriptive'))

    @staticmethod
    def compare(before,after,comparison_mode='descriptive'):
        if comparison_mode!='descriptive':raise ValueError('Недоступный режим сравнения.')
        same=(before['source']['sha256']==after['source']['sha256'] and before['range']==after['range'] and
              before['reference']['sha256']==after['reference']['sha256'] and before['reference']['clip_id']==after['reference']['clip_id'] and
              valid_hash(before['reference'].get('manifest_sha256')) and before['reference']['manifest_sha256']==after['reference'].get('manifest_sha256') and
              before['protocol']['sha256']==after['protocol']['sha256'])
        if not same:raise ValueError('Отчёты несопоставимы: отличаются источник, сцена, эталон или протокол.')
        if before.get('execution',{}).get('lookahead_changes') or after.get('execution',{}).get('lookahead_changes'):
            raise ValueError('H менялось внутри опыта. Для сравнения постоянных H нужны отдельные чистые запуски.')
        metrics={}
        for key,a in before['metrics'].items():
            b=after['metrics'][key]
            metrics[key]=dict(before=a,after=b,value_delta=b['value']-a['value'] if a['value'] is not None and b['value'] is not None else None,
                coverage_delta=b.get('coverage',0)-a.get('coverage',0) if a.get('coverage') is not None and b.get('coverage') is not None else None)
        previous={row['reference_id']:row for row in before['cases']};changes=[]
        for row in after['cases']:
            old=previous.get(row['reference_id'])
            if not old:continue
            for field,value in row['checks'].items():
                earlier=old['checks'].get(field)
                if earlier and earlier['status']!=value['status']:changes.append(dict(reference_id=row['reference_id'],field=field,before=earlier['status'],after=value['status']))
        return dict(before_id=before['report_id'],after_id=after['report_id'],comparison_mode=comparison_mode,metrics=metrics,changes=changes,
            execution_diagnostics=dict(before=copy.deepcopy(before.get('execution_diagnostics',dict(availability='not_recorded'))),
                                       after=copy.deepcopy(after.get('execution_diagnostics',dict(availability='not_recorded')))))
