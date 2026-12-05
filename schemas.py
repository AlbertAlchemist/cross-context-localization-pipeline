"""FastAPI 服务使用的 Pydantic 请求和响应 schemas。

Pydantic request and response schemas for the FastAPI service.
"""

from __future__ import annotations

from typing import Dict, List, Optional

from pydantic import BaseModel, Field


class GlossaryItem(BaseModel):
    source: str = Field(..., min_length=1)
    target: str = Field(..., min_length=1)


class PipelineRunRequest(BaseModel):
    input_path: str = Field(
        ...,
        description=(
            "服务端本地文件或文件夹路径。普通网页用户请使用首页上传文件。"
            " Server-side local file or folder path. Browser users should upload from the home page."
        ),
    )
    target_locale: str = Field(default="ja-JP")
    chunk_size: int = Field(default=3200, ge=200, le=50000)
    chunk_overlap: int = Field(default=350, ge=0, le=10000)
    max_retries: int = Field(default=2, ge=0, le=10)
    glossary: Dict[str, str] = Field(default_factory=dict)
    return_chunks: bool = Field(
        default=False,
        description=(
            "是否在 API 响应中返回每个 chunk 的文本，便于调试。"
            " Return per-chunk text in the API response. Useful for debugging."
        ),
    )
    write_output: bool = Field(default=True)


class ChunkResultSchema(BaseModel):
    chunk_id: str
    index: int
    status: str
    attempts: int
    rollback_count: int
    text: str = ""
    verification_errors: List[str] = Field(default_factory=list)


class PipelineRunResponse(BaseModel):
    document_id: str
    input_path: str
    target_locale: str
    success: bool
    output_text: str
    output_path: Optional[str] = None
    chunks: List[ChunkResultSchema] = Field(default_factory=list)
    metrics: Dict[str, object] = Field(default_factory=dict)
    glossary_issues: List[str] = Field(default_factory=list)
    errors: List[str] = Field(default_factory=list)
    final_review: str = ""


class HealthResponse(BaseModel):
    status: str
    service: str


class ConfigResponse(BaseModel):
    provider_name: str
    base_url: str
    model: str
    api_key_env: str
    masked_api_key: str
    target_locale: str
    chunk_size: int
    chunk_overlap: int
    max_retries: int
    upload_dir: str
