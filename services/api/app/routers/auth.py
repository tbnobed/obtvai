from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..audit import record_audit_bg
from ..auth import (
    COOKIE_NAME,
    create_session,
    current_user,
    delete_session,
    delete_user_sessions,
    hash_password,
    new_session_token,
    set_session_cookie,
    verify_password,
)
from ..database import get_db
from ..models import User, UserSession, UserSmsConsent
from ..schemas import LoginIn, PasswordChangeIn, SessionUserOut, SmsConsentIn, SmsConsentOut, SMS_CONSENT_TEXT

router = APIRouter(prefix="/auth", tags=["auth"])


def _session_user(u: User) -> SessionUserOut:
    return SessionUserOut(id=u.id, username=u.username, display_name=u.display_name, role=u.role)


@router.post("/login", response_model=SessionUserOut)
async def login(body: LoginIn, request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    username = body.username.strip().lower()
    ip = request.client.host if request.client else None
    user = (await db.execute(select(User).where(User.username == username))).scalar_one_or_none()
    # Verify against a constant dummy hash when the user is unknown so the
    # response time does not reveal which usernames exist.
    dummy = "$2b$12$C6UzMDM.H6dfI/f/IKcEeO7ZBpTd/O0iBLW6dB2Sy0YO5FeSNr8B2"
    ok = verify_password(body.password, user.password_hash if user else dummy)
    if not user or not ok or user.disabled:
        record_audit_bg(username=username, method="POST",
                        path="/api/auth/login", status_code=401, ip=ip)
        raise HTTPException(status_code=401, detail="Invalid username or password")
    record_audit_bg(user=user, method="POST",
                    path="/api/auth/login", status_code=200, ip=ip)
    token = new_session_token()
    await create_session(db, user.id, token)
    await db.commit()
    set_session_cookie(response, token)
    out = _session_user(user)
    if body.return_token:
        out.token = token
    return out


@router.post("/logout", status_code=204)
async def logout(request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    token = request.cookies.get(COOKIE_NAME)
    if token:
        await delete_session(db, token)
        await db.commit()
    set_session_cookie(response, None)


@router.get("/me", response_model=SessionUserOut)
async def me(request: Request):
    return _session_user(current_user(request))


@router.post("/password", status_code=204)
async def change_password(body: PasswordChangeIn, request: Request, db: AsyncSession = Depends(get_db)):
    from .account_links import lock_accounts, revoke_links
    await lock_accounts(db)
    user = current_user(request)
    db_user = (await db.execute(select(User).where(User.id == user.id))).scalar_one()
    if not verify_password(body.current_password, db_user.password_hash):
        raise HTTPException(status_code=401, detail="Current password incorrect")
    db_user.password_hash = hash_password(body.new_password)
    await revoke_links(db, user_id=db_user.id, purpose="reset")
    # Keep this session, kill any others.
    await delete_user_sessions(db, db_user.id, keep_token=request.cookies.get(COOKIE_NAME))
    await db.commit()


def normalize_us_phone(raw: str) -> str:
    """Return E.164 (+1XXXXXXXXXX) for a US/Canada number, else raise 400."""
    digits = "".join(ch for ch in raw if ch.isdigit())
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) != 10 or digits[0] in "01" or digits[3] in "01":
        raise HTTPException(status_code=400, detail="Enter a valid 10-digit US mobile number")
    return "+1" + digits


def _sms_out(c: UserSmsConsent | None) -> SmsConsentOut:
    if c is None:
        return SmsConsentOut()
    return SmsConsentOut(phone=c.phone, opted_in=c.opted_in, consented_at=c.consented_at,
                         opted_out_at=c.opted_out_at)


@router.get("/sms", response_model=SmsConsentOut)
async def get_sms_consent(request: Request, db: AsyncSession = Depends(get_db)):
    user = current_user(request)
    return _sms_out(await db.get(UserSmsConsent, user.id))


@router.put("/sms", response_model=SmsConsentOut)
async def set_sms_consent(body: SmsConsentIn, request: Request, db: AsyncSession = Depends(get_db)):
    """The signed-in user opts in or out of SMS. Opt-in stores the exact consent wording, time and IP."""
    user = current_user(request)
    phone = normalize_us_phone(body.phone)
    now = datetime.utcnow()
    c = await db.get(UserSmsConsent, user.id)
    if c is None:
        c = UserSmsConsent(user_id=user.id, phone=phone)
        db.add(c)
    if body.opted_in and (not c.opted_in or c.phone != phone):
        c.consent_text = SMS_CONSENT_TEXT
        c.consented_at = now
        c.consent_ip = request.client.host if request.client else None
        c.opted_out_at = None
    elif not body.opted_in and c.opted_in:
        c.opted_out_at = now
    c.phone = phone
    c.opted_in = body.opted_in
    c.updated_at = now
    await db.commit()
    return _sms_out(c)
