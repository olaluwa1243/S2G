# Chains

A chain runs your saved apps one after another. Each step can pass a result file to the next one.
It is the same as running them by hand, minus the copy and paste, and you can check the whole
thing with `--dry-run` before anything starts.

## Make one

First pin the tools you want to link (`s2g pin tool.py --name subs`, or **📌 Pin as app** in the window). Then:

```bash
s2g chain new recon --param target \
    --step subs domain={target} out={work}/subs.txt \
    --step ports hosts-file={prev} report={work}/ports.txt
```

- `--param target` is a value you give every run. Add a default with `--param depth=2`.
- `--step APP field=value ...` adds a step: the saved app's name, then the form fields to fill in.
  Anything you left out falls back to what that app was pinned with.

## Placeholders

| Write | It becomes |
|---|---|
| `{target}` | the chain parameter of that name |
| `{work}` | this run's work folder (every step may read and write there) |
| `{prev}` | the newest result file the step before it left in `{work}` |
| `{step2}` | the same, for step 2 (any earlier step) |
| `{{` and `}}` | a literal `{` and `}` |

Files are how steps talk. To pass something along, have the step save it under `{work}`. If a step
leaves nothing there and a later step asks for it, the chain stops and says so.

## Run it

```bash
s2g run-chain recon --set target=example.com --dry-run   # checks everything, shows each command
s2g run-chain recon --set target=example.com             # the real thing
s2g run-chain recon --set target=example.com --out ./results
```

A failed step stops the chain and the rest are skipped. To carry on past one, add `"keep_going": true`
to that step in the JSON. Steps run with their app's sandbox settings. Tools S2G flags as risky need
you to have trusted the app once, or `--i-trust-this` on the run. A chain never asks questions
mid-way, so every required field has to be filled in beforehand (the dry run tells you if one isn't).

## Share one

```bash
s2g chain export recon --file recon.json
s2g chain import recon.json
s2g chain list    s2g chain show recon    s2g chain rm recon
```

```json
{
  "name": "recon",
  "params": {"target": ""},
  "steps": [
    {"app": "subs",  "set": {"domain": "{target}", "out": "{work}/subs.txt"}},
    {"app": "ports", "set": {"hosts-file": "{prev}", "report": "{work}/ports.txt"}, "keep_going": false}
  ]
}
```

Chains point at apps by name, so whoever imports one needs apps with the same names pinned.

## Converters: the glue between tools

Tools don't all speak the same format. A converter step reads one file, pulls out one kind of thing, and
writes one value per line, ready to be the next tool's input. No code is run.

```
s2g chain new recon --param domain \
  --step dnsrecon domain={domain} json={work}/dns.json \
  --step convert:hosts from={prev} to={work}/hosts.txt arg={domain} \
  --step nmap target_file={prev} output_file={work}/nmap.txt
```

| Converter | Pulls out | `arg` |
|---|---|---|
| `convert:hosts` | hostnames | keep only this domain (and subdomains) |
| `convert:ips` | IPv4 addresses | |
| `convert:urls` | http/https links | |
| `convert:emails` | email addresses | |
| `convert:ports` | open ports from nmap XML or text | |
| `convert:lines` | every unique line | |
| `convert:json` | values at a path | path like `records.*.name` |
| `convert:csv` | one column | column name or number |
| `convert:regex` | pattern matches | the pattern (group 1 is kept if there is one) |

`from` is the file to read (usually `{prev}`). `to` is optional and must be inside the run folder. If a converter
finds nothing, the chain stops there instead of scanning an empty list.

## Reports

Every run leaves `report.html` and `report.md` in its folder: result, timings, parameters, and a preview of each
file a step produced. Open it from the run window with **📄 Report**.
