"""Actual PostgreSQL TEMP tables only; production tables are never used."""
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch, AsyncMock, Mock

from fastapi import BackgroundTasks, HTTPException
from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.schema import CreateTable

from app.database import engine
from app.models import User, UserSession, UserEmail, AccountLink, AccountRateLimit
from app.routers import account_links as a
from app import account_mail
from app.auth import create_session, verify_password


class InputTests(unittest.TestCase):
    def test_email_normalization(self):
        self.assertEqual(a.EmailIn(email=" Editor+test@Example.COM ").email,"editor+test@example.com")
        for value in ["bad","a@a..com","a..b@example.com","\na@b.com\nBcc:x@y.com"]:
            with self.assertRaises(ValidationError):a.EmailIn(email=value)

    def test_password_byte_limit_and_username(self):
        with self.assertRaises(ValidationError):a.ResetIn(token="a"*43,password="é"*40)
        with self.assertRaises(ValidationError):a.ResetIn(token="a"*43,password="short")
        self.assertEqual(a.AcceptIn(token="a"*43,password="a"*12,username="Editor_1").username,"editor_1")
        with self.assertRaises(ValidationError):a.AcceptIn(token="a"*43,password="a"*12,username="x/y")


class AccountTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.conn=await engine.connect()
        # Restrict all name resolution to this connection's private temp schema.
        await self.conn.execute(text("SET search_path TO pg_temp"))
        for model in (User,UserSession,UserEmail,AccountLink,AccountRateLimit):
            sql=str(CreateTable(model.__table__).compile(dialect=self.conn.dialect))
            await self.conn.execute(text(sql.replace("CREATE TABLE","CREATE TEMPORARY TABLE",1)))
        await self.conn.commit()
        self.db=AsyncSession(bind=self.conn,expire_on_commit=False)
        self.admin=User(username="testadmin",password_hash="unused",role="admin",disabled=False)
        self.db.add(self.admin);await self.db.commit()
        self.request=SimpleNamespace(client=SimpleNamespace(host="test-ip"),state=SimpleNamespace(user=self.admin))
        self.sent=[]
        async def capture(email,token,purpose):self.sent.append((email,token,purpose))
        self.patches=[
            patch.object(a,"send_link",side_effect=capture),
            patch.object(a,"configured",return_value=True),
            patch.object(a,"lock_accounts",AsyncMock()),
            patch.object(a,"record_audit_bg",Mock()),
        ]
        for p in self.patches:p.start()

    async def asyncTearDown(self):
        for p in self.patches:p.stop()
        await self.db.close()
        # Invalidate rather than return a temp-table connection to a pool.
        await self.conn.invalidate()
        await self.conn.close()
        await engine.dispose()

    async def invite(self,email="editor@example.com",role="viewer"):
        out=await a.invite(a.InviteIn(email=email,role=role),self.request,self.db)
        return out,self.sent[-1][1]

    async def test_invite_accept_single_use_role_and_no_plaintext_storage(self):
        out,token=await self.invite()
        row=await self.db.get(AccountLink,out["id"])
        self.assertEqual(row.token_hash,a.digest(token))
        self.assertNotIn(token,str(out))
        self.assertEqual((await a.inspect_invite(a.TokenIn(token=token),self.request,self.db))["role"],"viewer")
        await a.accept(a.AcceptIn(token=token,username="editor",password="correct-passphrase"),self.request,self.db)
        user=(await self.db.execute(select(User).where(User.username=="editor"))).scalar_one()
        self.assertEqual(user.role,"viewer")
        self.assertTrue(verify_password("correct-passphrase",user.password_hash))
        self.assertEqual((await self.db.get(UserEmail,user.id)).email,"editor@example.com")
        with self.assertRaises(HTTPException) as error:
            await a.accept(a.AcceptIn(token=token,username="other",password="correct-passphrase"),self.request,self.db)
        self.assertEqual(error.exception.status_code,400)

    async def test_resend_rotates_and_revoke_invalidates(self):
        old,token=await self.invite()
        new=await a.resend(old["id"],self.request,self.db)
        with self.assertRaises(HTTPException):await a.usable(self.db,token,"invite")
        newtoken=self.sent[-1][1]
        await a.revoke(new["id"],self.request,self.db)
        with self.assertRaises(HTTPException):await a.usable(self.db,newtoken,"invite")

    async def test_expiry_and_duplicate_username_leave_invite_unconsumed(self):
        out,token=await self.invite()
        with self.assertRaises(HTTPException) as e:
            await a.accept(a.AcceptIn(token=token,username="testadmin",password="correct-passphrase"),self.request,self.db)
        self.assertEqual(e.exception.status_code,409)
        row=await self.db.get(AccountLink,out["id"]);self.assertEqual(row.status,"active")
        row.expires_at=datetime.utcnow()-timedelta(seconds=1);await self.db.commit()
        with self.assertRaises(HTTPException):await a.usable(self.db,token,"invite")

    async def test_mail_failure_never_activates_token_or_creates_user(self):
        with patch.object(a,"send_link",AsyncMock(side_effect=HTTPException(503,"Send failed"))):
            with self.assertRaises(HTTPException):await self.invite()
        rows=(await self.db.execute(select(AccountLink))).scalars().all()
        self.assertEqual([r.status for r in rows],["failed"])
        self.assertEqual(len((await self.db.execute(select(User))).scalars().all()),1)

    async def test_reset_revokes_sessions_and_replay(self):
        self.db.add(UserEmail(user_id=self.admin.id,email="admin@example.com"));await self.db.commit()
        await create_session(self.db,self.admin.id,"existing-session");await self.db.commit()
        await a.issue(self.db,"admin@example.com","reset",user_id=self.admin.id)
        token=self.sent[-1][1]
        await a.reset(a.ResetIn(token=token,password="new-passphrase"),self.request,self.db)
        self.assertTrue(verify_password("new-passphrase",self.admin.password_hash))
        self.assertEqual((await self.db.execute(select(UserSession))).scalars().all(),[])
        with self.assertRaises(HTTPException):
            await a.reset(a.ResetIn(token=token,password="another-password"),self.request,self.db)

    async def test_email_change_invalidates_reset_and_prevents_duplicates(self):
        self.db.add(UserEmail(user_id=self.admin.id,email="admin@example.com"));await self.db.commit()
        await a.issue(self.db,"admin@example.com","reset",user_id=self.admin.id)
        token=self.sent[-1][1]
        await a.set_email(self.admin.id,a.EmailUpdate(email="new@example.com"),self.request,self.db)
        with self.assertRaises(HTTPException):await a.usable(self.db,token,"reset")
        with self.assertRaises(HTTPException) as error:await self.invite("new@example.com")
        self.assertEqual(error.exception.status_code,409)

    async def test_non_admin_and_invalid_role_rejected(self):
        self.admin.role="viewer"
        with self.assertRaises(HTTPException) as e:await self.invite()
        self.assertEqual(e.exception.status_code,403)
        with self.assertRaises(ValidationError):a.InviteIn(email="a@example.com",role="superadmin")

    async def test_forgot_does_not_reveal_account_and_rate_limits(self):
        self.db.add(UserEmail(user_id=self.admin.id,email="admin@example.com"));await self.db.commit()
        for email in ("admin@example.com","unknown@example.com"):
            tasks=BackgroundTasks()
            out=await a.forgot(a.EmailIn(email=email),self.request,tasks,self.db)
            self.assertEqual(out,{"message":a.GENERIC})
            self.assertEqual(len(tasks.tasks),1)
        for _ in range(2):
            await a.forgot(a.EmailIn(email="unknown@example.com"),self.request,BackgroundTasks(),self.db)
        with self.assertRaises(HTTPException) as error:
            await a.forgot(a.EmailIn(email="unknown@example.com"),self.request,BackgroundTasks(),self.db)
        self.assertEqual(error.exception.status_code,429)
        self.assertEqual(self.sent,[])

    async def test_disabled_account_cannot_reset(self):
        self.db.add(UserEmail(user_id=self.admin.id,email="admin@example.com"));await self.db.commit()
        await a.issue(self.db,"admin@example.com","reset",user_id=self.admin.id)
        self.admin.disabled=True;await self.db.commit()
        with self.assertRaises(HTTPException):
            await a.reset(a.ResetIn(token=self.sent[-1][1],password="new-passphrase"),self.request,self.db)

    async def test_http_public_routes_and_admin_permissions(self):
        import httpx
        from fastapi import FastAPI
        from app import auth
        from app.database import get_db
        app=FastAPI()
        app.include_router(a.router,prefix="/api")
        app.middleware("http")(auth.auth_middleware)
        async def db_override(): yield self.db
        app.dependency_overrides[get_db]=db_override
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="https://test") as client:
            with patch.object(a,"send_reset",AsyncMock()):
                r=await client.post("/api/auth/password/forgot",json={"email":"unknown@example.com"})
                self.assertEqual(r.status_code,200)
            r=await client.post("/api/auth/invite/inspect",json={"token":"x"*43})
            self.assertEqual(r.status_code,400)
            r=await client.get("/api/users/invitations")
            self.assertEqual(r.status_code,401)
            self.admin.role="viewer"
            with patch.object(auth,"_resolve_user",AsyncMock(return_value=self.admin)):
                r=await client.get("/api/users/invitations",headers={"Authorization":"Bearer test"})
                self.assertEqual(r.status_code,403)
                self.admin.role="admin"
                r=await client.get("/api/users/invitations",headers={"Authorization":"Bearer test"})
                self.assertEqual(r.status_code,200)


