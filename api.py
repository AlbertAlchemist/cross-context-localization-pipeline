"""暴露本地化流水线的 FastAPI 应用。

FastAPI application exposing the localization pipeline.
"""

from __future__ import annotations

import json
import logging
from html import escape
from pathlib import Path
from typing import Dict
from urllib.parse import quote
from uuid import uuid4

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse

from config import SUPPORTED_INPUT_EXTENSIONS, load_config
from harness import LocalizationPipeline, PipelineRunOptions
from schemas import (
    ChunkResultSchema,
    ConfigResponse,
    HealthResponse,
    PipelineRunRequest,
    PipelineRunResponse,
)


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)

app = FastAPI(
    title="跨上下文本地化与校对流水线 / Cross-Context Localization & Proofreading Pipeline",
    version="0.1.0",
    description=(
        "带黑板记忆和术语表验证的本地 agentic workflow harness。"
        " Local agentic workflow harness with blackboard memory and glossary verification."
    ),
    openapi_tags=[
        {
            "name": "系统接口",
            "description": "健康检查与当前配置。Health checks and runtime configuration.",
        },
        {
            "name": "开发 API",
            "description": "面向程序调用的本地化与校对接口。Developer-facing pipeline APIs.",
        },
    ],
)


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def home() -> HTMLResponse:
    """渲染用户使用的上传首页。

    Render the user-facing upload home page.
    """

    return HTMLResponse(render_home_page(load_config()))


@app.get("/health", response_model=HealthResponse, tags=["系统接口"])
def health() -> HealthResponse:
    return HealthResponse(status="ok", service="localization-pipeline")


@app.get("/config", response_model=ConfigResponse, tags=["系统接口"])
def config() -> ConfigResponse:
    settings = load_config()
    return ConfigResponse(
        provider_name=settings.provider.provider_name,
        base_url=settings.provider.base_url,
        model=settings.provider.model,
        api_key_env=settings.provider.api_key_env,
        masked_api_key=settings.provider.masked_api_key,
        target_locale=settings.target_locale,
        chunk_size=settings.chunk_size,
        chunk_overlap=settings.chunk_overlap,
        max_retries=settings.max_retries,
        upload_dir=str(settings.upload_dir),
    )


@app.post("/pipeline/run", response_model=PipelineRunResponse, tags=["开发 API"])
def run_pipeline(request: PipelineRunRequest) -> PipelineRunResponse:
    settings = load_config()
    pipeline = LocalizationPipeline(settings)

    input_path = Path(request.input_path).expanduser()
    try:
        result = pipeline.run(
            PipelineRunOptions(
                input_path=input_path,
                target_locale=request.target_locale,
                chunk_size=request.chunk_size,
                chunk_overlap=request.chunk_overlap,
                max_retries=request.max_retries,
                glossary=request.glossary,
                write_output=request.write_output,
            )
        )
    except Exception as exc:
        logging.exception("Pipeline run failed")
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return to_pipeline_response(result, return_chunks=request.return_chunks)


@app.post("/pipeline/upload", response_model=PipelineRunResponse, tags=["开发 API"])
async def upload_and_run_pipeline(
    file: UploadFile = File(
        ...,
        description=(
            "上传要处理的文件，支持 Markdown、JSON、TXT、PDF 等。"
            " Upload the document to process."
        ),
    ),
    target_locale: str = Form(default="ja-JP"),
    chunk_size: int = Form(default=3200, ge=200, le=50000),
    chunk_overlap: int = Form(default=350, ge=0, le=10000),
    max_retries: int = Form(default=2, ge=0, le=10),
    glossary_json: str = Form(
        default="{}",
        description=(
            "JSON 对象格式的术语表，例如 {\"NAIST\":\"NAIST\"}。"
            " Glossary as a JSON object."
        ),
    ),
    return_chunks: bool = Form(default=False),
    write_output: bool = Form(default=True),
) -> PipelineRunResponse:
    """通过网页上传文件并立即运行流水线。

    Upload a file from the browser and run the pipeline immediately.
    """

    result = await run_uploaded_file(
        file=file,
        target_locale=target_locale,
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        max_retries=max_retries,
        glossary_json=glossary_json,
        write_output=write_output,
    )

    return to_pipeline_response(result, return_chunks=return_chunks)


@app.post("/web/run", response_class=HTMLResponse, include_in_schema=False)
async def run_from_web_form(
    file: UploadFile = File(...),
    target_locale: str = Form(default="ja-JP"),
    chunk_size: int = Form(default=3200),
    chunk_overlap: int = Form(default=350),
    max_retries: int = Form(default=2),
    glossary_json: str = Form(default="{}"),
) -> HTMLResponse:
    """处理首页表单上传，并返回人类可读的结果页。

    Process the home-page upload form and return a human-readable result page.
    """

    settings = load_config()
    try:
        result = await run_uploaded_file(
            file=file,
            target_locale=target_locale,
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
            max_retries=max_retries,
            glossary_json=glossary_json,
            write_output=True,
        )
    except Exception as exc:
        logging.exception("Web pipeline run failed")
        return HTMLResponse(render_home_page(settings, error=str(exc)), status_code=400)

    return HTMLResponse(render_result_page(result))


