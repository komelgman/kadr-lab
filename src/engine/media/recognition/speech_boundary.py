"""Keep short, isolated speech onsets off a hard streaming window edge."""


# Keep two seconds of recognition context beyond the last committed word
# when sustained speech fills a Whisper input without a detectable pause.
MAX_INPUT_S = 28.


def stream_end(position, carried, horizon, target, span, rate):
    return round(min(target,horizon,position+min(MAX_INPUT_S,span+carried))*rate)/rate


def word_cut(segments, duration):
    words=[word for segment in segments for word in segment.words or ()]
    return max((word.end for i,word in enumerate(words)
                if 0 < word.end <= duration-2 and
                (i+1==len(words) or word.end<=words[i+1].start)),default=None)


def choose_end(duration, intervals):
    if not intervals or duration < 4:
        return duration
    onset, stop = intervals[-1]
    previous = intervals[-2][1] if len(intervals) > 1 else 0.
    # Require an open, short tail and a real pause. VAD often starts after a soft consonant.
    if (duration-stop > .03 or not .10 <= duration-onset <= 1.25
            or onset-previous < 1.4):
        return duration
    return onset-.90


def stable_cut(duration, intervals):
    """Commit a pause. An unfinished voice with no preceding pause needs more input."""
    if not intervals or duration - intervals[-1][1] >= .35:
        return duration
    for left, right in reversed(list(zip(intervals, intervals[1:]))):
        if right[0] - left[1] >= .32:
            return (left[1] + right[0]) / 2
    if intervals[-1][0] >= 1. and len(intervals) == 1:
        return intervals[0][0] - .5
    return None


def speech_end(audio, rate, *, streaming=False):
    from scipy.signal import resample_poly
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    mono=resample_poly(audio.mean(axis=1),16000,rate).astype('float32')
    voice=get_speech_timestamps(mono,VadOptions(min_silence_duration_ms=250,speech_pad_ms=0))
    choose = stable_cut if streaming else choose_end
    return choose(len(audio)/rate,[(t['start']/16000,t['end']/16000) for t in voice])


def read_block(read, context, start, end, rate, detector):
    """Carry raw PCM once, scoped by the media service to this session and generation."""
    import numpy as np
    prefix=context.pop('source_prefix',None)
    left,right=round(start*rate),round(end*rate)
    if prefix is None:
        source=read(start,end)
    else:
        after=left+len(prefix)
        if after>right:
            raise ValueError('Отложенный звук выходит за границу окна.')
        if after==right:
            return prefix,end
        source=np.concatenate((prefix,read(after/rate,end)))
    if len(source)!=right-left:
        raise ValueError('Нарушена длительность входного блока звука.')
    if detector is None:
        return source,end
    cut=detector(source,rate)
    if cut is None:
        context['source_tail']=source
        return None,start
    count=round(cut*rate)
    if not 0<count<=len(source):
        raise ValueError('Неверная граница распознавания.')
    if count<len(source):
        context['source_tail']=source[count:].copy()
    return source[:count],(left+count)/rate
