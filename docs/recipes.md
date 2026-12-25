# Recipes

A recipe is a ready-made chain that doesn't care which tool does each step. You say which of your
saved apps does what, S2G finds the right input and output field, and you get a normal chain.
Nothing runs when you add a recipe.

## In the window
Click **📖 Recipes** in the sidebar, pick a recipe, check the app picked for each step (S2G
guesses from names like `nmap` or `dnsrecon`), and press **＋ Add to my chains**. If S2G can't
tell which field takes the input, it says so and you choose. It never guesses silently.

## On the command line
```
s2g recipe list
s2g recipe show recon-chain
s2g recipe add recon-chain                           # guesses your apps
s2g recipe add recon-chain --app subdomains=dnsrecon --app portscan=nmap --field portscan.in=hosts_file
```

## Built in
| id | what it does |
| --- | --- |
| `recon-chain` | subdomains, then hostnames, then port scan |
| `port-scan-one` | scan one host |
| `web-links-check` | crawl a site, check every URL it finds |
| `emails-from-page` | collect data, pull out emails, look each up |

## Write your own
Put a `.json` file in S2G's data folder under `recipes/` (`~/.local/share/s2g/recipes/` on Linux).
Same shape as `s2gui/assets/recipes.json`: each tool step has a `role`, a `label`, `keywords` used to
guess your app, and an `in` block (`aliases` are field names to look for, `value` is what to put
there). Steps with `"convert": "hosts"` (or urls, emails, ips, ports...) turn one tool's output into
the next one's input. A recipe with the same `id` as a built-in one replaces it. Broken entries are
skipped.

To share a finished chain instead, use `s2g chain export NAME` and `s2g chain import FILE.json`.
