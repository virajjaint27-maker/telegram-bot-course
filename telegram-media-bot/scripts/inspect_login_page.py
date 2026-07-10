#!/usr/bin/env python3
"""Fetch a login page and print forms / field names for site_config.json."""

from __future__ import annotations

import sys

import httpx
from bs4 import BeautifulSoup


def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: python scripts/inspect_login_page.py <login_url>")
        sys.exit(1)
    url = sys.argv[1]
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
        )
    }
    with httpx.Client(follow_redirects=True, headers=headers, timeout=30) as client:
        r = client.get(url)
        print(f"Final URL: {r.url}")
        print(f"Status: {r.status_code}")
        soup = BeautifulSoup(r.text, "lxml")
        forms = soup.find_all("form")
        print(f"Forms found: {len(forms)}\n")
        for i, form in enumerate(forms, 1):
            print(f"=== Form {i} ===")
            print(f"  method: {form.get('method')}")
            print(f"  action: {form.get('action')}")
            for inp in form.find_all(["input", "button", "select", "textarea"]):
                print(
                    f"  <{inp.name}> name={inp.get('name')!r} "
                    f"type={inp.get('type')!r} value={inp.get('value')!r}"
                )
            print()


if __name__ == "__main__":
    main()
