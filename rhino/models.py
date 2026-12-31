"""The relational schema.

Table and column names are those of the original service, so that existing data can be
copied across table by table.
"""

import datetime as dt

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    Text,
    UniqueConstraint,
)
from sqlalchemy.ext.orderinglist import ordering_list
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow():
    """The current time as a naive UTC value, which is what every timestamp column stores."""
    return dt.datetime.now(dt.UTC).replace(tzinfo=None)


class Base(DeclarativeBase):
    metadata = MetaData()
    type_annotation_map = {str: Text}


def _pk(name):
    return mapped_column(name, Integer, primary_key=True)


def _fk(name, target, **options):
    return mapped_column(name, ForeignKey(target), index=True, **options)


class Created:
    created: Mapped[dt.datetime] = mapped_column(default=utcnow)


class Timestamps(Created):
    last_modified: Mapped[dt.datetime] = mapped_column(
        "lastModified", default=utcnow, onupdate=utcnow
    )


class Journal(Timestamps, Base):
    __tablename__ = "journal"

    id: Mapped[int] = _pk("journalId")
    current_issue_id: Mapped[int | None] = _fk("currentIssueId", "issue.issueId")
    journal_key: Mapped[str] = mapped_column("journalKey", unique=True)
    eissn: Mapped[str | None] = mapped_column("eIssn", unique=True)
    title: Mapped[str | None]

    current_issue: Mapped["Issue | None"] = relationship(foreign_keys=current_issue_id)
    volumes: Mapped[list["Volume"]] = relationship(
        back_populates="journal",
        order_by="Volume.sort_order",
        collection_class=ordering_list("sort_order", reorder_on_append=True),
    )


class Volume(Timestamps, Base):
    __tablename__ = "volume"

    id: Mapped[int] = _pk("volumeId")
    doi: Mapped[str] = mapped_column(unique=True)
    journal_id: Mapped[int] = _fk("journalId", "journal.journalId")
    sort_order: Mapped[int | None] = mapped_column("journalSortOrder")
    display_name: Mapped[str | None] = mapped_column("displayName")

    journal: Mapped[Journal] = relationship(back_populates="volumes")
    issues: Mapped[list["Issue"]] = relationship(back_populates="volume", order_by="Issue.doi")


class IssueArticle(Base):
    __tablename__ = "issueArticleList"

    issue_id: Mapped[int] = mapped_column("issueId", ForeignKey("issue.issueId"), primary_key=True)
    article_id: Mapped[int] = mapped_column(
        "articleId", ForeignKey("article.articleId"), primary_key=True
    )
    sort_order: Mapped[int] = mapped_column("sortOrder")

    article: Mapped["Article"] = relationship()


class Issue(Timestamps, Base):
    __tablename__ = "issue"

    id: Mapped[int] = _pk("issueId")
    doi: Mapped[str] = mapped_column(unique=True)
    volume_id: Mapped[int] = _fk("volumeId", "volume.volumeId")
    display_name: Mapped[str | None] = mapped_column("displayName")
    image_article_id: Mapped[int | None] = _fk("imageArticleId", "article.articleId")

    volume: Mapped[Volume] = relationship(back_populates="issues")
    image_article: Mapped["Article | None"] = relationship()
    article_links: Mapped[list[IssueArticle]] = relationship(
        order_by=IssueArticle.sort_order, cascade="all, delete-orphan"
    )

    @property
    def articles(self):
        return [link.article for link in self.article_links]


class Article(Created, Base):
    __tablename__ = "article"
    __table_args__ = (Index("article_created", "created"),)

    id: Mapped[int] = _pk("articleId")
    doi: Mapped[str] = mapped_column(unique=True)

    ingestions: Mapped[list["ArticleIngestion"]] = relationship(
        back_populates="article", order_by="ArticleIngestion.ingestion_number"
    )


