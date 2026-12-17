"""Monotonic playback anchor. Call under the owning session lock."""
class PlaybackClock:
    def __init__(self,values,now):
        self.position=values['position_s']
        self.rate=values['rate']
        self.paused=values['paused']
        self.received=now

    def update(self,values,now):
        elapsed=0 if self.paused else max(0,now-self.received)*self.rate
        self.position=values.get('position_s',self.position+elapsed)
        self.received=now
        self.rate=values.get('rate',self.rate)
        self.paused=values.get('paused',self.paused)

    def due(self,position):
        if self.paused:return None
        return self.received+(position-self.position)/self.rate
