"""Finite scene mixing in the original sample timebase."""
import numpy as np


def compose(original, vocals, placements, rate, *, allow_overlap=False, block_frames=None):
    original=np.asarray(original,dtype=np.float32)
    vocals=np.asarray(vocals,dtype=np.float32)
    if original.ndim!=2 or original.shape!=vocals.shape or not len(original) or rate<=0:
        raise ValueError("Несовместимые размеры исходного звука и выделенной речи.")
    if not np.isfinite(original).all() or not np.isfinite(vocals).all():
        raise ValueError("Повреждён исходный звук.")
    if not placements: return original.copy()
    tracks=[]
    duck=np.ones(len(original),np.float32)
    previous=0
    voices=set()
    for item in placements:
        uid=item.get('utterance_id')
        if (allow_overlap and not uid) or (uid is not None and uid in voices):
            raise ValueError("Отсутствует или повторяется идентификатор озвученной реплики.")
        if uid is not None:voices.add(uid)
        left,right=item["start_frame"],item["end_frame"]
        wave=np.asarray(item["wave"],dtype=np.float32)
        if type(left) is not int or type(right) is not int or not 0<=left<right<=len(original) or (not allow_overlap and left<previous):
            raise ValueError("Неверный или пересекающийся интервал озвучки.")
        if wave.ndim!=1 or not len(wave) or len(wave)>right-left or not np.isfinite(wave).all():
            raise ValueError("Русская реплика не помещается в свой интервал.")
        tracks.append((left,wave))
        duck[left:right]=.06
        fade=min(round(.04*rate),left)
        if fade: duck[left-fade:left]=np.minimum(duck[left-fade:left],np.linspace(1,.06,fade))
        fade=min(round(.04*rate),len(duck)-right)
        if fade: duck[right:right+fade]=np.minimum(duck[right:right+fade],np.linspace(.06,1,fade))
        previous=right
    # A fitted track belongs to its utterance. Read its intersection with
    # each output block, without re-synthesizing or re-starting the wave.
    size=len(original) if block_frames is None else block_frames
    if type(size) is not int or size<=0:raise ValueError('Недопустимый размер блока.')
    output=np.empty_like(original)
    for begin in range(0,len(original),size):
        end=min(begin+size,len(original))
        speech=np.zeros(end-begin,np.float32)
        for offset,wave in tracks:
            a,b=max(begin,offset),min(end,offset+len(wave))
            if a<b:speech[a-begin:b-begin]+=wave[a-offset:b-offset]
        source=vocals[begin:end]
        mixed=original[begin:end]-source+source*duck[begin:end,None]+speech[:,None]
        output[begin:end]=np.where(np.abs(mixed)<=.9,mixed,np.sign(mixed)*(.9+.08*np.tanh((np.abs(mixed)-.9)/.08)))
    return output
