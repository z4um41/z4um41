"""BeingClient interface through the single Zaum API, using only Matrix auth."""
import httpx
from client.client import BeingClient


class ZaumBeingClient(BeingClient):
    def __init__(self,origin,*,matrix_token,timeout):
        self._http=httpx.Client(base_url=origin.rstrip('/'),timeout=timeout,trust_env=False,
                               headers={'Authorization':'Bearer '+matrix_token})

    def _call(self,method,target,payload=None,raw=None,content_type='application/json'):
        if raw is not None:
            raise ValueError('Shared Inside store has no blob endpoint')
        result=self._http.request(method,'/v1/inside-store'+target,json=payload)
        if result.status_code >= 400:
            raise RuntimeError(f'Inside store {method} {target}: HTTP {result.status_code}: {result.text}')
        return result.json()

    def runtime_state(self):
        return self._call('GET','/state')

    def save_runtime_state(self,revision,state,self_text,dialogue_stop):
        return self._call('PUT','/state',dict(revision=revision,state=state,self_text=self_text,dialogue_stop=dialogue_stop))

    def configuration(self):
        return self._call('GET','/configuration')

    def claim_birth_room(self):
        return self._call('POST','/birth-room',{})
