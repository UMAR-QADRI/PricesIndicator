import asyncio
import inspect
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import update
from sqlalchemy.ext.asyncio import async_sessionmaker

import main
import scraper_registry as registry
from database import engine
from models import OTPChallenge, PasswordResetChallenge
from rate_limit import SlidingWindowLimiter


@pytest.mark.parametrize("name", ["Umar Qadri", "Muhammad Ali", "John Smith", "Mary-Jane",
                                  "O'Connor", "\u674e \u96f7", "Jose\u0301", "\u0639\u0645\u0631"])
def test_names(name):
    assert main.AdminUserUpdateRequest(name=f" {name} ").name == name


@pytest.mark.parametrize("email", ["user@gmail.com", "umar.qadri@gmail.com", "user123@gmail.com",
                                   "user@yahoo.com", "a@123.example.com", "a@3m.com"])
def test_addresses(email):
    assert main.ForgotPasswordRequest(email=email.upper()).email == email


@pytest.mark.parametrize(("model", "payload"), [
    (main.ScraperStatusRequest, {"enabled": "yes"}),
    (main.ScraperStatusRequest, {"cache_days": 0}),
    (main.WishlistCreateRequest, {"title": " ", "product_key": "key"}),
    (main.ScraperSearchRequest, {"keyword": "abc", "scrapers": [" "]}),
    (main.ScraperSearchRequest, {"keyword": "abc", "scrapers": ["mega"], "limit": 0}),
    (main.VerifyOTPRequest, {"challenge_id": "id", "otp": "abcdef"}),
])
def test_invalid_fields(model, payload):
    with pytest.raises(ValidationError):
        model(**payload)


@pytest.mark.asyncio
async def test_identical_searches(monkeypatch):
    calls = []

    async def once(*args):
        calls.append(args)
        await asyncio.sleep(0)
        return {"results": {"mega": []}}

    monkeypatch.setattr(registry, "_search_once", once)
    first, second = await asyncio.gather(*(registry.search_scrapers("tea", ["mega"]) for _ in range(2)))
    assert len(calls) == 1
    assert first["results"] is not second["results"]
    await registry.search_scrapers("tea", ["mega"])
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_auth_transaction(monkeypatch):
    await engine.dispose()
    async with engine.connect() as connection:
        transaction = await connection.begin()
        factory = async_sessionmaker(connection, expire_on_commit=False,
                                    join_transaction_mode="create_savepoint")

        async def session():
            async with factory() as db:
                yield db

        outbox = []

        async def capture(address, code, name):
            outbox.append(code)

        monkeypatch.setitem(main.app.dependency_overrides, main.get_db, session)
        monkeypatch.setattr(main, "rate_limiter", SlidingWindowLimiter())
        monkeypatch.setattr(main, "OTP_HMAC_SECRET", uuid.uuid4().hex)
        monkeypatch.setattr(main, "send_otp_email", capture)
        monkeypatch.setattr(main, "send_password_reset_email", capture)
        transport = httpx.ASGITransport(app=main.app)
        try:
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                await auth_flow(client, outbox, connection, monkeypatch)
        finally:
            await transaction.rollback()
    await engine.dispose()


