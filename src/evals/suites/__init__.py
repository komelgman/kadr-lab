"""Feature-owned corpora and production adapters behind one entry point."""
import importlib

MODULES={name:name for name in ('v5_stream','v5_translation','v5_admission','scoring')}


def cases(suite='all'):
    names=list(MODULES) if suite == 'all' else suite.split(',')
    if len(set(names))!=len(names) or any(n not in MODULES for n in names):raise ValueError('Unknown or duplicate suite.')
    result=[]
    for name in names:
        module=importlib.import_module('evals.suites.'+MODULES[name])
        result.extend(module.cases(name))
    if len({c.id for c in result})!=len(result):raise ValueError('Duplicate evaluation case ID.')
    return result


def invoke(suite,inputs,conditions,translator):
    module=importlib.import_module('evals.suites.'+MODULES[suite])
    return module.invoke(inputs,dict(conditions,suite=suite),translator)
