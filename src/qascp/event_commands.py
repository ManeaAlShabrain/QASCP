"""Explicit immutable resolution selection; callers cannot author event facts."""
from uuid import UUID


def command(value):
    if type(value) is not dict or set(value)!={'schema_version','resolution_id'} or value['schema_version']!='0.1':
        raise ValueError('Invalid event command')
    resolution=value['resolution_id']
    if type(resolution) is not str or str(UUID(resolution))!=resolution:
        raise ValueError('Canonical resolution UUID required')
    return {'schema_version':'0.1','resolution_id':resolution}
