"""Update the Traefik allowlist guarding dev.ccat2026.com.

The dev database can hold real people's data, so the dev domain stays
behind an IP allowlist (docs/environments-plan.md §3, phase 3).  This
script rewrites the middleware file wholesale — ``redirect-to-https``
must always be re-included because every prod router references it.

    just dev-allow 203.0.113.7   # allow one more source IP
    just dev-allow               # reset to the tailnet range only

The API key comes from the environment (``DOKPLOY_CCAT_API_KEY``, fed by
direnv).  The list is idempotent: it is always exactly the tailnet range
plus the single IP passed as the argument.
"""

import json
import os
import sys
import urllib.request

BASE = "http://100.100.126.35:3000/api"


def main() -> None:
    """Rewrite the dev-allowlist middleware file."""
    ip = sys.argv[1] if len(sys.argv) > 1 else ""
    key = os.environ.get("DOKPLOY_CCAT_API_KEY")
    if not key:
        print("DOKPLOY_CCAT_API_KEY not set (direnv)", file=sys.stderr)
        raise SystemExit(1)
    ranges = ["100.64.0.0/10"]
    if ip:
        ranges.append(f"{ip}/32")
    config = (
        "http:\n"
        "  middlewares:\n"
        "    redirect-to-https:\n"
        "      redirectScheme:\n"
        "        scheme: https\n"
        "        permanent: true\n"
        "    dev-allowlist:\n"
        "      ipAllowList:\n"
        "        sourceRange:\n" + "".join(f"          - {r}\n" for r in ranges)
    )
    req = urllib.request.Request(
        f"{BASE}/settings.updateMiddlewareTraefikConfig",
        data=json.dumps({"traefikConfig": config}).encode(),
        method="POST",
        headers={"x-api-key": key, "content-type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as response:
        print("middlewares updated:", json.loads(response.read()))
    print("allowed:", ", ".join(ranges))


if __name__ == "__main__":
    main()