@app.get("/download/{filename}", include_in_schema=False)
def download_output(filename: str) -> FileResponse:
    """下载输出目录中的结果文件。

    Download a generated result file from the output directory.
    """

    settings = load_config()
    output_dir = settings.output_dir.resolve()
    requested = (output_dir / Path(filename).name).resolve()
    try:
        requested.relative_to(output_dir)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid download path.") from exc
    if not requested.exists() or not requested.is_file():
        raise HTTPException(status_code=404, detail="Output file not found.")
    return FileResponse(
        path=requested,
        filename=requested.name,
        media_type="text/plain; charset=utf-8",
    )


@app.post(
    "/pipeline/run-default",
    response_model=PipelineRunResponse,
    include_in_schema=False,
)
def run_default_pipeline() -> PipelineRunResponse:
    """处理内部开发验证输入的隐藏端点。

    Hidden endpoint for an internal development-check input.
    """

    settings = load_config()
    try:
        result = LocalizationPipeline(settings).run(PipelineRunOptions())
    except Exception as exc:
        logging.exception("Default pipeline run failed")
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return to_pipeline_response(result, return_chunks=False)


async def run_uploaded_file(
    file: UploadFile,
    target_locale: str,
    chunk_size: int,
    chunk_overlap: int,
    max_retries: int,
    glossary_json: str,
    write_output: bool,
):
    """保存上传文件、解析表单配置并运行流水线。

    Save an uploaded file, parse form settings, and run the pipeline.
    """

    if chunk_size < 200 or chunk_size > 50000:
        raise HTTPException(status_code=400, detail="chunk_size must be between 200 and 50000.")
    if chunk_overlap < 0 or chunk_overlap > 10000:
        raise HTTPException(status_code=400, detail="chunk_overlap must be between 0 and 10000.")
    if max_retries < 0 or max_retries > 10:
        raise HTTPException(status_code=400, detail="max_retries must be between 0 and 10.")

    settings = load_config()
    upload_path = await save_upload(file, settings.upload_dir)
    glossary = parse_glossary_json(glossary_json)

    try:
        return LocalizationPipeline(settings).run(
            PipelineRunOptions(
                input_path=upload_path,
                target_locale=target_locale,
                chunk_size=chunk_size,
                chunk_overlap=chunk_overlap,
                max_retries=max_retries,
                glossary=glossary,
                write_output=write_output,
            )
        )
    except Exception as exc:
        logging.exception("Uploaded pipeline run failed")
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def to_pipeline_response(result, return_chunks: bool) -> PipelineRunResponse:
    """将 harness 结果转换为 API 响应模型。

    Convert a harness result into the API response schema.
    """

    chunks = []
    if return_chunks:
        chunks = [
            ChunkResultSchema(
                chunk_id=chunk.chunk_id,
                index=chunk.index,
                status=chunk.status,
                attempts=chunk.attempts,
                rollback_count=chunk.rollback_count,
                text=chunk.text,
                verification_errors=chunk.verification_errors,
            )
            for chunk in result.chunks
        ]

    return PipelineRunResponse(
        document_id=result.document_id,
        input_path=result.input_path,
        target_locale=result.target_locale,
        success=result.success,
        output_text=result.output_text,
        output_path=result.output_path,
        chunks=chunks,
        metrics=result.metrics,
        glossary_issues=result.glossary_issues,
        errors=result.errors,
        final_review=result.final_review,
    )


async def save_upload(file: UploadFile, upload_dir: Path) -> Path:
    """保存上传文件并返回本地路径。

    Save an uploaded file and return its local path.
    """

    original_name = file.filename or "uploaded.txt"
    suffix = Path(original_name).suffix.lower()
    if suffix not in SUPPORTED_INPUT_EXTENSIONS:
        supported = ", ".join(sorted(SUPPORTED_INPUT_EXTENSIONS))
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file extension '{suffix}'. Supported: {supported}",
        )

    upload_dir.mkdir(parents=True, exist_ok=True)
    safe_name = safe_filename(original_name)
    upload_path = upload_dir / f"{uuid4().hex}_{safe_name}"

    with upload_path.open("wb") as output:
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            output.write(chunk)

    return upload_path


