"""run.sh の下請け。標準入力の台本を、VM の上でファイルに置いてから流す run-command の本文(JSON)にする。"""
import base64
import json
import os
import sys

script = base64.b64encode(sys.stdin.buffer.read()).decode()
user = os.environ.get("AS_USER", "")
run = f'sudo -u {user} -H bash "$F" < /dev/null' if user else 'bash "$F" < /dev/null'
lines = [
    'F=$(mktemp /tmp/run-XXXXXX.sh)',
    f'echo {script} | base64 -d > "$F"',
    'chmod 755 "$F"',
    f'{run}; rc=$?',
    'rm -f "$F"',
    'exit $rc',
]
print(json.dumps({"commandId": "RunShellScript", "script": lines}))
