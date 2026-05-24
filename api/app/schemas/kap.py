"""Pydantic response schemas for KAP notification and enrichment resources."""

from pydantic import AwareDatetime, BaseModel, ConfigDict, computed_field

from app.services.sources.sec_edgar import build_sec_filing_url

KAP_BILDIRIM_URL_TEMPLATE: str = "https://www.kap.org.tr/tr/Bildirim/{kap_id}"


class KapNotificationResponseSchema(BaseModel):
    """Serialized view of a KapNotification record returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    kap_id: str | None
    ticker: str | None
    subject: str | None
    published_at: AwareDatetime
    enrichment_status: str
    # Multi-source fields added in migration 005.
    source: str
    filing_type: str | None
    # external_id is the source-agnostic dedup key (kap_id for KAP rows,
    # SEC accession number for sec_edgar, indicator code for tcmb_evds, ...).
    # Always present after migration 005 backfill.
    external_id: str

    @computed_field  # type: ignore[prop-decorator]
    @property
    def source_url(self) -> str:
        """Public URL for this filing, source-aware.

        - kap: KAP bildirim detail page
        - sec_edgar: EDGAR archive index URL (derived from accession number)
        - other sources: empty string (no stable public URL pattern yet)
        """
        if self.source == "kap" and self.kap_id:
            return KAP_BILDIRIM_URL_TEMPLATE.format(kap_id=self.kap_id)
        if self.source == "sec_edgar" and self.external_id:
            return build_sec_filing_url(self.external_id)
        return ""


class KapEnrichmentResponseSchema(BaseModel):
    """Serialized view of a KapEnrichment record returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    notification_id: int
    summary_tr: str | None
    summary_en: str | None
    sentiment_score: float | None
    category: str | None
    # event_subtype captures fine-grain detail for corporate_action category rows.
    event_subtype: str | None
    importance: str | None


class KapNotificationDetailResponseSchema(BaseModel):
    """Detailed view of a KapNotification with its enrichment record.

    raw_html is intentionally excluded -- it is an internal scraper artifact
    and must never be surfaced to API consumers.
    """

    model_config = ConfigDict(from_attributes=True)

    id: int
    kap_id: str | None
    ticker: str | None
    subject: str | None
    content: str | None
    pdf_urls: list[str]
    published_at: AwareDatetime
    fetched_at: AwareDatetime
    enrichment_status: str
    # Multi-source fields added in migration 005.
    source: str
    filing_type: str | None
    external_id: str
    enrichment: KapEnrichmentResponseSchema | None = None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def source_url(self) -> str:
        """Public URL for this filing, source-aware.

        - kap: KAP bildirim detail page
        - sec_edgar: EDGAR archive index URL (derived from accession number)
        - other sources: empty string (no stable public URL pattern yet)
        """
        if self.source == "kap" and self.kap_id:
            return KAP_BILDIRIM_URL_TEMPLATE.format(kap_id=self.kap_id)
        if self.source == "sec_edgar" and self.external_id:
            return build_sec_filing_url(self.external_id)
        return ""


class FilingResponseSchema(KapNotificationResponseSchema):
    """Public alias for KapNotificationResponseSchema in /v1/filings endpoints.

    Subclassing (rather than aliasing) causes OpenAPI to emit a distinct
    FilingResponseSchema component, which is correct for the brand pivot
    to FinEventa: consumers of /v1/filings see a stable, source-agnostic
    schema name regardless of the underlying KAP implementation detail.
    """


class FilingDetailResponseSchema(KapNotificationDetailResponseSchema):
    """Public alias for KapNotificationDetailResponseSchema in /v1/filings endpoints.

    Same rationale as FilingResponseSchema: separate OpenAPI component,
    stable contract for the multi-source filings namespace.
    """
