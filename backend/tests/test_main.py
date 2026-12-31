import io

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda

import main


def make_pdf(text: str) -> bytes:
    """Builds a one-page PDF containing `text` with only the standard library."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>stream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = io.BytesIO(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(b"%d 0 obj\n" % i + body + b"\nendobj\n")
    xref = out.tell()
    out.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    for off in offsets:
        out.write(b"%010d 00000 n \n" % off)
    out.write(b"trailer << /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref))
    return out.getvalue()


@pytest.fixture
def client(monkeypatch):
    seen = {}

    def fake_llm(prompt_value):
        seen["prompt"] = prompt_value.to_string()
        return AIMessage(content="Missing: Kubernetes")

    monkeypatch.setattr(main, "llm", RunnableLambda(fake_llm))
    test_client = TestClient(main.app)
    test_client.seen = seen
    return test_client


def post(client, pdf: bytes, jd: str = "Python, FastAPI, Kubernetes", content_type="application/pdf"):
    return client.post(
        "/api/analyze-resume",
        files={"resume": ("resume.pdf", pdf, content_type)},
        data={"job_description": jd},
    )


def test_health(client):
    assert client.get("/").status_code == 200


def test_analyzes_a_readable_pdf(client):
    res = post(client, make_pdf("Built FastAPI services in Python"))
    assert res.status_code == 200
    assert res.json() == {"analysis": "Missing: Kubernetes"}
    assert "Built FastAPI services in Python" in client.seen["prompt"]
    assert "Kubernetes" in client.seen["prompt"]


def test_rejects_non_pdf(client):
    assert post(client, b"hello", content_type="text/plain").status_code == 400


def test_unreadable_pdf_is_a_client_error(client):
    assert post(client, b"%PDF-1.4 not really a pdf").status_code == 422


def test_rejects_blank_job_description(client):
    assert post(client, make_pdf("Python"), jd="   ").status_code == 422


def test_rejects_oversized_upload(client, monkeypatch):
    monkeypatch.setattr(main, "MAX_UPLOAD_BYTES", 100)
    assert post(client, make_pdf("Python " * 50)).status_code == 413


def test_model_errors_are_not_echoed(client, monkeypatch):
    def boom(_):
        raise RuntimeError("upstream said: key AIza-secret is invalid")

    monkeypatch.setattr(main, "llm", RunnableLambda(boom))
    res = post(client, make_pdf("Python"))
    assert res.status_code == 502
    assert "AIza" not in res.text
