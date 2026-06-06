"""Pydantic schemas for WebSocket streaming event envelopes.

Three event types flow from server to client:

connected  -- sent once immediately after the socket is accepted, confirms
              the filters that are active for this connection.
heartbeat  -- sent when no filing matches the filter within HEARTBEAT_SECONDS,
              keeps proxies from closing idle connections.
filing     -- wraps a FilingResponseSchema; emitted for each new ingested
              filing that matches the connection filters.
"""

from typing import Literal

from pydantic import BaseModel

from app.schemas.kap import FilingResponseSchema


class FiltersSchema(BaseModel):
    """Active filters echoed back in the connected ack."""

    source: str | None
    ticker: str | None


class ConnectedEventSchema(BaseModel):
    """Server-to-client ack sent immediately after authentication."""

    type: Literal["connected"] = "connected"
    filters: FiltersSchema


class HeartbeatEventSchema(BaseModel):
    """Server-to-client keepalive sent when no events arrive within the heartbeat window."""

    type: Literal["heartbeat"] = "heartbeat"


class FilingEventSchema(BaseModel):
    """Server-to-client event wrapping a new filing that matches the connection filters."""

    type: Literal["filing"] = "filing"
    data: FilingResponseSchema
