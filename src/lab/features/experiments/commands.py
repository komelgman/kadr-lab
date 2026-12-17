"""Commands for the local laboratory registry."""

def dispatch(engine, action, args, settings):
    fields={'experiments/create':{'conditions','idempotency_key'},
            'experiments/get':{'experiment_id'},'experiments/list':{'before'}}
    allowed=fields.get(action)
    if allowed is None or set(args)-allowed:
        raise ValueError('Неверная команда опыта.')
    if action=='experiments/create':
        conditions=args.get('conditions')
        options=conditions.get('experiment') if isinstance(conditions,dict) else None
        # Retain explicit values from existing automation and older lab clients.
        if isinstance(options,dict) and 'lookahead_s' not in options:
            seconds=settings.read(public=True)['lookahead_s']
            conditions=dict(conditions,experiment=dict(options,lookahead_s=seconds))
        return engine.experiment_create(conditions,args.get('idempotency_key'))
    if action=='experiments/get':return engine.experiment_get(args.get('experiment_id'))
    return engine.experiment_list(args.get('before'))
