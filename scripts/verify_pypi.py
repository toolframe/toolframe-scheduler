"""Compare both public Scheduler downloads with the same run's validated files."""

import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote, urlsplit

NAME = "toolframe-scheduler"


def expected_files(version, checksums):
    stem = f"toolframe_scheduler-{version}"
    expected = {}
    for line in checksums.splitlines():
        digest, filename = line.split("  ", 1)
        if filename in expected or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("Invalid validation checksums")
        expected[filename] = digest
    if set(expected) != {f"{stem}-py3-none-any.whl", f"{stem}.tar.gz"}:
        raise ValueError("Expected the validated wheel and source archive")
    return expected


def release_urls(version, expected):
    endpoint = f"https://pypi.org/pypi/{NAME}/{quote(version, safe='')}/json"
    for attempt in range(10):
        if attempt:
            time.sleep(5)
        try:
            with urllib.request.urlopen(endpoint, timeout=15) as response:
                release = json.load(response)
        except urllib.error.HTTPError as exc:
            if exc.code not in {404, 429, 500, 502, 503, 504}:
                raise
            continue
        if release["info"]["name"] != NAME or release["info"]["version"] != version:
            raise ValueError("Wrong PyPI release")
        urls = {}
        for record in release["urls"]:
            name = record["filename"]
            url = urlsplit(record["url"])
            if (
                name not in expected
                or name in urls
                or record["yanked"]
                or record["digests"]["sha256"] != expected[name]
                or url.scheme != "https"
                or url.netloc != "files.pythonhosted.org"
                or not url.path.endswith("/" + name)
            ):
                raise ValueError(f"Unexpected PyPI file or SHA-256 mismatch: {name}")
            urls[name] = record["url"]
        if urls.keys() == expected.keys():
            return urls
    raise ValueError("Both validated files did not appear on PyPI in time")


def verify(version, checksums, output):
    expected = expected_files(version, checksums)
    urls = release_urls(version, expected)
    output.mkdir()
    for name, url in urls.items():
        with urllib.request.urlopen(url, timeout=30) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != expected[name]:
            raise ValueError(f"Download SHA-256 mismatch: {name}")
        (output / name).write_bytes(data)
        print(f"Verified {name} SHA-256 {expected[name]}")


if __name__ == "__main__":
    verify(sys.argv[1], os.environ["EXPECTED_SHA256"], Path(sys.argv[2]))
