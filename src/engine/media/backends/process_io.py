"""Bound a source read by the required PCM bytes, even with sparse subtitle output."""
import subprocess
import threading


def read_pcm_window(process,limit,check):
    output=[]
    errors=[]
    failures=[]
    done=threading.Event()

    def read_audio():
        remaining=limit
        try:
            while remaining:
                chunk=process.stdout.read(min(65536,remaining))
                if not chunk:break
                output.append(chunk)
                remaining-=len(chunk)
        except OSError as exc:failures.append(exc)
        finally:done.set()

    def read_errors():
        try:errors.append(process.stderr.read())
        except OSError:pass

    readers=[threading.Thread(target=read_audio,daemon=True),threading.Thread(target=read_errors,daemon=True)]
    for reader in readers:reader.start()
    try:
        while not done.wait(.1):check()
        check()
    finally:
        # Subtitle packets are flushed individually; no later subtitle may extend the audio read.
        if process.poll() is None:process.terminate()
        try:process.wait(timeout=2)
        except subprocess.TimeoutExpired:process.kill();process.wait(timeout=2)
        for reader in readers:reader.join(timeout=2)
        process.stdout.close()
        process.stderr.close()
    if failures:raise failures[0]
    return b''.join(output),b''.join(errors)
