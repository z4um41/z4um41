"""Inside context and memory through the Zaum API only; no legacy retry path."""
from client.zaum_model import ZaumModelClient
import runtime_config


class ZaumMemoryClient(ZaumModelClient):
    def birth(self, request):
        return self._call("POST", "/v1/beings", request)

    def dialogue(self):
        return self._call('GET', '/v1/dialogue')

    def bind_work(self, work_id):
        if type(work_id) is not int or work_id <= 0:
            raise ValueError('Memory reads require a positive work ID')
        self.work_ref = f'work:{work_id}'

    def context(self, work_id, sources, previous=None, session_id=None):
        params = [('work_id', str(work_id)), *[('source_key', key) for key in sources]]
        if previous is not None:
            params.append(('previous_engagement', previous))
        if session_id is not None:
            params.append(('session_id', str(session_id)))
        return self._call('GET', '/v1/context', params=params)

    def access(self, room_id):
        return self._call('GET', '/v1/context', params={'room_id': room_id})

    def search(self, query, count=None, scope=None, *, operation):
        return self._call('POST', '/v1/memory/search', {
            'query': query, 'count': runtime_config.installation()['memory']['search_count'] if count is None else count,
            'scope': {} if scope is None else scope, 'operation': operation, 'work_ref': self.work_ref})

    def tool_search(self, query, count=None, scope=None, *, operation):
        return self._call('POST', '/v1/tools/search_memory/calls', {
            'query': query, 'count': runtime_config.installation()['memory']['search_count'] if count is None else count,
            'scope': {} if scope is None else scope, 'operation': operation, 'work_ref': self.work_ref})

    def remember(self, arguments, *, operation):
        return self._call('POST', '/v1/tools/search_memory/calls', {
            **arguments, 'operation': operation, 'work_ref': self.work_ref})
