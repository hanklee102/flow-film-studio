import urllib.request
import json

req = urllib.request.Request("http://127.0.0.1:8877/api/flow/inspect", data=b"{}", headers={"Content-Type": "application/json"})
with urllib.request.urlopen(req) as resp:
    data = json.loads(resp.read().decode())
    print("Flow Inspect:")
    print(json.dumps(data, indent=2))
