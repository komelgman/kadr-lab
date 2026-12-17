"""Every physical generation, including quiet outputs, has its own model cost."""
import unittest
from engine.shared.instrumentation import observe
from engine.shared.measurements import snapshot

class SynthesisAttemptsTests(unittest.TestCase):
    def execute(self,values,check=lambda:None):
        from engine.media.synthesis.attempts import synthesize
        self.job={};self.settings=[];self.retries=[];values=iter(values)
        def generate(temperature,laci):self.settings.append((temperature,laci));return next(values)
        def observation(parameters):return observe(self.job,'model.tts','synthesis',['u1'],parameters=parameters)
        return synthesize(generate,bool,check,lambda:self.retries.append(True),observation)

    def test_two_quiet_generations_then_success_are_three_measured_calls(self):
        self.assertTrue(self.execute([False,False,True]))
        meter=snapshot(self.job)['calls']['model.tts']
        self.assertEqual((meter['attempts'],meter['failed'],meter['succeeded'],meter['running']),(3,2,1,0))
        self.assertEqual(self.settings,[(.65,True),(.5,True),(.5,False)]);self.assertEqual(len(self.retries),2)

    def test_exhausted_quiet_generations_are_failed_and_cancellation_stops(self):
        with self.assertRaises(ValueError):self.execute([False,False,False])
        self.assertEqual(snapshot(self.job)['calls']['model.tts']['failed'],3)
        counter=[]
        def cancelled():
            counter.append(True)
            if len(counter)==2:raise InterruptedError()
        with self.assertRaises(InterruptedError):self.execute([True],cancelled)
        meter=snapshot(self.job)['calls']['model.tts']
        self.assertEqual((meter['attempts'],meter['cancelled'],len(self.settings)),(1,1,1))

if __name__=='__main__':unittest.main()
