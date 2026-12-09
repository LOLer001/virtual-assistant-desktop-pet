"""Create the npm-format archive installed by DeepSeek Harness."""

import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tarfile
from tempfile import NamedTemporaryFile


def pack(destination: Path) -> Path:
    project = Path(__file__).resolve().parent
    manifest = json.loads((project / "package.json").read_text(encoding="utf-8"))
    blob = io.BytesIO()
    with gzip.GzipFile(filename="", fileobj=blob, mode="wb", mtime=0) as compressed:
        with tarfile.open(fileobj=compressed, mode="w") as tar:
            for name in ("package.json", "index.js", "cordis.patch.yml"):
                data = (project / name).read_bytes()
                entry = tarfile.TarInfo(f"package/{name}")
                entry.size = len(data)
                entry.mode = 0o644
                tar.addfile(entry, io.BytesIO(data))
    data = blob.getvalue()
    fingerprint = hashlib.sha256(data).hexdigest()[:12]
    destination.mkdir(parents=True, exist_ok=True)
    path = destination / f"dsh-virtual-assistant-desktop-pet-{manifest['version']}-{fingerprint}.tgz"
    if path.is_file() and path.read_bytes() == data:
        return path
    with NamedTemporaryFile(dir=destination, delete=False) as temp:
        staged = Path(temp.name)
        temp.write(data)
    try:
        os.replace(staged, path)
    finally:
        staged.unlink(missing_ok=True)
    return path


if __name__ == "__main__":
    print(pack(Path(sys.argv[1])).resolve())
