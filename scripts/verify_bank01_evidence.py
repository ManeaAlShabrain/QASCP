"""Bind completed BANK-01 assertions to the actual CI source and unchanged wheel."""
import hashlib
import json
import os
from pathlib import Path
import re

BASELINE_WHEEL_SHA256='8db7ac4568edf10ebb8041fb92a5a16b8695f4687e18006981c8405ec998b29b'
CASE_IDS={'BK%02d'%n for n in range(1,7)}


def main():
    root=Path(__file__).resolve().parents[1]
    path=root/'.p2-bank01-evidence.json'
    if not path.is_file() or path.is_symlink() or path.stat().st_size>2097152:
        raise SystemExit('Missing or invalid BANK01 evidence file')
    raw=path.read_bytes();report=json.loads(raw)
    revision=os.environ.get('GITHUB_SHA','')
    execution=report.get('execution',{})
    if (report.get('schema_version')!='0.1' or report.get('fixture_version')!='BANK01-P2-CORE.1'
            or report.get('scope')!='internal-synthetic-bank01-core' or not re.fullmatch('[a-f0-9]{40}',revision)
            or execution.get('source_revision')!=revision or execution.get('platform')!='linux' or execution.get('machine')!='x86_64'
            or not execution.get('python','').startswith('3.14.') or execution.get('installed_version')!='0.9.0'
            or report.get('uncompleted_cases')!=[] or not report.get('limits')):
        raise SystemExit('Unbound or incomplete BANK01 evidence profile')
    checks=report.get('checks',[])
    if (type(checks) is not list or len(checks)!=len(CASE_IDS) or {c.get('id') for c in checks}!=CASE_IDS
            or any(c.get('status')!='assertions_passed' or not c.get('evidence') for c in checks)):
        raise SystemExit('BANK01 assertion groups are missing, duplicated or incomplete')
    wheels=list((root/'.p2-dist').glob('*.whl'))
    if len(wheels)!=1:
        raise SystemExit('Expected exactly one tested wheel')
    wheel_sha256=hashlib.sha256(wheels[0].read_bytes()).hexdigest()
    if wheel_sha256!=BASELINE_WHEEL_SHA256 or execution.get('wheel_sha256')!=wheel_sha256:
        raise SystemExit('Validation-only candidate changed or mismatched the prior tested runtime artifact')
    print('QASCP_BANK01_EVIDENCE='+json.dumps({'file':path.name,'sha256':hashlib.sha256(raw).hexdigest(),
          'fixture_version':report['fixture_version'],'source_revision':revision,'wheel_sha256':wheel_sha256,
          'completed_cases':sorted(CASE_IDS),'uncompleted_cases':report['uncompleted_cases'],
          'limits':'Synthetic core assertions only; required unittest/gate and separate review/phase decisions remain distinct.'},sort_keys=True))


if __name__=='__main__':
    main()