async def auth_flow(client, outbox, connection, monkeypatch):
    email = f"{uuid.uuid4().hex}@example.com"
    signup = {"email": email, "name": " Mary-Jane ", "password": "Password123!"}
    for name in ("123456", "98765", "123 Umar", "", " ", "A3", "<b>"):
        assert (await client.post("/auth/signup", json={**signup, "name": name})).status_code == 422
    for bad in ("abc@1212gmail.com", "abc@gmail", "abc@@gmail.com", "abc gmail@gmail.com",
                "@gmail.com", "abc@gmail..com", "a@-bad.com", "a@b.123", "a@b.c", "a@x.c1a", "a@gmail.com "):
        assert (await client.post("/auth/signup", json={**signup, "email": bad})).status_code == 422
        assert (await client.post("/auth/forgot-password", json={"email": bad})).status_code == 422
    assert (await client.post("/auth/signup", json={**signup, "password": "weakweak"})).status_code == 400
    assert not outbox
    assert (await client.get("/api/wishlist")).status_code == 401
    past = datetime.now(timezone.utc) - timedelta(minutes=1)
    response = await client.post("/auth/signup", json=signup)
    assert response.status_code == 201
    challenge = response.json()["challenge_id"]
    if main.OTP_RESEND_COOLDOWN_SECONDS > 0:
        response = await client.post("/auth/resend-otp", json={"challenge_id": challenge})
        assert response.status_code == 429
    await connection.execute(update(OTPChallenge).where(
        OTPChallenge.challenge_id == challenge).values(
            created_at=past - timedelta(seconds=main.OTP_RESEND_COOLDOWN_SECONDS)))
    original = challenge
    sent = len(outbox)
    response = await client.post("/auth/resend-otp", json={"challenge_id": original})
    assert response.status_code == 200
    challenge = response.json()["challenge_id"]
    assert challenge != original and len(outbox) == sent + 1
    assert (await client.post("/auth/verify-otp", json={
        "challenge_id": original, "otp": outbox[-2]})).status_code == 400
    await connection.execute(update(OTPChallenge).where(
        OTPChallenge.challenge_id == challenge).values(expires_at=past))
    verify = {"challenge_id": challenge, "otp": outbox[-1]}
    assert (await client.post("/auth/verify-otp", json=verify)).status_code == 400
    response = await client.post("/auth/signup", json=signup)
    challenge = response.json()["challenge_id"]
    verify = {"challenge_id": challenge, "otp": outbox[-1]}
    wrong = str((int(outbox[-1]) + 1) % 1000000).zfill(6)
    assert (await client.post("/auth/verify-otp", json={**verify, "otp": wrong})).status_code == 400
    for attempt in range(2, 6):
        failed = await client.post("/auth/verify-otp", json={**verify, "otp": wrong})
        assert failed.status_code == (429 if attempt == 5 else 400)
    assert (await client.post("/auth/verify-otp", json=verify)).status_code in (400, 429)
    response = await client.post("/auth/signup", json=signup)
    verify = {"challenge_id": response.json()["challenge_id"], "otp": outbox[-1]}
    assert (await client.post("/auth/verify-otp", json=verify)).status_code == 200
    assert (await client.post("/auth/signup", json=signup)).status_code == 200
    assert len(outbox) == 4
    login = {"email": email, "password": signup["password"]}
    assert (await client.post("/auth/login", json={**login, "password": "wrong"})).status_code == 401
    token = (await client.post("/auth/login", json=login)).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert (await client.get("/auth/me", headers=headers)).status_code == 200
    assert (await client.get("/admin/check", headers=headers)).status_code == 403
    item = {"title": "Test", "product_key": uuid.uuid4().hex}
    added = await client.post("/api/wishlist", json=item, headers=headers)
    assert added.status_code == 201
    assert (await client.delete("/api/wishlist/" + str(added.json()["id"]), headers=headers)).status_code == 204
    for expired in (True, False):
        response = await client.post("/auth/forgot-password", json={"email": email})
        challenge = response.json()["challenge_id"]
        response = await client.post("/auth/verify-password-reset-otp",
                                     json={"challenge_id": challenge, "otp": outbox[-1]})
        payload = {"reset_token": response.json()["reset_token"], "password": "Changed123!"}
        if expired:
            await connection.execute(update(PasswordResetChallenge).where(
                PasswordResetChallenge.challenge_id == challenge).values(reset_token_expires_at=past))
        response = await client.post("/auth/reset-password", json=payload)
        assert response.status_code == (400 if expired else 200)
    assert (await client.post("/auth/reset-password", json=payload)).status_code == 400
    assert (await client.post("/auth/login", json=login)).status_code == 401
    monkeypatch.setattr(main, "GOOGLE_CLIENT_ID", "test-client")

    def verified(*args):
        return {"email": email, "sub": uuid.uuid4().hex, "email_verified": True, "name": "Mary"}

    monkeypatch.setattr(main.id_token, "verify_oauth2_token", verified)
    assert (await client.post("/auth/google", json={"id_token": "test"})).status_code == 200
    monkeypatch.setattr(main, "JWT_EXPIRE_MINUTES", -1)
    login["password"] = payload["password"]
    token = (await client.post("/auth/login", json=login)).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert (await client.get("/auth/me", headers=headers)).status_code == 401


@pytest.mark.asyncio
@pytest.mark.parametrize("source", [
    "alfatah", "chasevalue", "daraz", "dwatson", "mega", "metro", "naheed",
    "priceoye", "shopive", "shopon", "telex",
])
async def test_registered_entrypoint(source):
    registry.initialize_registry()
    scraper = registry._loaded[source]
    args, kwargs = registry._build_call_args(scraper, " ", 1)
    try:
        result = scraper.callable(*args, **kwargs)
        if inspect.isawaitable(result):
            result = await result
    except main.HTTPException as error:
        assert error.status_code == 400
    else:
        assert source == "alfatah" and result["products"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["alfatah", "chasevalue", "dwatson", "shopive"])
async def test_first_page_satisfies_limit(source, monkeypatch):
    registry.initialize_registry()
    module = registry._loaded[source].module
    cards = [{"url": url, "title": "tea"} for url in ("a", "a", "b", "c")]

    async def fetch(keyword, number, allow_render):
        assert number == 1
        return object(), cards

    monkeypatch.setattr(module, "fetch_search_items", fetch)
    assert await module.scrape_search_pages("tea", 2) == [cards[0], cards[2]]


@pytest.mark.asyncio
async def test_batch_recovery(monkeypatch):
    import product_repository as repository

    calls = []

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    async def write(session, rows):
        calls.append(len(rows))
        if any(row["identity_key"] == "bad" for row in rows):
            raise ValueError("invalid row")
        return len(rows)

    async def verified(key):
        return key == "good"

    monkeypatch.setattr(repository, "AsyncSessionLocal", Session)
    monkeypatch.setattr(repository, "upsert_products", write)
    monkeypatch.setattr(repository, "_verify_product_saved", verified)
    result = await repository.save_normalized_products(
        [{"identity_key": key, "product_name": key} for key in ["bad", "good"]]
    )
    assert calls == [2, 1, 1]
    assert result["identities"] == ["good"]
    assert len(result["failed"]) == 1
    assert "invalid row" not in result["failed"][0]["error"]
