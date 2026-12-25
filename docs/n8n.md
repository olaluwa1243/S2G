# Automate chains with n8n

[n8n](https://n8n.io) is free, self-hosted automation (Community edition). S2G sets it up on your
computer and lets it run your chains on a schedule or when something happens.

## The easy way (in the app)

1. Home → **⚡ Automate with n8n** (or **⚡ n8n** in the footer).
2. **Set up n8n for me.** Uses Docker on Linux if you have it, otherwise Node.js. First run downloads a few hundred MB.
3. Tick **Turn on the local trigger**.
4. Pick a chain, **Copy workflow**, open n8n, click the empty canvas, press Ctrl+V.
5. Replace `YOUR_...` values in the HTTP Request node, then add a Schedule Trigger (or any trigger) in front.

## From the terminal

```
s2g n8n setup            # install and start n8n (add --mode docker|node to choose)
s2g n8n status | start | stop
s2g serve                # run the trigger in the terminal (prints the token)
s2g n8n template recon   # a workflow JSON for the chain "recon"
s2g n8n token            # the secret n8n must send
```

## How n8n talks to S2G

A small API on `http://127.0.0.1:5679` (this computer only). Every request needs
`Authorization: Bearer <token>`.

| Request | Does |
|---|---|
| `GET /chains` | lists chains and their parameters |
| `POST /chains/NAME/run` with `{"params": {"target": "example.com"}}` | starts a run, returns a job id |
| `POST /chains/NAME/run?wait=1` | same, but waits and returns the result and files |
| `GET /jobs/ID` | status, exit code, output tail, results folder |

## Safety

- Off until you turn it on; listens on 127.0.0.1 only; browsers and unknown Host names are refused.
- It can only run chains you already saved, with their declared parameters. At most 2 at a time.
- It never grants trust: a risky tool only runs if you already marked that app trusted.
- The workflow file contains your token. Don't share it. **Make a new token** in the n8n window kills old workflows.
- n8n's own "Execute Command" node is not used (n8n 2.x turns it off).
