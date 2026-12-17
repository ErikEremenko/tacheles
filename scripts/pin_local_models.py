"""Print or check model file pins. Run from the repo root with `python -m scripts.pin_local_models`.

This fetches small files from the pinned Hugging Face revisions and uses LFS metadata
for LFS objects. It also checks the hashes and sizes published by modelscope.cn.
"""

import argparse
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote
from urllib.request import urlopen

from tacheles.local import MODELS

HUGGINGFACE = "https://huggingface.co"
MODELSCOPE = "https://modelscope.cn"
NON_RUNTIME_FILES = {".gitattributes", "README.md"}


def fetch_json(url):
    with urlopen(url, timeout=30) as response:
        return json.load(response)


def derive_pins(model):
    repo = quote(model.repo)
    tree = fetch_json(f"{HUGGINGFACE}/api/models/{repo}/tree/{model.revision}?recursive=true")
    mirror = fetch_json(
        f"{MODELSCOPE}/api/v1/models/{repo}/repo/files"
        f"?Revision={model.modelscope_revision}&Recursive=true"
    )
    mirrored = {
        entry["Path"]: (entry["Size"], entry["Sha256"]) for entry in mirror["Data"]["Files"]
    }

    def derive(entry):
        path, size = entry["path"], entry["size"]
        if lfs := entry.get("lfs"):
            digest = lfs["oid"]
        else:
            url = f"{HUGGINGFACE}/{repo}/resolve/{model.revision}/{quote(path)}"
            with urlopen(url, timeout=30) as response:
                data = response.read(size + 1)
            if len(data) != size:
                raise SystemExit(
                    f"Hugging Face file size differs from its tree for {model.repo}/{path}"
                )
            digest = hashlib.sha256(data).hexdigest()
        if mirrored.get(path) != (size, digest):
            raise SystemExit(
                f"ModelScope file at {model.modelscope_revision} differs from the "
                f"Hugging Face pin for {model.repo}/{path}"
            )
        return path, (size, digest)

    files = [
        entry
        for entry in tree
        if entry["type"] == "file" and entry["path"] not in NON_RUNTIME_FILES
    ]
    with ThreadPoolExecutor(max_workers=4) as executor:
        return dict(sorted(executor.map(derive, files)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="compare against MODELS")
    args = parser.parse_args()
    for name, model in MODELS.items():
        pins = derive_pins(model)
        if args.check:
            if pins != {path: (pin.size, pin.sha256) for path, pin in model.files.items()}:
                raise SystemExit(f"Pins in MODELS do not match {model.repo}@{model.revision}")
            print(
                f"{name}: verified {len(pins)} pins against Hugging Face {model.revision} "
                f"and ModelScope {model.modelscope_revision}."
            )
        else:
            print(f"# {name}")
            print("{")
            for path, (size, digest) in pins.items():
                print(f'    "{path}": ModelFile({size:_}, "{digest}"),')
            print("}")


if __name__ == "__main__":
    main()
