"""Verify frozen signed-package inputs and build the exact image used by tests/scans."""

import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
from urllib.request import urlopen


def main():
    root = Path(__file__).resolve().parents[1]
    receipt = json.loads((root/"docs/verification/p2-image-patch-receipt.json").read_text())
    folder = root/".p2-image-inputs"
    folder.mkdir()
    for package in receipt["packages"]:
        filename = package["filename"]
        if (not re.fullmatch(r"[a-z0-9][a-z0-9._+-]+\.apk", filename)
                or package["url"] != "https://dl-cdn.alpinelinux.org/alpine/v3.24/main/x86_64/"+filename):
            raise ValueError("Unapproved image input origin")
        with urlopen(package["url"], timeout=20) as response:
            body = response.read(16*1024*1024+1)
        if len(body) > 16*1024*1024 or hashlib.sha256(body).hexdigest() != package["sha256"]:
            raise ValueError("Image input integrity rejected")
        (folder/filename).write_bytes(body)
    for notice in (root/"ci/notices").glob("*.LICENSE"):
        shutil.copyfile(notice, folder/notice.name)
    for notice in (root/"ci/notices").glob("*.NOTICE"):
        shutil.copyfile(notice, folder/notice.name)
    subprocess.run(["docker", "build", "--network=none", "--iidfile", str(root/".p2-image.id"),
                    "--file", str(root/"ci/postgres-test.Dockerfile"), str(folder)], check=True, timeout=180)
    image = (root/".p2-image.id").read_text().strip()
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", image):
        raise ValueError("Invalid built image identity")
    details = json.loads(subprocess.check_output(["docker", "image", "inspect", image], text=True))
    subprocess.run(["docker", "run", "--rm", "--network=none", "--entrypoint", "/bin/sh", image,
                    "-c", "test -L /usr/local/bin/gosu && test \"$(readlink -f /usr/local/bin/gosu)\" = /sbin/su-exec && sha256sum /sbin/su-exec && apk info -v libxml2 su-exec libcrypto3 libssl3"], check=True, timeout=20)
    print("QASCP_P2_TEST_IMAGE="+json.dumps({"image_id": image, "inputs": receipt, "inspect": details}, sort_keys=True))


if __name__ == "__main__":
    main()
