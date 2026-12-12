"""The identity-bound birth grant; registering the definition grants no authority."""
DEFINITION = {'type': 'function', 'function': {
    'name': 'birth_being',
    'description': 'Register and start a child from an identified message in your pair conversation.',
    'parameters': {'type': 'object', 'properties': {
        'operation': {'type': 'string', 'pattern': '^[A-Za-z0-9._:-]{1,200}$'},
        'being': {'type': 'string', 'pattern': '^[a-z][a-z0-9_]{0,62}$'},
        'parent': {'type': 'string', 'pattern': '^[a-z][a-z0-9_]{0,62}$'},
        'run_mode': {'type': 'string', 'enum': ['always'], 'default': 'always'},
        'conversation': {'type': 'object', 'properties': {'room_id': {'type': 'string'}, 'event_id': {'type': 'string'}},
                         'required': ['room_id', 'event_id'], 'additionalProperties': False},
        },
        'required': ['operation', 'being', 'parent', 'conversation'], 'additionalProperties': False}}}
