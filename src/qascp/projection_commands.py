"""Original strict controlled-projection profile; explicit declared confidence."""
from datetime import datetime,timezone
import math
import re
from uuid import UUID


def command(value):
    if type(value) is not dict or set(value)!={'tenant_id','event_id','confidence'}:
        raise ValueError('Invalid projection command')
    for key in ('tenant_id','event_id'):
        if type(value[key]) is not str or str(UUID(value[key]))!=value[key]:
            raise ValueError('Canonical UUID required')
    confidence=value['confidence']
    if type(confidence) not in (int,float) or not math.isfinite(confidence) or not 0<=confidence<=1:
        raise ValueError('Explicit finite declared confidence required')
    return {**value,'confidence':float(confidence)}


def source_time(value):
    if type(value) is not str or re.fullmatch(r'\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:[Zz]|[+-]\d{2}:\d{2})',value) is None:
        raise ValueError('Source precision requires reconciliation')
    return datetime.fromisoformat(value.upper()).astimezone(timezone.utc)
