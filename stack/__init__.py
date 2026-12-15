"""The local stack the koans talk to: connections, buckets and the compose profiles.

Every chapter works in its own Postgres schema and its own bucket prefix, both
named after the chapter (c05, c10 ...). They are emptied when the chapter
starts, so a chapter can be run again and again, and two chapters never see
each other's tables or files.
"""

import json
import os
import shutil
import socket
import subprocess
from dataclasses import dataclass
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent
BUCKET = "lake"
S3_KEY = "koan"
S3_SECRET = "koansecret"

CORE_DSN = os.environ.get("KOANS_PG", "postgresql://postgres:koan@127.0.0.1:55432/postgres")
LAKE_DSN = os.environ.get("KOANS_LAKE_PG", "postgresql://postgres@127.0.0.1:55433/postgres")
S3_ENDPOINT = os.environ.get("KOANS_S3", "127.0.0.1:59000")
KAFKA_BOOTSTRAP = os.environ.get("KOANS_KAFKA", "127.0.0.1:59094")
CONNECT_URL = os.environ.get("KOANS_CONNECT", "http://127.0.0.1:58083")
CATALOG_URL = os.environ.get("KOANS_CATALOG", "http://127.0.0.1:58181/catalog")
WAREHOUSE = "koans"

LAKE_IMAGES = (
    "ghcr.io/frankapiyo/pg_lake:v3.7.4-pg18",
    "ghcr.io/frankapiyo/pgduck-server:v3.7.4-pg18",
)


@dataclass(frozen=True)
class Profile:
    name: str
    port: int
    compose_profile: str | None
    services: tuple[str, ...]
    setup: str | None = None


# `up --wait` counts a one-shot container that exits as a failure, so only the
# long-running services are waited on, and a profile's setup step runs on its own.
PROFILES = {
    "core": Profile("core", 55432, None, ("pg", "s3")),
    "catalog": Profile("catalog", 58181, "catalog", ("lakekeeper",), setup="lakekeeper-init"),
    "lake": Profile("lake", 55433, "lake", ("lake-pg",)),
    "cdc": Profile("cdc", 58083, "cdc", ("connect",)),
}


class StackNotReady(RuntimeError):
    pass


def _listening(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def _docker(*args: str) -> subprocess.CompletedProcess:
    if shutil.which("docker") is None:
        raise StackNotReady("Docker is not installed or not on PATH. The koans need Docker.")
    return subprocess.run(
        ["docker", "compose", *args], cwd=ROOT, capture_output=True, text=True, check=False
    )


def lake_images_missing() -> list[str]:
    return [
        image
        for image in LAKE_IMAGES
        if subprocess.run(
            ["docker", "image", "inspect", image], capture_output=True, check=False
        ).returncode
        != 0
    ]


def ensure(profile_name: str) -> None:
    """Start the services a chapter needs, unless they already answer."""
    profile = PROFILES[profile_name]
    if _listening(profile.port) and _listening(PROFILES["core"].port):
        return
    if profile_name == "lake" and lake_images_missing():
        raise StackNotReady(
            "This chapter needs the pg_lake images, about 6 GB on disk. "
            "Run ./meditate --pull-lake, which checks free disk first."
        )
    args = ["--profile", profile.compose_profile] if profile.compose_profile else []
    steps = [[*args, "up", "-d", "--build", "--wait", *PROFILES["core"].services, *profile.services]]
    if profile.setup:
        steps = [*steps, [*args, "run", "--rm", profile.setup]]
    for step in steps:
        result = _docker(*step)
        if result.returncode != 0:
            raise StackNotReady(
                f"docker compose could not start the {profile_name} stack:\n"
                f"{result.stderr[-2000:]}"
            )


def empty_prefix(prefix: str) -> None:
    """Remove every object under s3://lake/<prefix>/."""
    result = _docker(
        "exec", "-T", "s3", "sh", "-c",
        f"mc alias set l http://127.0.0.1:9000 {S3_KEY} {S3_SECRET} >/dev/null && "
        f"mc rm --recursive --force l/{BUCKET}/{prefix}/ >/dev/null 2>&1; true",
    )
    if result.returncode != 0:
        raise StackNotReady(f"could not empty s3://{BUCKET}/{prefix}/: {result.stderr}")


def _rest(method: str, path: str) -> dict:
    request = Request(f"{CATALOG_URL}{path}", method=method)
    with urlopen(request, timeout=30) as response:
        body = response.read()
    return json.loads(body) if body else {}


def purge_namespace(namespace: str) -> None:
    """Drop every table in an Iceberg namespace and delete its files.

    DuckDB's DROP TABLE asks the catalog to keep the files, so a chapter reset
    goes through the REST API with purgeRequested=true instead.
    """
    prefix = _rest("GET", f"/v1/config?warehouse={WAREHOUSE}")["defaults"]["prefix"]
    try:
        listing = _rest("GET", f"/v1/{prefix}/namespaces/{namespace}/tables")
    except HTTPError as missing:
        if missing.code == 404:
            return
        raise
    for table in listing.get("identifiers", []):
        _rest("DELETE", f"/v1/{prefix}/namespaces/{namespace}/tables/{table['name']}?purgeRequested=true")
