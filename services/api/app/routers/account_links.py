"""Invitations and recovery for existing local session authentication."""
import hashlib
import logging
import re
import secrets
from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError

from ..account_mail import configured, send_link
from ..audit import record_audit_bg
from ..auth import delete_user_sessions, hash_password, require_admin
from ..config import settings
from ..database import AsyncSessionLocal, get_db
from ..models import AccountLink, AccountRateLimit, User, UserEmail

router = APIRouter(tags=["accounts"])
GENERIC = "If an eligible account uses that email, a password reset link will be sent."


def normalize_email(value):
    value = value.strip().lower()
    if len(value) > 254 or not re.fullmatch(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?\.[a-z]{2,63}", value):
        raise ValueError("Enter a valid email address")
    local, domain = value.rsplit("@", 1)
    if (len(local) > 64 or local.startswith(".") or local.endswith(".") or ".." in local
            or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part) for part in domain.split("."))):
        raise ValueError("Enter a valid email address")
    return value


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class EmailIn(BaseModel):
    email: str = Field(max_length=254)
    _email = field_validator("email")(normalize_email)


class InviteIn(EmailIn):
    role: Literal["admin", "user", "viewer"] = "user"


class EmailUpdate(BaseModel):
    email: str | None = Field(default=None, max_length=254)

    @field_validator("email")
    @classmethod
    def email_value(cls, value):
        return normalize_email(value) if value is not None else None


class TokenIn(BaseModel):
    token: str = Field(min_length=32, max_length=128)


class ResetIn(TokenIn):
    password: str = Field(min_length=12, max_length=72)

    @field_validator("password")
    @classmethod
    def password_bytes(cls, value):
        if len(value.encode("utf-8")) > 72:
            raise ValueError("Password must be at most 72 UTF-8 bytes")
        return value


class AcceptIn(ResetIn):
    username: str = Field(min_length=3, max_length=64)
    display_name: str | None = Field(default=None, max_length=200)

    @field_validator("username")
    @classmethod
    def username_value(cls, value):
        value = value.strip().lower()
        if not re.fullmatch(r"[a-z0-9_.-]{3,64}", value):
            raise ValueError("Use 3–64 letters, numbers, dots, underscores or hyphens")
        return value


def link_out(row):
    status = row.status
    if status in ("active", "pending") and row.expires_at <= datetime.utcnow():
        status = "expired"
    return dict(id=row.id, email=row.email, role=row.role, status=status,
                created_at=row.created_at.isoformat()+"Z", expires_at=row.expires_at.isoformat()+"Z")


async def lock_accounts(db):
    # All email assignments, token rotations and acceptance share one lock.
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtext('obtv_account_links'))"))


async def rate_limit(db, request, action, identity="", maximum=100, seconds=900):
    now = datetime.utcnow()
    bucket = int(now.timestamp()) // seconds
    subject = identity or (request.client.host if request.client else "unknown")
    key = f"{action}:{bucket}:{digest(subject)}"
    stmt = insert(AccountRateLimit).values(key=key, hits=1, expires_at=now+timedelta(seconds=seconds*2))
    hits = (await db.execute(stmt.on_conflict_do_update(
        index_elements=["key"], set_={"hits": AccountRateLimit.hits+1}).returning(AccountRateLimit.hits))).scalar_one()
    await db.execute(delete(AccountRateLimit).where(AccountRateLimit.expires_at < now))
    await db.commit()
    if hits > maximum:
        raise HTTPException(429, "Too many attempts. Please try again later.", headers={"Retry-After":str(seconds)})


async def revoke_links(db, *, email=None, user_id=None, purpose=None):
    stmt = update(AccountLink).where(AccountLink.status.in_(["active", "pending"]))
    if email is not None: stmt = stmt.where(AccountLink.email == email)
    if user_id is not None: stmt = stmt.where(AccountLink.user_id == user_id)
    if purpose: stmt = stmt.where(AccountLink.purpose == purpose)
    await db.execute(stmt.values(status="revoked"))


