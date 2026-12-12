"""The standard Inside's state adapter. Credentials never enter the record."""
import threading


class RemoteState:
    def __init__(self,client):
        self.client=client
        self.value=client.runtime_state()
        self.lock=threading.RLock()
        self.state=self.value['state']

    def flush(self):
        with self.lock:
            result=self.client.save_runtime_state(self.value['revision'],self.state,
                self.value['self_text'],self.value['dialogue_stop'])
            self.value['revision']=result['revision']

    def read(self):
        return self.value['self_text']

    def update(self,text):
        with self.lock:
            result=self.client.save_runtime_state(self.value['revision'],self.state,text,self.value['dialogue_stop'])
            self.value['revision']=result['revision']
            self.value['self_text']=text

    def stopped(self):
        return self.value['dialogue_stop']

    def stop(self,record):
        with self.lock:
            if self.stopped() is None:
                result=self.client.save_runtime_state(self.value['revision'],self.state,self.value['self_text'],record)
                self.value['revision']=result['revision']
                self.value['dialogue_stop']=record
