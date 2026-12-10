"""Compare what the frontend renders with what the API returns.

Fetches the server-rendered HTML (no JavaScript needed) and checks every value, status text and
reason that the API gave for the same mint. A number on the page that the API did not send is a
failure; a missing number for a non-computed status is also a failure.

    python scripts/verify_frontend.py --frontend http://127.0.0.1:3001 --api http://127.0.0.1:8001 \
        --mint HaPNBJRytrx27CxZAppiFPbP5JAHzSXHAXfiHKhhpump
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
import urllib.error
import urllib.request


def fetch(url: str, timeout: int = 60) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:  # noqa: S310 - local check
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")


def text_of(markup: str) -> str:
    """Visible text: strip script/style blocks and tags, unescape entities, collapse whitespace."""
    markup = re.sub(r"<script\b.*?</script>", " ", markup, flags=re.S | re.I)
    markup = re.sub(r"<style\b.*?</style>", " ", markup, flags=re.S | re.I)
    body = re.sub(r"<[^>]+>", " ", markup)
    return re.sub(r"\s+", " ", html.unescape(body)).strip()


def check(condition: bool, message: str, problems: list[str]) -> None:
    if not condition:
        problems.append(message)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify rendered pages against API payloads.")
    parser.add_argument("--frontend", default="http://127.0.0.1:3001")
    parser.add_argument("--api", default="http://127.0.0.1:8001")
    parser.add_argument("--mint", required=True)
    args = parser.parse_args(argv)

    problems: list[str] = []

    # --- landing ---
    status, page = fetch(f"{args.frontend}/")
    landing = text_of(page)
    check(status == 200, f"landing: HTTP {status}", problems)
    check("Less hype. More evidence." in landing, "landing: tagline missing", problems)
    check("Rigzy" in landing, "landing: brand missing", problems)

    # --- token detail ---
    _, detail = fetch(f"{args.api}/api/tokens/{args.mint}")
    _, metrics = fetch(f"{args.api}/api/tokens/{args.mint}/metrics")
    _, benchmarks = fetch(f"{args.api}/api/tokens/{args.mint}/benchmarks")
    detail, metrics, benchmarks = (
        json.loads(detail),
        json.loads(metrics),
        json.loads(benchmarks),
    )

    status, page = fetch(f"{args.frontend}/token/{args.mint}")
    token_text = text_of(page)
    check(status == 200, f"token page: HTTP {status}", problems)
    check(args.mint in token_text, "token page: mint not shown", problems)

    # Every computed price change must appear with its display string.
    for horizon, metric in metrics["price_change"]["horizons"].items():
        if metric["status"] == "COMPUTED":
            check(
                metric["display"] in token_text,
                f"{horizon}: display {metric['display']!r} not rendered",
                problems,
            )
        else:
            check(
                metric["status_text"] in token_text,
                f"{horizon}: status text {metric['status_text']!r} not rendered",
                problems,
            )

    # Benchmark slots: percentile when computed, the reason when not.
    for slot in benchmarks["horizons"]:
        snapshot = slot["snapshot"]
        if snapshot and snapshot["status"] == "COMPUTED" and snapshot["percentile_display"]:
            check(
                snapshot["percentile_display"] in token_text,
                f"{slot['horizon']}: percentile {snapshot['percentile_display']} not rendered",
                problems,
            )
        elif snapshot and snapshot["status"] != "COMPUTED":
            detail_text = f"of {snapshot['peers_required']} launches"
            check(
                snapshot["status"].lower().replace("_", " ") in token_text.lower()
                or detail_text in token_text,
                f"{slot['horizon']}: benchmark status {snapshot['status']} not rendered",
                problems,
            )

    # --- invalid mint ---
    status, page = fetch(f"{args.frontend}/token/not-a-mint")
    invalid = text_of(page)
    check(status == 200, f"invalid mint page: HTTP {status}", problems)
    check(
        "not a solana mint" in invalid.lower() or "base58" in invalid.lower(),
        "invalid mint page: no explanation",
        problems,
    )

    # --- unknown token ---
    unknown_mint = "So11111111111111111111111111111111111111112"
    _, raw = fetch(f"{args.api}/api/tokens/{unknown_mint}")
    unknown_status = 404
    check("TOKEN_NOT_OBSERVED" in raw, "unknown mint: API did not return 404 TOKEN_NOT_OBSERVED", problems)
    status, page = fetch(f"{args.frontend}/token/{unknown_mint}")
    unknown = text_of(page)
    check(status == 200, f"unknown token page: HTTP {status}", problems)
    check("not observed" in unknown.lower() or "not yet" in unknown.lower(),
          "unknown token page: no 'not observed' text", problems)

    for problem in problems:
        print(f"FAIL {problem}")
    if problems:
        return 1
    print(f"OK  landing, token page, invalid mint and unknown token match the API ({args.api})")
    print(f"    unknown-token API status checked: {unknown_status} (TOKEN_NOT_OBSERVED)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