class ArticleIngestion(Timestamps, Base):
    __tablename__ = "articleIngestion"
    __table_args__ = (UniqueConstraint("articleId", "ingestionNumber"),)

    id: Mapped[int] = _pk("ingestionId")
    article_id: Mapped[int] = mapped_column("articleId", ForeignKey("article.articleId"))
    journal_id: Mapped[int] = _fk("journalId", "journal.journalId")
    ingestion_number: Mapped[int] = mapped_column("ingestionNumber")
    title: Mapped[str]
    publication_date: Mapped[dt.date] = mapped_column("publicationDate", index=True)
    revision_date: Mapped[dt.date | None] = mapped_column("revisionDate", index=True)
    publication_stage: Mapped[str | None] = mapped_column("publicationStage")
    article_type: Mapped[str | None] = mapped_column("articleType")
    striking_image_item_id: Mapped[int | None] = _fk("strikingImageItemId", "articleItem.itemId")
    preprint_doi: Mapped[str | None] = mapped_column("preprintDoi")

    article: Mapped[Article] = relationship(back_populates="ingestions")
    journal: Mapped[Journal] = relationship()
    # The ingestion and its striking image refer to each other, so this is set in a second step.
    striking_image: Mapped["ArticleItem | None"] = relationship(
        foreign_keys=striking_image_item_id, post_update=True
    )
    items: Mapped[list["ArticleItem"]] = relationship(
        back_populates="ingestion",
        foreign_keys="ArticleItem.ingestion_id",
        order_by="ArticleItem.id",
    )
    files: Mapped[list["ArticleFile"]] = relationship(
        back_populates="ingestion", order_by="ArticleFile.id"
    )
    revisions: Mapped[list["ArticleRevision"]] = relationship(
        back_populates="ingestion", order_by="ArticleRevision.revision_number"
    )


class ArticleRevision(Created, Base):
    __tablename__ = "articleRevision"

    id: Mapped[int] = _pk("revisionId")
    ingestion_id: Mapped[int] = _fk("ingestionId", "articleIngestion.ingestionId")
    revision_number: Mapped[int] = mapped_column("revisionNumber")

    ingestion: Mapped[ArticleIngestion] = relationship(back_populates="revisions")


class ArticleItem(Created, Base):
    __tablename__ = "articleItem"

    id: Mapped[int] = _pk("itemId")
    ingestion_id: Mapped[int] = _fk("ingestionId", "articleIngestion.ingestionId")
    doi: Mapped[str] = mapped_column(index=True)
    item_type: Mapped[str] = mapped_column("articleItemType")

    ingestion: Mapped[ArticleIngestion] = relationship(
        back_populates="items", foreign_keys=ingestion_id
    )
    files: Mapped[list["ArticleFile"]] = relationship(
        back_populates="item", order_by="ArticleFile.id"
    )

    def file(self, file_type):
        return next((f for f in self.files if f.file_type == file_type), None)


class ArticleFile(Created, Base):
    __tablename__ = "articleFile"
    __table_args__ = (
        UniqueConstraint("ingestionId", "ingestedFileName"),
        UniqueConstraint("ingestionId", "itemId", "fileType"),
    )

    id: Mapped[int] = _pk("fileId")
    ingestion_id: Mapped[int] = mapped_column(
        "ingestionId", ForeignKey("articleIngestion.ingestionId")
    )
    # Ancillary files belong to an ingestion but to no item, and have no type.
    item_id: Mapped[int | None] = _fk("itemId", "articleItem.itemId")
    file_type: Mapped[str | None] = mapped_column("fileType")
    bucket_name: Mapped[str] = mapped_column("bucketName")
    crepo_key: Mapped[str] = mapped_column("crepoKey")
    crepo_uuid: Mapped[str] = mapped_column("crepoUuid", unique=True)
    file_size: Mapped[int] = mapped_column("fileSize", BigInteger)
    ingested_file_name: Mapped[str] = mapped_column("ingestedFileName")

    ingestion: Mapped[ArticleIngestion] = relationship(back_populates="files")
    item: Mapped[ArticleItem | None] = relationship(back_populates="files")


class ArticleRelationship(Timestamps, Base):
    __tablename__ = "articleRelationship"

    id: Mapped[int] = _pk("articleRelationshipId")
    source_article_id: Mapped[int] = _fk("sourceArticleId", "article.articleId")
    target_article_id: Mapped[int] = _fk("targetArticleId", "article.articleId")
    type: Mapped[str]
    specific_use: Mapped[str | None] = mapped_column("specificUse")

    source_article: Mapped[Article] = relationship(foreign_keys=source_article_id)
    target_article: Mapped[Article] = relationship(foreign_keys=target_article_id)