async def issue(db, email, purpose, role=None, user_id=None):
    # Caller holds account lock. Rotate old tokens before the email is sent.
    await revoke_links(db, email=email, purpose=purpose)
    raw = secrets.token_urlsafe(32)
    row = AccountLink(token_hash=digest(raw), purpose=purpose, email=email, role=role,
        user_id=user_id, status="pending",
        expires_at=datetime.utcnow()+timedelta(hours=48 if purpose=="invite" else 1))
    db.add(row)
    await db.commit()
    try:
        await send_link(email, raw, purpose)
    except HTTPException:
        await db.execute(update(AccountLink).where(AccountLink.id==row.id, AccountLink.status=="pending").values(status="failed"))
        await db.commit()
        raise
    # Concurrent revocation must win over late send completion.
    await db.execute(update(AccountLink).where(AccountLink.id==row.id, AccountLink.status=="pending").values(status="active"))
    await db.commit()
    await db.refresh(row)
    return row


async def usable(db, token, purpose):
    row = (await db.execute(select(AccountLink).where(
        AccountLink.token_hash==digest(token), AccountLink.purpose==purpose).with_for_update())).scalar_one_or_none()
    if not row or row.status!="active" or row.expires_at <= datetime.utcnow():
        raise HTTPException(400, "This link is invalid, expired, or already used. Request a new link.")
    return row


@router.get("/users/mail-status")
async def mail_status(request: Request):
    require_admin(request)
    return dict(configured=configured(), sender=settings.mail_from, app_url=settings.public_app_url)


@router.get("/users/email-addresses")
async def emails(request: Request, db=Depends(get_db)):
    require_admin(request)
    rows=(await db.execute(select(UserEmail))).scalars().all()
    return [dict(user_id=r.user_id,email=r.email) for r in rows]


@router.put("/users/{id}/email")
async def set_email(id: str, body: EmailUpdate, request: Request, db=Depends(get_db)):
    require_admin(request)
    await lock_accounts(db)
    if not await db.get(User,id): raise HTTPException(404,"User not found")
    existing = await db.get(UserEmail,id)
    duplicate=(await db.execute(select(UserEmail).where(UserEmail.email==body.email,UserEmail.user_id!=id))).scalar_one_or_none() if body.email else None
    if duplicate: raise HTTPException(409,"That email is already assigned to another account")
    await revoke_links(db,user_id=id,purpose="reset")
    if body.email: await revoke_links(db,email=body.email)
    if existing:
        if body.email: existing.email=body.email
        else: await db.delete(existing)
    elif body.email: db.add(UserEmail(user_id=id,email=body.email))
    await db.commit()
    return dict(user_id=id,email=body.email)


@router.get("/users/invitations")
async def invitations(request: Request, db=Depends(get_db)):
    require_admin(request)
    rows=(await db.execute(select(AccountLink).where(AccountLink.purpose=="invite").order_by(AccountLink.created_at.desc()).limit(500))).scalars().all()
    return [link_out(r) for r in rows]


async def create_invite(body, request, db, source_id=None):
    if not configured(): raise HTTPException(503,"Account email is not configured. Contact your administrator.")
    await rate_limit(db,request,"invite",body.email,maximum=3)
    await lock_accounts(db)
    if source_id:
        previous = await db.get(AccountLink, source_id, populate_existing=True)
        if not previous or previous.status in ("used", "revoked"):
            raise HTTPException(409, "Invitation already accepted or revoked. Create a new invitation if needed.")
    if (await db.execute(select(UserEmail).where(UserEmail.email==body.email))).scalar_one_or_none():
        raise HTTPException(409,"An account already uses that email. Use password reset instead.")
    return link_out(await issue(db,body.email,"invite",role=body.role))


@router.post("/users/invitations", status_code=201)
async def invite(body: InviteIn, request: Request, db=Depends(get_db)):
    require_admin(request)
    return await create_invite(body,request,db)


