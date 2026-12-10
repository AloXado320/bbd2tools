from __future__ import annotations

import os
import zipfile


SIGNATURE_EXTENSIONS = (".sf", ".rsa", ".dsa")


class JarSession:
    """In-memory session for reading and repacking a J2ME .jar file."""

    def __init__(self, jar_path: str) -> None:
        if not os.path.isfile(jar_path):
            raise FileNotFoundError(f"JAR file not found: '{jar_path}'")
        self.jar_path = jar_path
        self._entries: dict[str, bytes] = {}
        self._order: list[str] = []
        self._load()

    def _load(self) -> None:
        self._entries.clear()
        self._order.clear()
        with zipfile.ZipFile(self.jar_path, "r") as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                self._order.append(info.filename)
                self._entries[info.filename] = zf.read(info.filename)

    def list_files(self) -> list[str]:
        return list(self._order)

    def resolve_name(self, logical_name: str) -> str | None:
        """Find a file inside the JAR ignoring leading slashes (e.g. '/l' or 'l')."""
        target = logical_name.lstrip("/")
        if target in self._entries:
            return target
        for name in self._order:
            if name.lstrip("/") == target:
                return name
        return None

    def read_file(self, logical_name: str) -> bytes:
        actual = self.resolve_name(logical_name)
        if actual is None:
            raise KeyError(f"Entry '{logical_name}' not found inside '{self.jar_path}'.")
        return self._entries[actual]

    def write_file(self, logical_name: str, data: bytes) -> None:
        actual = self.resolve_name(logical_name)
        if actual is None:
            actual = logical_name.lstrip("/")
            self._order.append(actual)
        self._entries[actual] = data

    def save_jar(self, output_jar_path: str, strip_signatures: bool = True) -> list[str]:
        """Write a new .jar file with all modified entries, stripping stale J2ME signatures."""
        parent = os.path.dirname(os.path.abspath(output_jar_path))
        if parent:
            os.makedirs(parent, exist_ok=True)

        stripped: list[str] = []
        with zipfile.ZipFile(output_jar_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for name in self._order:
                lower = name.lower()
                if strip_signatures and lower.startswith("meta-inf/") and lower.endswith(SIGNATURE_EXTENSIONS):
                    stripped.append(name)
                    continue
                zf.writestr(name, self._entries[name])

        return stripped
