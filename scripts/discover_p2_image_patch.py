"""Download signed-package candidates without installing them; freeze before build."""

import hashlib
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import tarfile
from urllib.request import urlopen


def fetch(url, limit):
    with urlopen(url, timeout=20) as response:
        body = response.read(limit+1)
    if len(body) > limit:
        raise ValueError("Oversize Alpine input")
    return body


def main():
    origin = "https://dl-cdn.alpinelinux.org/alpine/v3.24/main/x86_64/"
    index = fetch(origin+"APKINDEX.tar.gz", 8*1024*1024)
    with tarfile.open(fileobj=io.BytesIO(index), mode="r:gz") as archive:
        item = archive.getmember("APKINDEX")
        if item.size > 16*1024*1024:
            raise ValueError("Oversize package index")
        member = archive.extractfile(item).read()
        records = member.decode().split("\n\n")
    entries = []
    for name in ("libxml2", "su-exec", "libcrypto3", "libssl3", "busybox", "busybox-binsh", "ssl_client"):
        matches = []
        for record in records:
            fields = dict(line.split(":", 1) for line in record.splitlines() if ":" in line)
            if fields.get("P") == name:
                matches.append(fields)
        if len(matches) != 1:
            raise ValueError("Ambiguous Alpine package")
        fields = matches[0]
        filename = name+"-"+fields["V"]+".apk"
        raw = fetch(origin+filename, 16*1024*1024)
        entries.append({"name": name, "version": fields["V"], "filename": filename,
                        "url": origin+filename, "sha256": hashlib.sha256(raw).hexdigest(),
                        "declared_license": fields.get("L"), "upstream": fields.get("U"),
                        "dependencies": fields.get("D"), "origin": fields.get("o")})
    print("QASCP_P2_IMAGE_PATCH_INPUTS="+json.dumps({"index_sha256": hashlib.sha256(index).hexdigest(),
          "index_member_sha256": hashlib.sha256(member).hexdigest(),
          "discovery_completed_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
          "repository": origin, "packages": entries, "limits": "Downloaded only; apk must verify repository signatures before installation; not a vulnerability or legal clearance"}, sort_keys=True))


if __name__ == "__main__":
    main()
