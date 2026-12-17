"""Bounded physical TTS attempts; quiet output is a failed model attempt."""
from contextlib import nullcontext

class Inaudible(ValueError):pass

def synthesize(generate,valid,check,retry,observation=None):
    for attempt,(temperature,laci) in enumerate(((.65,True),(.5,True),(.5,False)),1):
        check()
        context=observation(dict(attempt=attempt,temperature=temperature,laci=laci)) if observation else nullcontext()
        try:
            with context:
                result=generate(temperature,laci);check()
                if not valid(result):raise Inaudible('Модель сформировала неслышимую реплику.')
            return result
        except Inaudible:
            if attempt==3:raise ValueError('ZONOS не сформировал слышимую реплику после повторных попыток.') from None
            retry()