def safe_filename(filename: str) -> str:
    """生成适合保存到本地磁盘的安全文件名。

    Build a safe local filename for uploaded files.
    """

    allowed = []
    for char in Path(filename).name:
        if char.isalnum() or char in {".", "-", "_"}:
            allowed.append(char)
        else:
            allowed.append("_")
    safe = "".join(allowed).strip("._")
    return safe or "uploaded.txt"


def parse_glossary_json(raw: str) -> Dict[str, str]:
    """解析上传接口中的 JSON 术语表字段。

    Parse the glossary JSON field used by the upload endpoint.
    """

    text = raw.strip()
    if not text:
        return {}

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid glossary_json: {exc}") from exc

    if not isinstance(parsed, dict):
        raise HTTPException(status_code=400, detail="glossary_json must be a JSON object.")

    glossary: Dict[str, str] = {}
    for key, value in parsed.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise HTTPException(
                status_code=400,
                detail="glossary_json keys and values must all be strings.",
            )
        glossary[key] = value
    return glossary


def render_home_page(settings, error: str = "") -> str:
    """渲染面向最终用户的上传页面。

    Render the user-facing upload page.
    """

    supported = ", ".join(sorted(SUPPORTED_INPUT_EXTENSIONS))
    error_block = ""
    if error:
        error_block = f"""
        <section class="alert" role="alert">
          <strong>处理失败</strong>
          <p>{escape(error)}</p>
        </section>
        """

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>文档本地化与校对</title>
  <style>{page_css()}</style>
</head>
<body>
  <main class="shell">
    <header class="topbar">
      <div>
        <p class="eyebrow">Cross-Context Localization</p>
        <h1>文档本地化与校对</h1>
      </div>
      <a class="ghost-link" href="/docs">开发 API</a>
    </header>

    {error_block}

    <section class="panel">
      <form action="/web/run" method="post" enctype="multipart/form-data">
        <label class="upload-box">
          <span class="upload-title">选择要处理的文件</span>
          <span class="upload-subtitle">支持 {escape(supported)}</span>
          <input type="file" name="file" required>
        </label>

        <div class="grid">
          <label>
            <span>目标语言</span>
            <input name="target_locale" value="{escape(settings.target_locale)}" autocomplete="off">
          </label>
          <label>
            <span>最大重试次数</span>
            <input name="max_retries" type="number" min="0" max="10" value="{settings.max_retries}">
          </label>
        </div>

        <label>
          <span>术语表 JSON</span>
          <textarea name="glossary_json" spellcheck="false" placeholder='{{"source term": "target term"}}'>{{}}</textarea>
        </label>

        <details>
          <summary>高级设置</summary>
          <div class="grid advanced">
            <label>
              <span>Chunk 大小</span>
              <input name="chunk_size" type="number" min="200" max="50000" value="{settings.chunk_size}">
            </label>
            <label>
              <span>上下文窗口</span>
              <input name="chunk_overlap" type="number" min="0" max="10000" value="{settings.chunk_overlap}">
            </label>
          </div>
        </details>

        <button type="submit">开始处理</button>
      </form>
    </section>

    <section class="status-line">
      <span>文件会在本机处理，完成后可直接下载结果。</span>
      <span>开发调试可进入右上角 API 页面。</span>
    </section>
  </main>
</body>
</html>"""


def render_result_page(result) -> str:
    """渲染处理完成后的结果页面。

    Render the result page after a pipeline run.
    """

    output_name = Path(result.output_path).name if result.output_path else ""
    download_block = ""
    if output_name:
        download_href = f"/download/{quote(output_name)}"
        download_block = f'<a class="button secondary" href="{download_href}">下载结果文件</a>'

    preview = result.output_text[:5000]
    if len(result.output_text) > len(preview):
        preview += "\n\n... 预览已截断，请下载完整结果文件。"

    issue_block = ""
    if result.glossary_issues or result.errors:
        items = "".join(
            f"<li>{escape(item)}</li>"
            for item in [*result.glossary_issues, *result.errors]
        )
        issue_block = f"""
        <section class="alert" role="alert">
          <strong>需要检查的问题</strong>
          <ul>{items}</ul>
        </section>
        """

    metrics = result.metrics
    status_text = "处理完成" if result.success else "处理完成，但存在未解决问题"
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{escape(status_text)} - 文档本地化与校对</title>
  <style>{page_css()}</style>
</head>
<body>
  <main class="shell">
    <header class="topbar">
      <div>
        <p class="eyebrow">Pipeline Result</p>
        <h1>{escape(status_text)}</h1>
      </div>
      <a class="ghost-link" href="/">处理新文件</a>
    </header>

    {issue_block}

    <section class="panel summary">
      <div>
        <span class="metric-label">Document ID</span>
        <strong>{escape(result.document_id)}</strong>
      </div>
      <div>
        <span class="metric-label">Chunks</span>
        <strong>{escape(str(metrics.get("chunk_count", len(result.chunks))))}</strong>
      </div>
      <div>
        <span class="metric-label">Characters</span>
        <strong>{escape(str(metrics.get("source_characters", "-")))}</strong>
      </div>
      <div>
        <span class="metric-label">Rollbacks</span>
        <strong>{escape(str(metrics.get("rollback_count", 0)))}</strong>
      </div>
    </section>

    <section class="actions">
      {download_block}
      <a class="button" href="/">继续处理</a>
    </section>

    <section class="panel">
      <h2>结果预览</h2>
      <pre>{escape(preview)}</pre>
    </section>
  </main>
</body>
</html>"""


