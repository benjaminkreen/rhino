"""Article files in an S3-compatible object store.

Every stored file gets its own UUID, and its object key is ``<key>/<uuid>``. Re-ingesting an
article therefore never overwrites the files of an earlier ingestion.
"""

import datetime as dt
import logging
import uuid
from contextlib import closing
from dataclasses import dataclass
from typing import Any

import boto3
from botocore.config import Config as BotoConfig
from botocore.exceptions import BotoCoreError, ClientError
from werkzeug.http import dump_options_header

log = logging.getLogger(__name__)

_CHUNK = 64 * 1024


class ObjectNotFound(Exception):
    pass


@dataclass(frozen=True)
class ObjectRef:
    bucket: str
    key: str
    uuid: str

    @property
    def object_key(self):
        return f"{self.key}/{self.uuid}"


@dataclass
class StoredObject:
    body: Any
    size: int
    content_type: str
    content_disposition: str | None
    last_modified: dt.datetime

    def read(self):
        with closing(self.body) as body:
            return body.read()

    def chunks(self):
        with closing(self.body) as body:
            yield from body.iter_chunks(_CHUNK)

    def close(self):
        self.body.close()


class ObjectStorage:
    def __init__(self, config):
        self._config = config
        self._clients = {}

    def _client(self, bucket):
        editorial = self._config.editorial
        if (
            editorial
            and bucket == editorial.bucket
            and bucket not in self._config.corpus.all_buckets
        ):
            address = editorial.address
        else:
            address = self._config.corpus.address
        if address not in self._clients:
            self._clients[address] = boto3.session.Session().client(
                "s3",
                endpoint_url=address,
                region_name=self._config.region,
                config=BotoConfig(
                    s3={"addressing_style": "path" if self._config.path_style else "auto"},
                    # Many S3-compatible servers reject the newer default integrity headers.
                    request_checksum_calculation="when_required",
                    response_checksum_validation="when_required",
                ),
            )
        return self._clients[address]

    def put(self, bucket, key, fileobj, content_type, download_name):
        ref = ObjectRef(bucket, key, str(uuid.uuid4()))
        self._client(bucket).upload_fileobj(
            fileobj,
            bucket,
            ref.object_key,
            ExtraArgs={
                "ContentType": content_type,
                "ContentDisposition": content_disposition(download_name),
            },
        )
        return ref

    def get(self, ref):
        return self.get_object(ref.bucket, ref.object_key)

    def get_object(self, bucket, object_key):
        try:
            response = self._client(bucket).get_object(Bucket=bucket, Key=object_key)
        except ClientError as e:
            if e.response["Error"]["Code"] in ("NoSuchKey", "404"):
                raise ObjectNotFound(f"{bucket}/{object_key}") from e
            raise
        return StoredObject(
            body=response["Body"],
            size=response["ContentLength"],
            content_type=response.get("ContentType", "application/octet-stream"),
            content_disposition=response.get("ContentDisposition"),
            last_modified=response["LastModified"],
        )

    def discard(self, refs):
        """Delete objects that nothing refers to. Failing to do so only wastes space."""
        for ref in refs:
            try:
                self._client(ref.bucket).delete_object(Bucket=ref.bucket, Key=ref.object_key)
            except (BotoCoreError, ClientError):
                log.warning("Could not delete unused object %s", ref, exc_info=True)

    def create_buckets(self):
        """Create whichever configured buckets don't exist, and return their names."""
        wanted = list(self._config.corpus.all_buckets)
        if self._config.editorial and self._config.editorial.bucket not in wanted:
            wanted.append(self._config.editorial.bucket)
        created = []
        for bucket in wanted:
            client = self._client(bucket)
            try:
                client.head_bucket(Bucket=bucket)
            except ClientError as e:
                if e.response["Error"]["Code"] not in ("404", "NoSuchBucket"):
                    raise
                options = {}
                if self._config.region != "us-east-1":
                    options["CreateBucketConfiguration"] = {
                        "LocationConstraint": self._config.region
                    }
                client.create_bucket(Bucket=bucket, **options)
                created.append(bucket)
        return created


def content_disposition(filename):
    """An ``attachment`` header value, in the RFC 5987 form if the name isn't ASCII."""
    return dump_options_header("attachment", {"filename": filename})
