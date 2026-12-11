"""Reference runtime fixture with explicit informational quote replies; no provider access."""
import copy
from tests.harness.inference import ScriptedModel

QUOTE = {'quotes': [{'route': 'scripted/fixture/model', 'estimate_usd': '0.001', 'bound_usd': '0.01',
                     'is_estimate': True, 'fit': {'route': 'scripted/fixture/model', 'input_tokens': 100,
                       'output_tokens': 256, 'window_tokens': 100000, 'fits': True, 'source': 'scripted fixture'}}],
         'allowance': {'id': 1, 'state': 'open', 'funding_limit': 'the open installation envelope only',
                       'envelope': {'id': 1, 'state': 'open', 'left_usd': '1'}, 'chain': []}}


def quote(self, messages, tools=None, **options):
    self.quote_requests.append(copy.deepcopy({'messages': messages, 'tools': tools, 'options': options}))
    return copy.deepcopy(QUOTE)


class QuotedModel(ScriptedModel):
    from tests.harness.admissions import admit_tool, start_tool, finish_tool
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.quote_requests = []

    quote = quote

