"""Service configuration, read from ``rhino.yaml``.

Secrets never belong in this file. Object-storage credentials come from the standard AWS
sources (``AWS_ACCESS_KEY_ID``/``AWS_SECRET_ACCESS_KEY``, a shared profile, an instance role).
"""

import datetime as dt
import os
from dataclasses import dataclass, field

import yaml


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class BucketConfig:
    """Where a set of files lives. ``address`` is the S3 endpoint URL; None means AWS itself."""

    bucket: str
    address: str | None = None
    secondary_buckets: tuple[str, ...] = ()

    @property
    def all_buckets(self):
        return (self.bucket, *(b for b in self.secondary_buckets if b != self.bucket))


@dataclass(frozen=True)
class TaxonomyConfig:
    server: str | None = None
    thesaurus: str | None = None
    category_blacklist: tuple[str, ...] = ()


@dataclass(frozen=True)
class Config:
    corpus: BucketConfig
    editorial: BucketConfig | None = None
    region: str = "us-east-1"
    path_style: bool = True
    database_url: str = "sqlite:///rhino.db"
    pretty_print_json: bool = True
    max_upload_bytes: int | None = None
    taxonomy: TaxonomyConfig = field(default_factory=TaxonomyConfig)
    competing_interest_policy_start: dt.date = dt.date(2009, 3, 20)
    revision_date_meta_name: str | None = None
    publication_stage_meta_name: str | None = None

    @classmethod
    def load(cls, path=None):
        path = path or os.environ.get("RHINO_CONFIG", "rhino.yaml")
        try:
            with open(path, encoding="utf-8") as f:
                raw = yaml.safe_load(f)
        except FileNotFoundError:
            raise ConfigError(
                f"Configuration file not found: {path}. "
                "Set RHINO_CONFIG, or copy rhino.example.yaml to rhino.yaml."
            ) from None
        return cls.from_mapping(raw or {})

    @classmethod
    def from_mapping(cls, raw):
        repo = raw.get("contentRepo") or {}
        corpus = _bucket(repo.get("corpus"), "contentRepo.corpus")
        if corpus is None:
            raise ConfigError("contentRepo.corpus is required")
        taxonomy = raw.get("taxonomy") or {}
        custom_meta = raw.get("manuscriptCustomMeta") or {}
        policy_start = raw.get("competingInterestPolicyStart", cls.competing_interest_policy_start)
        if isinstance(policy_start, str):
            policy_start = dt.date.fromisoformat(policy_start)
        return cls(
            corpus=corpus,
            editorial=_bucket(repo.get("editorial"), "contentRepo.editorial"),
            region=repo.get("region", cls.region),
            path_style=repo.get("pathStyle", cls.path_style),
            database_url=(
                os.environ.get("RHINO_DATABASE_URL") or raw.get("databaseUrl") or cls.database_url
            ),
            pretty_print_json=raw.get("prettyPrintJson", True),
            max_upload_bytes=raw.get("maxUploadBytes"),
            taxonomy=TaxonomyConfig(
                server=taxonomy.get("server"),
                thesaurus=taxonomy.get("thesaurus"),
                category_blacklist=tuple(taxonomy.get("categoryBlacklist") or ()),
            ),
            competing_interest_policy_start=policy_start,
            revision_date_meta_name=custom_meta.get("revisionDate"),
            publication_stage_meta_name=custom_meta.get("publicationStage"),
        )


def _bucket(raw, name):
    if not raw:
        return None
    if not raw.get("bucket"):
        raise ConfigError(f"{name}.bucket is required")
    return BucketConfig(
        bucket=raw["bucket"],
        address=raw.get("address"),
        secondary_buckets=tuple(raw.get("secondaryBuckets") or ()),
    )
