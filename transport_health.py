"""Content-free transport observations; safe to query from GTK and reader threads."""
import threading
import time

class TransportHealth:
    def __init__(self,clock=time.monotonic):
        self.clock=clock;self.started=clock();self.lock=threading.Lock()
        self.pending={}
        self.sent=0;self.ok=0;self.errors=0;self.delivery_errors=0;self.timeouts=0;self.late=0;self.evicted=0
        self.last_latency=None

    def request(self,ident):
        with self.lock:
            self.sent+=1
            if len(self.pending)>=2048:
                self.pending.pop(next(iter(self.pending)));self.evicted+=1
            self.pending[ident]=self.clock()

    def response(self,ident,error=False):
        with self.lock:
            start=self.pending.pop(ident,None)
            if start is None:self.late+=1;return
            self.last_latency=round(max(0,self.clock()-start)*1000)
            if error:self.errors+=1
            else:self.ok+=1

    def delivery_failed(self,ident):
        with self.lock:
            if self.pending.pop(ident,None) is not None:self.delivery_errors+=1

    def timeout(self,ident):
        with self.lock:
            if self.pending.pop(ident,None) is not None:self.timeouts+=1

    def snapshot(self):
        with self.lock:
            return dict(sent=self.sent,ok=self.ok,errors=self.errors,delivery_errors=self.delivery_errors,
                        timeouts=self.timeouts,late=self.late,evicted=self.evicted,pending=len(self.pending),
                        last_latency_ms=self.last_latency,uptime_s=int(max(0,self.clock()-self.started)))
