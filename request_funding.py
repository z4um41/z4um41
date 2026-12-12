"""Inside requests over the private dialogue, and the outside's per-work model facade.

The envelope is the only funding limit (openspec/changes/envelope-only-funding): an ask carries no budget and creates
no allowance. It carries attribution, so every attempt the outside makes for it is recorded against that request.
Metadata identifies the request; the model API enforces funding against the open envelope.
"""
import asyncio
import hashlib
import re

REF = re.compile(r'[A-Za-z0-9._:-]{1,200}')
# Asks sent before envelope-only funding also named the request allowance made for them. The binding they carry
# (request_ref and task) is still exact; the allowance id no longer authorizes or caps anything and is not kept.
LEGACY_KEYS = {'allowance', 'request_ref', 'task_sha256'}


def envelope(value, task):
    """Validate an ask's request binding: its stable request_ref and the SHA-256 of its exact task text.

    This attributes work; it authorizes nothing. Returns {request_ref, task_sha256}."""
    if not isinstance(value, dict) or set(value) not in ({'request_ref', 'task_sha256'}, LEGACY_KEYS):
        raise ValueError('an inside request names exactly request_ref and task_sha256')
    if 'allowance' in value and (type(value['allowance']) is not int or value['allowance'] <= 0):
        raise ValueError('a legacy request allowance must be a positive integer')
    if not isinstance(value['request_ref'], str) or not REF.fullmatch(value['request_ref']):
        raise ValueError('request_ref must be a stable operation key')
    if not isinstance(task, str) or not task.strip():
        raise ValueError('an inside request requires its exact task text')
    if value['task_sha256'] != hashlib.sha256(task.encode('utf-8')).hexdigest():
        raise ValueError('the request binding does not name this exact task')
    return {'request_ref': value['request_ref'], 'task_sha256': value['task_sha256']}


def arrived(value, task):
    """The request metadata exactly as an inside message carried it, after envelope() validates it. An ask sent
    before envelope-only funding keeps its request allowance id here, because saved tool executions fingerprint the
    metadata as it arrived; the id is never sent to the model API and limits nothing."""
    envelope(value, task)
    return dict(value)


class AskPending(RuntimeError):
    """A delivery may have committed; retry the same invocation."""


def request_ref(transaction_id):
    """The stable request key of one inside invocation: the same invocation always names the same request."""
    if not isinstance(transaction_id, str) or not transaction_id:
        raise ValueError('an ask requires its durable invocation transaction')
    return 'ask-' + hashlib.sha256(transaction_id.encode('utf-8')).hexdigest()


async def send_ask(dialogue, *, task, transaction_id, sources):
    """Send one actionable ask carrying its request binding; no budget, no allowance, no model API call.

    Retry with the same durable invocation transaction: the request_ref is derived from it and Matrix (or the
    store) deduplicates the delivery. No new key on failure.
    """
    if not isinstance(task, str) or not task.strip():
        raise ValueError('an ask requires exact nonempty task text')
    bound = envelope({'request_ref': request_ref(transaction_id),
                      'task_sha256': hashlib.sha256(task.encode('utf-8')).hexdigest()}, task)
    from dialogue import DialogueDenied
    try:
        event_id = await dialogue.send(task, transaction_id=transaction_id, sources=sources, funding=bound)
    except DialogueDenied:
        raise
    except Exception as error:
        raise AskPending(f"request delivery pending: {error}") from error
    return {'room_id': dialogue.room_id, 'event_id': event_id, 'request': bound}


class AttributedModel:
    """Model facade for one work item: every call names its work_ref and, when given, the inside request that caused
    it. Callers cannot replace or omit that attribution. It authorizes nothing; the open envelope funds."""
    def __init__(self, model, work_ref, request_ref=None):
        if not isinstance(work_ref, str) or not REF.fullmatch(work_ref):
            raise ValueError('work names its stable work_ref')
        if request_ref is not None and (not isinstance(request_ref, str) or not REF.fullmatch(request_ref)):
            raise ValueError('request_ref must be a stable operation key')
        self.model, self.work_ref, self.request_ref = model, work_ref, request_ref

    def _options(self, options):
        if {'allowance', 'request_ref', 'work_ref'} & set(options):
            raise ValueError('work attribution cannot be overridden')
        options = {**options, 'work_ref': self.work_ref}
        if self.request_ref is not None:
            options['request_ref'] = self.request_ref
        return options

    def chat(self, *args, **options):
        return self.model.chat(*args, **self._options(options))

    def quote(self, *args, **options):
        return self.model.quote(*args, **self._options(options))

    def admit_tool(self, kind, longest_s, operation, **options):
        """Admit specialty work under the same attribution as inference."""
        return self.model.admit_tool(kind, longest_s, operation, **self._options(options))

    def start_tool(self, admission):
        # The signed API checks the admission's caller and the side's owner stop; admit charged the envelope.
        return self.model.start_tool(admission)

    def finish_tool(self, admission, outcome, *, usd=None):
        # Settlement uses the stored admission, even if the envelope has since closed.
        return self.model.finish_tool(admission, outcome, usd=usd)

    def tool_status(self, admission):
        return self.model.tool_status(admission)


class WorkModel(AttributedModel):
    """The outside's per-work facade: one dialogue request or world event. Dialogue work also names the inside
    request that caused it.

    `binding` is the request metadata exactly as the event carried it, and identifies saved tool executions
    (outsides/planes/tool_admission.identity). An ask sent before envelope-only funding also names its request
    allowance id; that id stays in `binding` only so executions saved under it still match on resume. It is
    never sent to the model API and limits nothing."""
    def __init__(self, model, events, work_ref):
        from client.client import AllowanceRefused
        if len(events) != 1 or events[0].get('kind') not in ('dialogue', 'world'):
            raise AllowanceRefused('Outside work requires one dialogue request or world event',
                                   {'refused': 'allowance', 'error': 'mixed or unsupported outside work'})
        event = events[0]
        self.binding = None
        if event['kind'] == 'dialogue':
            try:
                self.binding = arrived(event.get('funding'), event.get('body'))
            except ValueError as error:
                raise AllowanceRefused(str(error), {'refused': 'allowance', 'error': str(error)}) from error
        elif 'funding' in event:
            raise AllowanceRefused('World events cannot carry an inside request',
                                   {'refused': 'allowance', 'error': 'request binding on world event'})
        super().__init__(model, work_ref, self.binding['request_ref'] if self.binding is not None else None)
