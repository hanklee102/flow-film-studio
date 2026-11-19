import urllib.request
import json

req = urllib.request.Request("http://127.0.0.1:8877/api/logs?limit=10")
with urllib.request.urlopen(req) as resp:
    logs = json.loads(resp.read().decode())
    print("Latest 10 server logs:")
    for l in logs[-10:]:
        print(f"[{l.get('time')}] {l.get('level').upper()}: {l.get('message')}")
