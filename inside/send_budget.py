"""An explicit per-work send invocation budget; reservations survive uncertain sends."""

def limit(settings):
    value=settings['send_matrix_limit']
    if type(value) is not int or value < 0:
        raise ValueError('send_matrix_limit must be an explicit nonnegative integer')
    return value


def reservations(steps):
    reserved={s['send_budget']['position'] for s in steps if 'send_budget' in s}
    # Pre-upgrade invocations have no reservation. Count them conservatively.
    legacy=sum(s.get('tool',{}).get('name')=='send_matrix' and 'position' not in s['tool'] for s in steps)
    return reserved,legacy


async def reserve(side,work,record,position):
    maximum=limit(side.settings)
    reserved,legacy=reservations(work['steps']+record['steps'])
    if position in reserved:
        return  # The same pending transaction may finish without buying another slot.
    if len(reserved)+legacy >= maximum:
        raise PermissionError(f'send_matrix_limit={maximum} reached for this turn; no message sent')
    await side._save_step(work,record,[],[{'send_budget':{'position':position}}])
