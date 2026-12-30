import base64
from email import policy
from email.parser import BytesParser

import httpx
import pytest

import email_service as mail


@pytest.fixture
def gmail(monkeypatch):
    monkeypatch.setenv("EMAIL_PROVIDER", "gmail_api")
    for key, value in {
        "CLIENT_ID": "test-id",
        "CLIENT_SECRET": "test-secret",
        "REFRESH_TOKEN": "test-refresh",
        "SENDER_EMAIL": "sender@gmail.com",
        "SENDER_NAME": "Prices Indicator",
    }.items():
        monkeypatch.setenv("GMAIL_API_" + key, value)
    monkeypatch.setattr(mail, "_gmail_access_token", lambda settings: "fake-token")
    return mail._gmail_settings()


def decode(raw):
    data = base64.urlsafe_b64decode(raw)
    assert b"\n" not in data.replace(b"\r\n", b"")
    return BytesParser(policy=policy.default).parsebytes(data)


@pytest.mark.asyncio
@pytest.mark.parametrize("reset", [False, True])
async def test_gmail_delivery(monkeypatch, gmail, reset):
    deliveries = []

    async def post(self, url, *, headers, json):
        assert url == mail.GMAIL_SEND_URL
        assert headers["Authorization"] == "Bearer fake-token"
        deliveries.append(decode(json["raw"]))
        return httpx.Response(200, json={"id": "accepted"})

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    send = mail.send_password_reset_email if reset else mail.send_otp_email
    await send("reader@example.org", "001234", "Zo\u00eb <User>")
    assert len(deliveries) == 1
    msg = deliveries[0]
    assert not msg.defects
    for header in (
        "To",
        "From",
        "Reply-To",
        "Subject",
        "Date",
        "Message-ID",
        "MIME-Version",
        "Content-Type",
    ):
        assert len(msg.get_all(header)) == 1
    assert msg["From"].addresses[0].addr_spec == gmail["sender_email"]
    assert msg["From"].addresses[0].display_name == "Prices Indicator"
    assert msg["Reply-To"] == msg["From"]
    assert msg["To"] == "reader@example.org"
    assert msg["Subject"] == (mail.PASSWORD_RESET_SUBJECT if reset else mail.SUBJECT)
    assert msg["Date"].datetime.tzinfo is not None
    assert msg["Message-ID"].endswith("@gmail.com>")
    assert msg["MIME-Version"] == "1.0"
    assert msg.get_content_type() == "multipart/alternative"
    assert [part.get_content_type() for part in msg.iter_parts()] == [
        "text/plain",
        "text/html",
    ]
    plain, html = [part.get_content() for part in msg.iter_parts()]
    assert "Zo\u00eb <User>" in plain
    assert "Zo\u00eb &lt;User&gt;" in html
    for body in (plain, html):
        assert body.count("001234") == 1
        assert "10 min" in body
        assert "not share" in body.lower()
        assert ("reset" if reset else "verify") in body
        assert "http" not in body
        assert "fake-token" not in body


def test_resend_message_id(gmail):
    def build():
        return decode(mail._gmail_raw_message("reader@example.org", "000007", gmail))

    assert build()["Message-ID"] != build()["Message-ID"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "category"),
    [(401, "auth"), (403, "auth"), (400, "sender"), (500, "unknown")],
)
async def test_gmail_rejection(monkeypatch, gmail, status, category):
    async def reject(*args, **kwargs):
        return httpx.Response(status, text="private response")

    monkeypatch.setattr(httpx.AsyncClient, "post", reject)
    with pytest.raises(mail.EmailSendError) as error:
        await mail.send_otp_email("reader@example.org", "001234")
    assert error.value.category == category
    assert "private response" not in str(error.value)
    assert "001234" not in str(error.value)
