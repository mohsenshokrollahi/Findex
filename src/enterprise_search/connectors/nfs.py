"""An NFS export mounted on the server. An unmounted export is an error, never an empty source."""
import os

from enterprise_search.connectors.base import ConnectorPathError
from enterprise_search.connectors.local import LocalConnector


def _mounted(path: str) -> bool:
    p = os.path.realpath(path)
    while p != "/":
        if os.path.ismount(p):
            return True
        p = os.path.dirname(p)
    return False


class NfsConnector(LocalConnector):
    def _root(self) -> str:
        root = super()._root()
        if not _mounted(root):
            raise ConnectorPathError(f"nothing is mounted at {self.path}")
        return root

    def subscribe(self) -> None:  # type: ignore[override]  # changes made on other machines raise no events here
        return None
