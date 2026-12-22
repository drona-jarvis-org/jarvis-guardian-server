# Vendored front-end libraries

These three files are committed rather than fetched from a CDN at page load.

A data-protection console is the wrong page to be loading third-party
JavaScript into at runtime. Pulling Tailwind, Alpine and Chart.js from
`cdn.tailwindcss.com` and `cdn.jsdelivr.net` meant the dashboard — which
renders an organisation's incident history — executed whatever those hosts
returned that day, told them the IP of every operator who opened it, and
stopped rendering entirely on an air-gapped or egress-filtered network, which
is exactly where this product tends to be deployed.

Committing them makes the image self-contained and the page reproducible, and
removes every third-party origin from the Content-Security-Policy.

| File | Version | Source | SHA-256 |
|---|---|---|---|
| `tailwind-3.4.17.min.js` | 3.4.17 | `https://cdn.tailwindcss.com/3.4.17` | `176e894661aa9cdc9a5cba6c720044cbbf7b8bd80d1c9a142a7c24b1b6c50d15` |
| `alpine-3.14.9.min.js` | 3.14.9 | `https://cdn.jsdelivr.net/npm/alpinejs@3.14.9/dist/cdn.min.js` | `3ed1eed252488921df65e363d6715deb04d7f92aaedb9e52199fdf73cb1e0ad3` |
| `chart-4.4.0.umd.min.js` | 4.4.0 | `https://cdn.jsdelivr.net/npm/chart.js@4.4.0/dist/chart.umd.min.js` | `0e2326c6868072bec1592760c6729043caeea2960a2b46cee6a2192aac6abff0` |

Verify any time:

```bash
shasum -a 256 control_plane/static/vendor/*.js
```

## Upgrading

Download the new version, update the version, URL and hash in the table
above, and commit the file with them. The filename carries the version so an
upgrade is visible in the diff rather than hidden inside a minified blob.

## Why these need `unsafe-eval`

Alpine compiles `x-` expressions with `new Function`, and the Tailwind browser
build generates CSS at runtime, so the policy in `control_plane/main.py` has
to allow `'unsafe-eval'`. Removing it means a Node build step — precompiled
Tailwind CSS and Alpine's CSP build, which uses a different expression syntax
throughout the templates. The trade taken here is: no build step, no CDN, no
third-party origin, `connect-src 'self'` so an injected script has nowhere to
send anything, and `unsafe-eval` documented rather than quietly present.

Fonts are the system stack. The pages used to load Inter and JetBrains Mono
from Google Fonts, which is a third-party request from a security console on
every page view.