class ArticleListEntry(Base):
    __tablename__ = "articleListJoinTable"

    list_id: Mapped[int] = mapped_column(
        "articleListId", ForeignKey("articleList.articleListId"), primary_key=True
    )
    article_id: Mapped[int] = mapped_column(
        "articleId", ForeignKey("article.articleId"), primary_key=True
    )
    sort_order: Mapped[int] = mapped_column("sortOrder")

    article: Mapped[Article] = relationship()


class ArticleList(Timestamps, Base):
    __tablename__ = "articleList"
    __table_args__ = (UniqueConstraint("journalId", "listType", "listKey"),)

    id: Mapped[int] = _pk("articleListId")
    list_type: Mapped[str] = mapped_column("listType")
    list_key: Mapped[str] = mapped_column("listKey")
    display_name: Mapped[str | None] = mapped_column("displayName")
    journal_id: Mapped[int] = mapped_column("journalId", ForeignKey("journal.journalId"))

    journal: Mapped[Journal] = relationship()
    entries: Mapped[list[ArticleListEntry]] = relationship(
        order_by=ArticleListEntry.sort_order, cascade="all, delete-orphan"
    )

    @property
    def articles(self):
        return [entry.article for entry in self.entries]


class Category(Timestamps, Base):
    __tablename__ = "category"
    __table_args__ = (CheckConstraint("path LIKE '/%'"),)

    id: Mapped[int] = _pk("categoryId")
    path: Mapped[str] = mapped_column(unique=True)


class ArticleCategoryAssignment(Base):
    __tablename__ = "articleCategoryAssignment"

    article_id: Mapped[int] = mapped_column(
        "articleId", ForeignKey("article.articleId"), primary_key=True
    )
    category_id: Mapped[int] = mapped_column(
        "categoryId", ForeignKey("category.categoryId"), primary_key=True
    )
    weight: Mapped[int]

    article: Mapped[Article] = relationship()
    category: Mapped[Category] = relationship()


class ArticleCategoryAssignmentFlag(Created, Base):
    __tablename__ = "articleCategoryAssignmentFlag"
    __table_args__ = (
        ForeignKeyConstraint(
            ["articleId", "categoryId"],
            ["articleCategoryAssignment.articleId", "articleCategoryAssignment.categoryId"],
            ondelete="CASCADE",
        ),
    )

    id: Mapped[int] = _pk("flagId")
    article_id: Mapped[int] = _fk("articleId", "article.articleId")
    category_id: Mapped[int] = _fk("categoryId", "category.categoryId")
    user_profile_id: Mapped[int | None] = mapped_column("userProfileId", BigInteger)

    article: Mapped[Article] = relationship()
    category: Mapped[Category] = relationship()


class Comment(Timestamps, Base):
    __tablename__ = "comment"

    id: Mapped[int] = _pk("commentId")
    uri: Mapped[str] = mapped_column("commentURI", unique=True)
    article_id: Mapped[int] = _fk("articleId", "article.articleId")
    parent_id: Mapped[int | None] = _fk("parentId", "comment.commentId")
    user_profile_id: Mapped[int | None] = mapped_column("userProfileId", BigInteger)
    title: Mapped[str | None]
    body: Mapped[str | None]
    competing_interest_body: Mapped[str | None] = mapped_column("competingInterestBody")
    highlighted_text: Mapped[str | None] = mapped_column("highlightedText")
    is_removed: Mapped[bool] = mapped_column("isRemoved", default=False)
    author_email_address: Mapped[str | None] = mapped_column("authorEmailAddress")
    author_name: Mapped[str | None] = mapped_column("authorName")

    article: Mapped[Article] = relationship()
    parent: Mapped["Comment | None"] = relationship(remote_side=id)


class CommentFlag(Timestamps, Base):
    __tablename__ = "commentFlag"

    id: Mapped[int] = _pk("commentFlagId")
    comment_id: Mapped[int] = _fk("commentId", "comment.commentId")
    user_profile_id: Mapped[int | None] = mapped_column("userProfileId", BigInteger)
    reason: Mapped[str]
    body: Mapped[str | None] = mapped_column("comment")

    comment: Mapped[Comment] = relationship()
