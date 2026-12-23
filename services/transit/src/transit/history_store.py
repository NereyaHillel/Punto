"""Where the ride history's files are kept: S3, or a folder (tests, a laptop)."""

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Protocol

from botocore.exceptions import ClientError

DAYS = "days/v1/"
PARTS = "parts/v1/"


class Store(Protocol):
    def get(self, key: str) -> bytes | None: ...
    def put(self, key: str, data: bytes) -> None: ...
    def delete(self, key: str) -> None: ...
    def keys(self, prefix: str) -> list[str]: ...


class DirStore:
    def __init__(self, root: Path) -> None:
        self._root = root

    def get(self, key: str) -> bytes | None:
        path = self._root / key
        return path.read_bytes() if path.is_file() else None

    def put(self, key: str, data: bytes) -> None:
        path = self._root / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def delete(self, key: str) -> None:
        (self._root / key).unlink(missing_ok=True)

    def keys(self, prefix: str) -> list[str]:
        files = (p.relative_to(self._root).as_posix() for p in self._root.rglob("*") if p.is_file())
        return sorted(k for k in files if k.startswith(prefix))


class S3Store:
    def __init__(self, bucket: str, client) -> None:
        self._bucket = bucket
        self._s3 = client

    def get(self, key: str) -> bytes | None:
        try:
            return self._s3.get_object(Bucket=self._bucket, Key=key)["Body"].read()
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "NoSuchKey":
                return None
            raise

    def put(self, key: str, data: bytes) -> None:
        self._s3.put_object(Bucket=self._bucket, Key=key, Body=data)

    def delete(self, key: str) -> None:
        self._s3.delete_object(Bucket=self._bucket, Key=key)

    def keys(self, prefix: str) -> list[str]:
        pages = self._s3.get_paginator("list_objects_v2").paginate(
            Bucket=self._bucket, Prefix=prefix
        )
        return [item["Key"] for page in pages for item in page.get("Contents", [])]


@dataclass(frozen=True)
class Manifest:
    """Written after a day's file: a day without one doesn't exist for the server."""

    day: str
    revision: int
    n_rows: int
    trips: int  # in the timetable that day
    seen: int  # trips with a bus seen at one stop or more
    sha256: str
    downloaded_at: str

    @property
    def key(self) -> str:
        """The day's file. Each revision has its own: a run cut off half-way leaves the old
        file and its manifest together."""
        return f"{DAYS}{self.day}.r{self.revision}.csv.gz"

    @property
    def seen_share(self) -> float:
        return self.seen / self.trips if self.trips else 0

    def write(self) -> bytes:
        return json.dumps(asdict(self)).encode()

    @classmethod
    def read(cls, data: bytes) -> Manifest:
        return cls(**json.loads(data))
