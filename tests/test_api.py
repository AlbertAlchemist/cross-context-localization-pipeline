import io

from fastapi.testclient import TestClient

from api import app, parse_glossary_json, safe_filename


def test_home_page_is_upload_first_and_hides_demo_file_name():
    client = TestClient(app)

    response = client.get("/")

    assert response.status_code == 200
    assert "选择要处理的文件" in response.text
    assert "naisthandbook" not in response.text.lower()


def test_openapi_hides_default_demo_endpoint():
    client = TestClient(app)

    response = client.get("/openapi.json")
    paths = response.json()["paths"]

    assert "/pipeline/upload" in paths
    assert "/pipeline/run-default" not in paths


def test_upload_helpers_validate_user_input():
    assert safe_filename("../bad name.md") == "bad_name.md"
    assert parse_glossary_json('{"NAIST": "NAIST"}') == {"NAIST": "NAIST"}


def test_health_and_config_endpoints():
    client = TestClient(app)

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok", "service": "localization-pipeline"}

    cfg = client.get("/config")
    assert cfg.status_code == 200
    payload = cfg.json()
    assert "provider_name" in payload
    assert "chunk_size" in payload


def test_pipeline_upload_applies_glossary_and_returns_chunks():
    client = TestClient(app)
    content = b"# NAIST Guide\n\nEvery student conducts research under a supervisor."

    response = client.post(
        "/pipeline/upload",
        files={"file": ("demo.md", io.BytesIO(content), "text/markdown")},
        data={
            "target_locale": "ja-JP",
            "glossary_json": '{"NAIST": "NAIST", "research": "\u7814\u7a76"}',
            "write_output": "false",
            "return_chunks": "true",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["success"] is True
    assert "\u7814\u7a76" in body["output_text"]
    assert len(body["chunks"]) >= 1


def test_pipeline_upload_rejects_invalid_glossary_json():
    client = TestClient(app)

    response = client.post(
        "/pipeline/upload",
        files={"file": ("demo.md", io.BytesIO(b"hello"), "text/markdown")},
        data={"glossary_json": "{not-valid-json"},
    )

    assert response.status_code == 400
