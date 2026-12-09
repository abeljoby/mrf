"""Build the static Pages artifact, including a checksum-pinned Pyodide runtime."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from shutil import copy2
from urllib.request import urlopen

PAGES = Path(__file__).resolve().parent
DEMO = PAGES.parent
BASE_URL = "https://cdn.jsdelivr.net/pyodide/v0.27.7/full/"
RUNTIME = {
    "pyodide.mjs": "04c052c815abb0bf2981fa38c2dfa58e3120ee5288c956df2b2a15e301782c5f",
    "pyodide.asm.js": "6b4c90de5b7172873f04f21884d0e9d2274e305fe32116558fe3e4fbe3618d51",
    "pyodide.asm.wasm": "a50dd1843f805a0b7c45b61037ee0d7b26dfe85efe0e18ef95a34ad24e401f5f",
    "python_stdlib.zip": "16611534726e5d8ac2bd8f926410b2dcb8d6f49aa24913463533b457a2115c16",
    "pyodide-lock.json": "9c45b916001a750f4102fc287494f3eab215909c7535c626a20db80fd6333e2c",
    "sqlite3-1.0.0-cp312-cp312-pyodide_2024_0_wasm32.whl":
        "43061928762b03482676a1e11dcef99a003148e59fe914b6a3e41180c382cfc3",
}


def build(output):
    runtime = output / "runtime"
    runtime.mkdir(parents=True, exist_ok=True)

    def download(name):
        dest = runtime / name
        if dest.exists() and sha256(dest.read_bytes()).hexdigest() == RUNTIME[name]:
            return
        with urlopen(BASE_URL + name, timeout=120) as response:
            data = response.read()
        if sha256(data).hexdigest() != RUNTIME[name]:
            raise ValueError(f"Checksum mismatch for {name}")
        dest.write_bytes(data)

    with ThreadPoolExecutor() as pool:
        list(pool.map(download, RUNTIME))
    for source in (DEMO / "data" / "walkthrough-copy.md", PAGES / "index.html", PAGES / "browser.js", PAGES / "bridge.py",
                   PAGES / "pyodide-license.txt", DEMO / "app.py",
                   *(DEMO / "static").iterdir()):
        if source.is_file():
            copy2(source, output)
    print(f"Pages artifact ready at {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEMO / "dist")
    build(parser.parse_args().output)
