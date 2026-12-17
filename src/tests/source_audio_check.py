"""CPU/FFmpeg integration: selected container stream is what the original URL plays."""
from pathlib import Path
import subprocess,tempfile,unittest
import numpy as np
import imageio_ffmpeg
class SourceAudioCheck(unittest.TestCase):
    def test_real_container_indices_have_distinct_original_sound_and_revoke(self):
        import sys
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
        from engine.audio_translation.playback.source_audio import SourceAudio
        from engine.audio_translation.playback.audio import RATE
        from engine.audio_translation.sessions import signature
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'two-tracks.mp4'
            subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),'-hide_banner','-loglevel','error','-f','lavfi','-i','color=size=64x64:rate=10:duration=4',
                '-f','lavfi','-i','sine=frequency=440:sample_rate=44100:duration=4','-f','lavfi','-i','sine=frequency=880:sample_rate=44100:duration=4',
                '-map','0:v','-map','1:a','-map','2:a','-c:v','libx264','-preset','ultrafast','-c:a','aac','-metadata:s:a:0','language=eng',
                '-metadata:s:a:1','language=fra','-y',str(path)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
            frequencies=[]
            for track in (1,2):
                audio=SourceAudio(path,track,1,4,signature(path))
                raw=audio.read(len(audio.header),RATE*4)
                mono=np.frombuffer(raw,dtype='<i2').reshape(-1,2).mean(axis=1)
                peak=np.argmax(np.abs(np.fft.rfft(mono)))*RATE/len(mono)
                frequencies.append(peak);self.assertAlmostEqual(len(mono)/RATE,1)
                audio.close()
                with self.assertRaises(OSError):audio.read(0,44)
            self.assertLess(abs(frequencies[0]-440),3);self.assertLess(abs(frequencies[1]-880),3)
if __name__=='__main__':unittest.main()
