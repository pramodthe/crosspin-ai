"""File storage: the local default and the S3 backend with a fake client (no network)."""

import io

import pytest
from botocore.exceptions import ClientError

import config
import storage


class FakeS3:
    """Stands in for a boto3 S3 client: keeps objects in a dict."""

    def __init__(self):
        self.objects: dict[tuple[str, str], tuple[bytes, str]] = {}
        self.presigned: list[dict] = []

    def put_object(self, *, Bucket, Key, Body, ContentType):  # noqa: N803 - boto3's names
        self.objects[(Bucket, Key)] = (Body, ContentType)

    def get_object(self, *, Bucket, Key):  # noqa: N803
        if (Bucket, Key) not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey", "Message": "missing"}}, "GetObject")
        return {"Body": io.BytesIO(self.objects[(Bucket, Key)][0])}

    def generate_presigned_url(self, operation, *, Params, ExpiresIn):  # noqa: N803
        self.presigned.append({"operation": operation, "params": Params, "expires": ExpiresIn})
        return f"https://signed.example/{Params['Bucket']}/{Params['Key']}?expires={ExpiresIn}"


@pytest.fixture
def settings_env(monkeypatch, tmp_path):
    """Set storage variables for one test; settings are re-read before and after."""

    def apply(**env):
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        config.get_settings.cache_clear()

    monkeypatch.setenv("STORAGE_DIR", str(tmp_path / "files"))
    for name in ("STORAGE_BACKEND", "S3_BUCKET", "S3_ENDPOINT_URL", "S3_REGION"):
        monkeypatch.delenv(name, raising=False)
    config.get_settings.cache_clear()
    yield apply
    storage.set_s3_client(None)
    monkeypatch.undo()
    config.get_settings.cache_clear()


@pytest.fixture
def s3(settings_env):
    settings_env(STORAGE_BACKEND="s3", S3_BUCKET="drc-test", S3_URL_EXPIRES_S="900")
    fake = FakeS3()
    storage.set_s3_client(fake)
    return fake


def test_local_is_the_default_and_round_trips(settings_env, tmp_path):
    assert storage.backend() == "local"
    url = storage.save_bytes(b"%PDF-1.7 local", "../My Plan (1).pdf")
    assert url.startswith("local://") and url.endswith("/My Plan _1_.pdf")
    assert storage.read_bytes(url) == b"%PDF-1.7 local"
    assert storage.path_for_key(storage.key_of(url)).is_relative_to(tmp_path / "files")
    assert storage.browser_url(url) == (
        "http://localhost:8000/files/" + url.removeprefix("local://").replace(" ", "%20")
    )


def test_s3_saves_under_a_random_key_and_returns_an_s3_url(s3):
    url = storage.save_bytes(b"%PDF-1.7 in a bucket", "set a.pdf")

    bucket, key = storage.s3_location(url)
    assert url == f"s3://drc-test/{key}" and bucket == "drc-test"
    folder, name = key.split("/")
    assert len(folder) == 32 and name == "set a.pdf"
    assert s3.objects[("drc-test", key)] == (b"%PDF-1.7 in a bucket", "application/pdf")
    assert storage.read_bytes(url) == b"%PDF-1.7 in a bucket"

    other = storage.save_bytes(b"x", "set a.pdf")
    assert other != url  # same name, different key: nothing is overwritten


def test_s3_browser_url_is_a_short_lived_presigned_link(s3):
    url = storage.save_bytes(b"# checklist", "practice-qa-checklist.md")
    link = storage.browser_url(url)

    _, key = storage.s3_location(url)
    assert link == f"https://signed.example/drc-test/{key}?expires=900"
    call = s3.presigned[-1]
    assert call["operation"] == "get_object" and call["expires"] == 900
    assert call["params"]["Bucket"] == "drc-test" and call["params"]["Key"] == key
    assert call["params"]["ResponseContentType"] == "text/markdown"
    assert call["params"]["ResponseContentDisposition"].startswith("inline")


def test_s3_missing_object_reads_as_file_not_found(s3):
    with pytest.raises(FileNotFoundError):
        storage.read_bytes("s3://drc-test/nope/missing.pdf")
    with pytest.raises(FileNotFoundError):
        storage.s3_location("s3://bucket-without-key")


def test_urls_are_read_by_their_own_prefix_after_a_switch_of_backend(settings_env, s3):
    in_bucket = storage.save_bytes(b"in the bucket", "a.pdf")
    settings_env(STORAGE_BACKEND="local")  # the deployment switches back to disk
    on_disk = storage.save_bytes(b"on disk", "b.pdf")

    assert on_disk.startswith("local://")
    assert storage.read_bytes(in_bucket) == b"in the bucket"  # still found in S3
    assert storage.read_bytes(on_disk) == b"on disk"
    assert storage.browser_url(in_bucket).startswith("https://signed.example/")
    assert storage.browser_url("https://elsewhere.example/x.pdf") == (
        "https://elsewhere.example/x.pdf"
    )


def test_bad_storage_settings_are_named(settings_env):
    settings_env(STORAGE_BACKEND="s3")
    with pytest.raises(ValueError, match="S3_BUCKET"):
        storage.backend()
    settings_env(STORAGE_BACKEND="ftp")
    with pytest.raises(ValueError, match="STORAGE_BACKEND"):
        storage.save_bytes(b"x", "a.pdf")


def test_a_real_boto3_client_presigns_without_any_network(settings_env):
    # Signing is done locally, so this checks our parameters against boto3 itself.
    settings_env(
        STORAGE_BACKEND="s3",
        S3_BUCKET="drc-test",
        S3_ENDPOINT_URL="https://s3.example.test",
        S3_REGION="ap-southeast-2",
        S3_ACCESS_KEY_ID="test-key-id",
        S3_SECRET_ACCESS_KEY="test-secret",
    )
    storage.set_s3_client(None)
    link = storage.browser_url("s3://drc-test/3f2a/set-a.pdf")

    assert link.startswith("https://s3.example.test/drc-test/3f2a/set-a.pdf?")
    assert "X-Amz-Expires=3600" in link and "X-Amz-Signature=" in link
    assert "response-content-type=application%2Fpdf" in link
    assert "test-secret" not in link
