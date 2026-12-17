def use_decoder(self):
    from unittest.mock import patch
    from io import BytesIO
    from types import SimpleNamespace
    def decoder(client,source,start,end):
        return 0,SimpleNamespace(stdout=BytesIO(bytes((end-start)*8)),wait=lambda **_:0,poll=lambda:0)
    self.enterContext(patch('lab.features.experiments.feed.decoder',decoder))
