"""Files under a local root folder. Keys are relative POSIX paths."""
from __future__ import annotations

import os
import shutil
from pathlib import Path, PurePosixPath


class LocalStorage:
    def __init__(self, root: str | Path):
        self.root = Path(root)

    def _path(self, key: str) -> Path:
        p = PurePosixPath(key)
        if not key or p.is_absolute() or "\\" in key or ".." in p.parts:
            raise ValueError(f"bad storage key {key!r}: must be a relative path without '..'")
        return self.root.joinpath(*p.parts)

    def put(self, key: str, local_path: Path) -> None:
        dest = self._path(key)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(local_path, dest)

    def get(self, key: str, local_path: Path) -> None:
        src = self._path(key)
        if not src.is_file():
            raise FileNotFoundError(f"no such storage key: {key}")
        Path(local_path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, local_path)

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def check(self) -> str:
        if not self.root.is_dir():
            raise RuntimeError(f"storage root {self.root} does not exist")
        if not os.access(self.root, os.W_OK):
            raise RuntimeError(f"storage root {self.root} is not writable")
        return f"local storage at {self.root}"