class MailTests(unittest.IsolatedAsyncioTestCase):
    async def test_sendgrid_contract_and_tracking_disabled(self):
        client=AsyncMock();client.post.return_value=SimpleNamespace(status_code=202)
        cm=AsyncMock();cm.__aenter__.return_value=client
        with patch.object(account_mail,"configured",return_value=True),patch.object(account_mail.httpx,"AsyncClient",return_value=cm):
            await account_mail.send_link("editor@example.com","x"*43,"invite")
        payload=client.post.call_args.kwargs["json"]
        self.assertEqual(payload["from"]["email"],"alerts@obedtv.com")
        self.assertIn("https://ai.obtv.io/accept-invite#token=",payload["content"][0]["value"])
        self.assertFalse(payload["tracking_settings"]["click_tracking"]["enable"])

    async def test_provider_errors_are_sanitized(self):
        client=AsyncMock();client.post.return_value=SimpleNamespace(status_code=401)
        cm=AsyncMock();cm.__aenter__.return_value=client
        with patch.object(account_mail,"configured",return_value=True),patch.object(account_mail.httpx,"AsyncClient",return_value=cm):
            with self.assertRaises(HTTPException) as error:
                await account_mail.send_link("editor@example.com","secret-link","reset")
        self.assertNotIn("secret-link",error.exception.detail)


if __name__=="__main__":unittest.main()