def page_css() -> str:
    """返回内联 CSS，避免额外前端构建步骤。

    Return inline CSS so the app stays Python-only and build-free.
    """

    return """
:root {
  --bg: #f5f7f9;
  --panel: #ffffff;
  --text: #17202a;
  --muted: #5c6876;
  --line: #d8e0e8;
  --brand: #1f6f9f;
  --brand-dark: #16516f;
  --warn-bg: #fff4e5;
  --warn-line: #f0b35a;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  color: var(--text);
  background: var(--bg);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", sans-serif;
}
.shell {
  width: min(980px, calc(100vw - 32px));
  margin: 32px auto;
}
.topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 24px;
  margin-bottom: 20px;
}
.eyebrow {
  margin: 0 0 6px;
  color: var(--brand);
  font-size: 13px;
  font-weight: 700;
  letter-spacing: 0;
  text-transform: uppercase;
}
h1 {
  margin: 0;
  font-size: 30px;
  line-height: 1.2;
}
h2 {
  margin: 0 0 14px;
  font-size: 18px;
}
.panel {
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 24px;
  box-shadow: 0 8px 26px rgba(23, 32, 42, 0.06);
}
.upload-box {
  display: grid;
  gap: 8px;
  padding: 26px;
  border: 2px dashed #a8bfd1;
  border-radius: 8px;
  background: #f8fbfd;
  cursor: pointer;
}
.upload-title {
  font-size: 18px;
  font-weight: 700;
}
.upload-subtitle,
.metric-label,
.status-line {
  color: var(--muted);
  font-size: 13px;
}
input[type="file"] {
  width: 100%;
  margin-top: 6px;
}
.grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
  margin-top: 18px;
}
label {
  display: grid;
  gap: 7px;
  font-weight: 700;
}
input,
textarea {
  width: 100%;
  border: 1px solid var(--line);
  border-radius: 6px;
  padding: 11px 12px;
  color: var(--text);
  background: #fff;
  font: inherit;
}
textarea {
  min-height: 110px;
  margin-top: 18px;
  resize: vertical;
  font-family: Consolas, "SFMono-Regular", monospace;
  font-size: 14px;
}
details {
  margin-top: 18px;
  border-top: 1px solid var(--line);
  padding-top: 16px;
}
summary {
  cursor: pointer;
  color: var(--brand-dark);
  font-weight: 700;
}
.advanced {
  margin-top: 14px;
}
button,
.button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 44px;
  margin-top: 22px;
  padding: 0 18px;
  border: 0;
  border-radius: 6px;
  color: #fff;
  background: var(--brand);
  font: inherit;
  font-weight: 800;
  text-decoration: none;
  cursor: pointer;
}
button:hover,
.button:hover {
  background: var(--brand-dark);
}
.secondary {
  margin-right: 10px;
  background: #2f4858;
}
.ghost-link {
  color: var(--brand-dark);
  font-weight: 800;
  text-decoration: none;
}
.status-line {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  margin-top: 14px;
}
.summary {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 16px;
}
.summary div {
  display: grid;
  gap: 4px;
}
.summary strong {
  overflow-wrap: anywhere;
}
.actions {
  margin: 16px 0;
}
.alert {
  margin-bottom: 16px;
  border: 1px solid var(--warn-line);
  border-radius: 8px;
  padding: 16px;
  background: var(--warn-bg);
}
.alert p {
  margin: 8px 0 0;
}
pre {
  overflow: auto;
  max-height: 520px;
  margin: 0;
  padding: 16px;
  border: 1px solid var(--line);
  border-radius: 6px;
  background: #0f1720;
  color: #f4f7fb;
  white-space: pre-wrap;
  word-break: break-word;
  font-size: 14px;
  line-height: 1.55;
}
@media (max-width: 720px) {
  .shell { width: min(100vw - 20px, 980px); margin: 20px auto; }
  .topbar { align-items: flex-start; flex-direction: column; }
  .grid, .summary { grid-template-columns: 1fr; }
  .status-line { flex-direction: column; }
}
"""
