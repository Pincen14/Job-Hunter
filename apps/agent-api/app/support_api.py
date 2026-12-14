"""Endpoint kecil untuk n8n: n8n tidak menyentuh database langsung (tanpa kredensial DB, logika bisa dites)."""
import uuid
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app import repo
from app.email_split import split_email

router = APIRouter()
MAX_URLS = 1000
MAX_EMAIL_CHARS = 2_000_000


class UrlList(BaseModel):
    urls: list[str] = Field(max_length=MAX_URLS)


class FeedbackIn(BaseModel):
    job_id: uuid.UUID
    decision: Literal["apply", "save", "skip"]
    reason: str | None = Field(None, max_length=500)


class EmailIn(BaseModel):
    id: str = Field(max_length=200)
    subject: str = Field("", max_length=1000)
    html: str = Field("", max_length=MAX_EMAIL_CHARS)
    text: str = Field("", max_length=MAX_EMAIL_CHARS)


class SkipReasonIn(BaseModel):
    job_id: uuid.UUID
    reason: str = Field(min_length=1, max_length=500)


@router.post("/emails/split")
def split(body: EmailIn) -> dict:
    return {"items": split_email(body.id, body.subject, body.html, body.text)}


@router.post("/jobs/unknown-urls")
async def unknown_urls(body: UrlList) -> dict:
    return {"urls": await repo.unknown_urls(body.urls)}


@router.post("/feedback", status_code=201)
async def add_feedback(body: FeedbackIn) -> dict:
    if not await repo.insert_feedback(str(body.job_id), body.decision, body.reason):
        raise HTTPException(404, "lowongan tidak ditemukan")
    return {"status": "tersimpan"}


@router.post("/feedback/reason")
async def add_skip_reason(body: SkipReasonIn) -> dict:
    if not await repo.set_skip_reason(str(body.job_id), body.reason):
        raise HTTPException(404, "belum ada keputusan 'skip' untuk lowongan ini")
    return {"status": "tersimpan"}


@router.get("/reminders")
async def reminders() -> dict:
    return await repo.reminders()
