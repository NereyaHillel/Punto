"""Where the history files live: a folder, or S3 (its answers are stubbed)."""

import io

import boto3
import pytest
from botocore.exceptions import ClientError
from botocore.response import StreamingBody
from botocore.stub import Stubber

from transit.history_store import DirStore, Manifest, S3Store


def test_a_folder(tmp_path):
    store = DirStore(tmp_path / "out")
    assert (store.get("a/b.gz"), store.keys("a/")) == (None, [])
    store.put("a/b.gz", b"1")
    store.put("a/c/d.gz", b"2")
    store.put("z.gz", b"3")
    assert (store.get("a/b.gz"), store.keys("a/")) == (b"1", ["a/b.gz", "a/c/d.gz"])
    store.delete("a/b.gz")
    store.delete("a/b.gz")  # already gone
    assert store.keys("a/") == ["a/c/d.gz"]


@pytest.fixture
def s3():
    client = boto3.client(
        "s3", region_name="eu-north-1", aws_access_key_id="x", aws_secret_access_key="x"
    )
    with Stubber(client) as stub:
        yield S3Store("bucket", client), stub
        stub.assert_no_pending_responses()


def test_s3(s3):
    store, stub = s3
    at = {"Bucket": "bucket", "Key": "a"}
    stub.add_response("put_object", {}, {**at, "Body": b"1"})
    stub.add_response("get_object", {"Body": StreamingBody(io.BytesIO(b"1"), 1)}, at)
    stub.add_client_error("get_object", "NoSuchKey", expected_params=at)
    stub.add_response("delete_object", {}, at)
    store.put("a", b"1")
    assert (store.get("a"), store.get("a")) == (b"1", None)
    store.delete("a")


def test_s3_lists_every_page(s3):
    store, stub = s3
    ask = {"Bucket": "bucket", "Prefix": "p/"}
    more = {"IsTruncated": True, "NextContinuationToken": "t", "Contents": [{"Key": "p/1"}]}
    stub.add_response("list_objects_v2", more, ask)
    last = {"IsTruncated": False, "Contents": [{"Key": "p/2"}]}
    stub.add_response("list_objects_v2", last, {**ask, "ContinuationToken": "t"})
    assert store.keys("p/") == ["p/1", "p/2"]


def test_s3_another_error_is_raised(s3):
    store, stub = s3
    stub.add_client_error("get_object", "AccessDenied")
    with pytest.raises(ClientError):
        store.get("a")


def test_a_manifest_reads_back():
    m = Manifest("2026-12-02", 1, 10, 100, 80, "abc", "2026-12-03T06:30:00+02:00")
    assert Manifest.read(m.write()) == m
    assert (m.seen_share, Manifest("d", 1, 0, 0, 0, "", "").seen_share) == (0.8, 0)
