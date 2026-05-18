"""Pydantic response schemas for KAP notification and enrichment resources."""

from pydantic import AwareDatetime, BaseModel, ConfigDict, computed_field

KAP_BILDIRIM_URL_TEMPLATE: str = "https://www.kap.org.tr/tr/Bildirim/{kap_id}"


class KapNotificationResponseSchema(BaseModel):
    """Serialized view of a KapNotification record returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    kap_id: str
    ticker: str | None
    subject: str | None
    published_at: AwareDatetime
    enrichment_status: str

    @computed_field  # type: ignore[prop-decorator]
    @property
    def source_url(self) -> str:
        """Public KAP URL for this notification."""
        return KAP_BILDIRIM_URL_TEMPLATE.format(kap_id=self.kap_id)


class KapEnrichmentResponseSchema(BaseModel):
    """Serialized view of a KapEnrichment record returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    notification_id: int
    summary_tr: str | None
    summary_en: str | None
    sentiment_score: float | None
    category: str | None
    importance: str | None


class KapNotificationDetailResponseSchema(BaseModel):
    """Detailed view of a KapNotification with its enrichment record.

    raw_html is intentionally excluded -- it is an internal scraper artifact
    and must never be surfaced to API consumers.
    """

    model_config = ConfigDict(from_attributes=True)

    id: int
    kap_id: str
    ticker: str | None
    subject: str | None
    content: str | None
    pdf_urls: list[str]
    published_at: AwareDatetime
    fetched_at: AwareDatetime
    enrichment_status: str
    enrichment: KapEnrichmentResponseSchema | None = None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def source_url(self) -> str:
        """Public KAP URL for this notification."""
        return KAP_BILDIRIM_URL_TEMPLATE.format(kap_id=self.kap_id)
