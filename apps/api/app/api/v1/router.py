"""Aggregate API v1 router."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.v1 import (
    agents,
    auth,
    backup,
    calendar,
    calls,
    campaigns,
    contacts,
    evals,
    knowledge,
    providers,
    reports,
    settings_api,
    system,
    telephony,
    tools,
    training,
    voice,
    voice_stream,
    webhooks,
    whatsapp,
)

api_router = APIRouter()

api_router.include_router(system.router)
api_router.include_router(settings_api.router)
api_router.include_router(backup.router)
api_router.include_router(auth.router)
api_router.include_router(agents.router)
api_router.include_router(calls.router)
api_router.include_router(calendar.router)
api_router.include_router(contacts.router)
api_router.include_router(knowledge.router)
api_router.include_router(telephony.router)
api_router.include_router(campaigns.router)
api_router.include_router(providers.router)
api_router.include_router(tools.router)
api_router.include_router(webhooks.router)
api_router.include_router(evals.router)
api_router.include_router(training.router)
api_router.include_router(voice.router)
api_router.include_router(voice_stream.router)
api_router.include_router(whatsapp.router)
api_router.include_router(reports.router)

__all__ = ["api_router"]
