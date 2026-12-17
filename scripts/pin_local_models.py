"""Print or check model file pins. Run from the repo root with `python -m scripts.pin_local_models`.

This fetches small files from the pinned Hugging Face revisions and uses LFS metadata
for LFS objects. It reads the official Qwen3 pins from modelscope.ai.
"""

import argparse
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote
from urllib.request import urlopen

from tacheles.local import (
    CONVERTED_FILES,
    MODELS,
    MODELSCOPE_QWEN3,
    QWEN3_QUANTIZATION,
    SOURCE_HOSTS,
)

HUGGINGFACE = f"https://{SOURCE_HOSTS['huggingface']}"
MODELSCOPE = f"https://{SOURCE_HOSTS['modelscope']}"
NON_RUNTIME_FILES = {".gitattributes", "README.md"}


def fetch_json(url):
    with urlopen(url, timeout=30) as response:
        return json.load(response)


def derive_huggingface_pins(model):
    repo = quote(model.repo)
    tree = fetch_json(f"{HUGGINGFACE}/api/models/{repo}/tree/{model.revision}?recursive=true")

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
        return path, (size, digest)

    files = [
        entry
        for entry in tree
        if entry["type"] == "file" and entry["path"] not in NON_RUNTIME_FILES
    ]
    with ThreadPoolExecutor(max_workers=4) as executor:
        return dict(sorted(executor.map(derive, files)))


def derive_modelscope_pins(snapshot):
    tree = fetch_json(
        f"{MODELSCOPE}/api/v1/models/{quote(snapshot.repo)}/repo/files"
        f"?Revision={snapshot.revision}&Recursive=true"
    )
    return {
        entry["Path"]: (entry["Size"], entry["Sha256"])
        for entry in tree["Data"]["Files"]
        if entry["Type"] == "blob"
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="compare against the installer pins")
    args = parser.parse_args()
    snapshots = {
        f"{name} (Hugging Face)": (model, derive_huggingface_pins(model))
        for name, model in MODELS.items()
    }
    official = derive_modelscope_pins(MODELSCOPE_QWEN3)
    snapshots["qwen3 (ModelScope)"] = MODELSCOPE_QWEN3, official

    qwen3, mlx = snapshots["qwen3 (Hugging Face)"]
    for path in mlx.keys() - set(CONVERTED_FILES):
        if mlx[path] != official.get(path):
            raise SystemExit(
                f"Shared Qwen3 file differs between ModelScope and Hugging Face: {path}"
            )
    config = fetch_json(f"{HUGGINGFACE}/{qwen3.repo}/resolve/{qwen3.revision}/config.json")
    if any(config[key] != QWEN3_QUANTIZATION for key in ("quantization", "quantization_config")):
        raise SystemExit("Local conversion settings differ from the pinned Qwen3 MLX config")

    for name, (model, pins) in snapshots.items():
        if args.check:
            if pins != {path: (pin.size, pin.sha256) for path, pin in model.files.items()}:
                raise SystemExit(f"Installer pins do not match {model.repo}@{model.revision}")
            print(f"{name}: verified {len(pins)} pins against {model.repo}@{model.revision}.")
        else:
            print(f"# {name}")
            print("{")
            for path, (size, digest) in sorted(pins.items()):
                print(f'    "{path}": ModelFile({size:_}, "{digest}"),')
            print("}")
    if args.check:
        print("Shared Qwen3 files and 8-bit affine quantization settings match.")


if __name__ == "__main__":
    main()
