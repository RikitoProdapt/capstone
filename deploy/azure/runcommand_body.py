"""run.sh の下請け。標準入力のスクリプトを、VM の上でファイルに置いてから流す Managed Run Command の本文(JSON)にする。"""
import base64
import json
import os
import sys

script = base64.b64encode(sys.stdin.buffer.read()).decode()
user = os.environ.get("AS_USER", "")
run = f'sudo -u {user} -H bash "$F" < /dev/null' if user else 'bash "$F" < /dev/null'
wrapper = "\n".join([
    'cd /tmp',  # 元の作業場所は root のもので、ほかの利用者では読めない(docker compose が止まる)
    'F=$(mktemp /tmp/run-XXXXXX.sh)',
    f'echo {script} | base64 -d > "$F"',
    'chmod 755 "$F"',
    f'{run}; rc=$?',
    'rm -f "$F"',
    'exit $rc',
])
print(json.dumps({
    "location": os.environ["RUN_LOCATION"],
    "properties": {
        "source": {"script": wrapper},
        "asyncExecution": True,
        "timeoutInSeconds": int(os.environ.get("RUN_TIMEOUT", "5400")),
        "treatFailureAsDeploymentFailure": False,
    },
}))