@router.post("/users/invitations/{id}/resend")
async def resend(id: str, request: Request, db=Depends(get_db)):
    require_admin(request)
    row=await db.get(AccountLink,id)
    if not row or row.purpose!="invite": raise HTTPException(404,"Invitation not found")
    if row.status in ("used", "revoked"): raise HTTPException(409,"Invitation already accepted or revoked. Create a new invitation if needed.")
    return await create_invite(InviteIn(email=row.email,role=row.role),request,db,source_id=id)


@router.delete("/users/invitations/{id}", status_code=204)
async def revoke(id: str, request: Request, db=Depends(get_db)):
    require_admin(request)
    await lock_accounts(db)
    row=await db.get(AccountLink,id)
    if not row or row.purpose!="invite": raise HTTPException(404,"Invitation not found")
    if row.status=="used": raise HTTPException(409,"Invitation already accepted")
    row.status="revoked"
    await db.commit()


@router.post("/auth/invite/inspect")
async def inspect_invite(body: TokenIn, request: Request, db=Depends(get_db)):
    await rate_limit(db,request,"inspect")
    row=await usable(db,body.token,"invite")
    return dict(email=row.email,role=row.role,expires_at=row.expires_at.isoformat()+"Z")


@router.post("/auth/invite/accept")
async def accept(body: AcceptIn, request: Request, db=Depends(get_db)):
    await rate_limit(db,request,"accept")
    await lock_accounts(db)
    row=await usable(db,body.token,"invite")
    if (await db.execute(select(User).where(User.username==body.username))).scalar_one_or_none():
        raise HTTPException(409,"That username is already taken")
    if (await db.execute(select(UserEmail).where(UserEmail.email==row.email))).scalar_one_or_none():
        raise HTTPException(409,"An account already uses this email")
    user=User(username=body.username,display_name=body.display_name or None,
              password_hash=hash_password(body.password),role=row.role,disabled=False)
    db.add(user)
    try:
        await db.flush()
        db.add(UserEmail(user_id=user.id,email=row.email))
        row.status="used"
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409,"That username or email is already in use") from None
    record_audit_bg(user=user, method="POST", path="/api/auth/invite/accept", status_code=200)
    return {"message":"Account created. Sign in with your new username and password."}


async def send_reset(email):
    try:
        async with AsyncSessionLocal() as db:
            await lock_accounts(db)
            row=(await db.execute(select(User).join(UserEmail,UserEmail.user_id==User.id)
                                 .where(UserEmail.email==email,User.disabled==False))).scalar_one_or_none()
            if row: await issue(db,email,"reset",user_id=row.id)
    except Exception:
        # No addresses, provider payloads, credentials or tokens in logs.
        logging.getLogger(__name__).warning("Password reset email could not be sent")


@router.post("/auth/password/forgot")
async def forgot(body: EmailIn, request: Request, tasks: BackgroundTasks, db=Depends(get_db)):
    if not configured(): raise HTTPException(503,"Account email is not configured. Contact your administrator.")
    await rate_limit(db,request,"forgot-ip")
    # Same rate limits apply to existing and unknown addresses.
    await rate_limit(db,request,"forgot-email",body.email,maximum=3)
    tasks.add_task(send_reset,body.email)
    return {"message":GENERIC}


@router.post("/auth/password/reset")
async def reset(body: ResetIn, request: Request, db=Depends(get_db)):
    await rate_limit(db,request,"reset")
    await lock_accounts(db)
    row=await usable(db,body.token,"reset")
    user=await db.get(User,row.user_id)
    email=await db.get(UserEmail,row.user_id)
    if not user or user.disabled or not email or email.email!=row.email:
        raise HTTPException(400,"This link is no longer valid. Request a new link.")
    user.password_hash=hash_password(body.password)
    row.status="used"
    await revoke_links(db,user_id=user.id,purpose="reset")
    await delete_user_sessions(db,user.id)
    await db.commit()
    record_audit_bg(user=user, method="POST", path="/api/auth/password/reset", status_code=200)
    return {"message":"Password reset. Sign in with your new password."}
