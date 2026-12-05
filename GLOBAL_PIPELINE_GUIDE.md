# 跨上下文本地化与校对流水线指南

本项目是一个本地 FastAPI 服务，也是一个面向长文档处理的 agentic workflow harness。它会把长文档拆成 chunks，通过多个 mocked agents 逐段处理，并用共享的黑板状态维护跨 chunk 的术语一致性、重试历史和 rollback 记录。

> 说明：下面先给出中文版说明，原英文版保留在后面，便于双语阅读和后续维护。

## 系统做什么

流水线可以读取 Markdown、JSON、普通文本类文件、包含受支持文件的文件夹，以及安装 `pypdf` 后可读取的 PDF 文件。系统会把长内容拆分成 chunks，把每个 chunk 交给 mocked agents 处理，在共享 blackboard 中记录决策，验证术语表一致性，在失败时 rollback 并根据 verifier 反馈重试，最后把本地化结果写入输出文件。

实际网站上传文件时，应打开首页 `/` 使用上传表单。`POST /pipeline/run-default` 只作为内部开发验证入口保留，并且不会出现在最终网页或 Swagger 接口列表中。

## 主要文件

- `hello_agent.py`：mocked `hello_agent` 框架和 provider 抽象边界。
- `config.py`：运行时配置、默认输入查找、默认术语表和 provider 设置。
- `state.py`：Blackboard state、chunk state、术语条目、快照、rollback 和术语记忆。
- `agents.py`：本地化 agent、校对 agent、术语验证 agent、修复 agent 和文档级审阅 agent。
- `harness.py`：端到端编排，包括读取、chunking、处理、验证、重试和写出。
- `schemas.py`：Pydantic 请求与响应模型。
- `api.py`：FastAPI 应用，包含健康检查、配置查询和流水线执行端点。
- `.env`：本地私有配置文件，保存 provider、base URL、API key 环境变量名、模型和 pipeline 默认参数。
- `.env.example`：可提交的配置模板，不包含真实 key。
- `main.py`：Uvicorn 启动入口。
- `tests/`：覆盖 blackboard rollback 和 harness retry 行为的聚焦测试。

## Agent 工作流

1. **Reader** 加载请求的文件或文件夹。JSON 可解析时会被格式化；PDF 通过 `pypdf` 提取文本。
2. **Chunker** 把源文本拆成不重叠 chunks。配置里的 overlap 只作为上一 chunk 的上下文提示使用，不会重复输出源文本。
3. **Chunk Localizer Agent** 使用术语表和 term memory 为当前 chunk 生成本地化草稿。
4. **Proofreader Agent** 对本地化草稿进行规范化和校对。
5. **Glossary Verifier Agent** 检查当前 chunk 中出现的每个源术语是否使用了期望目标术语。
6. **Rollback and Retry** 当验证失败时恢复到尝试前的 blackboard 快照，保存简洁的 retry guidance，然后再次尝试。
7. **Repair Agent** 在常规重试用完后获得最后一次确定性修复机会。
8. **Document Reviewer Agent** 对完成后的整篇文档生成审阅摘要。
9. **Writer** 把最终本地化文本保存到 `outputs/`。

## Blackboard State

`BlackboardState` 是共享记忆对象。它保存：

- Document ID、源路径、目标 locale 和运行指标。
- 规范术语表条目。
- 每个 chunk 的状态、尝试次数、rollback 次数、当前文本、验证错误和审计历史。
- 跨 chunk 的术语记忆，例如 `Use 'ALPHA-TERM' for 'AlphaTerm'.`
- 最终审阅结果和运行级错误。

Rollback 使用 `copy.deepcopy()` 快照实现。每个 chunk 的每次尝试都会先建立 checkpoint。如果 verifier 拒绝候选结果，harness 会恢复 checkpoint，增加 rollback 指标，并把 retry guidance 附加到恢复后的 chunk 上。

## Provider 边界

配置从本地 `.env` 文件读取；`config.py` 不再直接写 API endpoint 或 key。默认 provider 是确定性离线 mock：

```env
AGENT_PROVIDER=mock
```

真实 provider 适配器兼容 OpenAI Chat Completions 风格接口，默认端点是：

```env
LLM_BASE_URL=https://api.asxs.top/v1
LLM_API_KEY_ENV=ASXS_API_KEY
ASXS_API_KEY=
```

要调用真实接口时，在 `.env` 中改成：

```env
AGENT_PROVIDER=asxs
ASXS_API_KEY=your-key
```

该适配器会请求 `/chat/completions`。因此后续可以通过在 `hello_agent.build_provider()` 后面新增 provider 类，切换到 OpenAI、Anthropic 兼容网关、本地模型服务或其他 LLM provider。

## 本地运行

在 Python 3.11+ 环境中安装依赖：

```powershell
python -m pip install fastapi uvicorn pydantic pytest pypdf
```

启动服务：

```powershell
python main.py
```

打开：

```text
http://127.0.0.1:8000/
```

常用端点：

- `GET /health`
- `GET /config`
- `POST /pipeline/run`
- `POST /pipeline/upload`

通过网页上传文件：

1. 打开 `http://127.0.0.1:8000/`
2. 选择本地文件
3. 填写目标语言和术语表 JSON
4. 点击 `开始处理`
5. 在结果页预览输出或下载完整结果

`/pipeline/run` 适合服务端已经知道文件路径的场景，示例请求：

```json
{
  "input_path": "G:\\path\\to\\document.pdf",
  "target_locale": "ja-JP",
  "chunk_size": 3200,
  "chunk_overlap": 350,
  "max_retries": 2,
  "glossary": {
    "NAIST": "NAIST",
    "student": "student"
  },
  "return_chunks": false,
  "write_output": true
}
```

## 运行测试

```powershell
python -m pytest
```

测试覆盖 blackboard 的 snapshot/restore 行为，以及一次 verifier 失败后触发 rollback 和 retry，最终成功提交的流程。

## 扩展点

- 在 `harness.read_input()` 中添加更丰富的文件读取器。
- 在 `hello_agent.py` 中替换或扩展 provider。
- 在 `GlossaryVerifierAgent` 旁边增加风格、格式或 JSON schema verifier。
- 如果运行需要在进程重启后恢复，可以把 `BlackboardState` 持久化到数据库。
- 在 `api.py` 中为超大文档添加后台任务执行机制。

---

# Cross-Context Localization & Proofreading Pipeline Guide

This project is a local FastAPI service and agentic workflow harness for processing long documents in chunks while preserving cross-chunk terminology decisions.

## What It Builds

The pipeline reads Markdown, JSON, text-like files, folders of supported files, and PDF files when `pypdf` is installed. It splits long content into chunks, sends each chunk through mocked agents, records decisions in a shared blackboard, verifies glossary consistency, rolls back failed attempts, retries with verifier feedback, and writes a localized output file.

For website-style file uploads, open the home page at `/` and use the upload form. `POST /pipeline/run-default` is kept only as an internal development check and is hidden from the final web UI and Swagger endpoint list.

## Main Files

- `hello_agent.py`: Mocked `hello_agent` framework and provider boundary.
- `config.py`: Runtime configuration, default input lookup, glossary defaults, and provider settings.
- `state.py`: Blackboard state, chunk state, glossary entries, snapshots, rollback, and terminology memory.
- `agents.py`: Localizer, proofreader, glossary verifier, repair agent, and document reviewer.
- `harness.py`: End-to-end orchestration for reading, chunking, processing, verifying, retrying, and writing output.
- `schemas.py`: Pydantic request and response models.
- `api.py`: FastAPI application with health, config, and pipeline endpoints.
- `.env`: Local private configuration for provider, base URL, API key environment name, model, and pipeline defaults.
- `.env.example`: Commit-safe configuration template without a real key.
- `main.py`: Uvicorn entry point.
- `tests/`: Focused tests for blackboard rollback and harness retry behavior.

## Agent Workflow

1. **Reader** loads the requested file or folder. JSON is pretty-printed when parseable. PDF extraction uses `pypdf`.
2. **Chunker** splits the source into non-overlapping chunks. The configured overlap is used as previous-context prompt memory, not duplicated source.
3. **Chunk Localizer Agent** creates a localized draft for the chunk using the glossary and term memory.
4. **Proofreader Agent** normalizes and proofreads the localized draft.
5. **Glossary Verifier Agent** checks that every source term appearing in the chunk uses the expected target term.
6. **Rollback and Retry** restores the blackboard to the pre-attempt snapshot when verification fails, stores concise retry guidance, and tries again.
7. **Repair Agent** gets a final deterministic repair chance after all normal retries are exhausted.
8. **Document Reviewer Agent** summarizes the completed run.
9. **Writer** saves the final localized text under `outputs/`.

## Blackboard State

`BlackboardState` is the shared memory object. It stores:

- Document ID, source path, target locale, and run metrics.
- Canonical glossary entries.
- Per-chunk status, attempts, rollback count, current text, verifier errors, and audit history.
- Cross-chunk term memory such as `Use 'ALPHA-TERM' for 'AlphaTerm'.`
- Final review and run-level errors.

Rollback is implemented with `copy.deepcopy()` snapshots. Each chunk attempt starts with a checkpoint. If the verifier rejects the candidate, the harness restores the checkpoint, increments rollback metrics, and attaches retry guidance to the restored chunk.

## Provider Boundary

Configuration is loaded from the local `.env` file; `config.py` no longer hard-codes API endpoints or keys. The default provider is deterministic and offline:

```env
AGENT_PROVIDER=mock
```

The live provider adapter is OpenAI-compatible and defaults to:

```env
LLM_BASE_URL=https://api.asxs.top/v1
LLM_API_KEY_ENV=ASXS_API_KEY
ASXS_API_KEY=
```

To use the live provider, edit `.env`:

```env
AGENT_PROVIDER=asxs
ASXS_API_KEY=your-key
```

The adapter posts to `/chat/completions`, so it can later be replaced by OpenAI, Anthropic-compatible gateways, local model servers, or another LLM provider by adding a new provider class behind `hello_agent.build_provider()`.

## Running Locally

Install dependencies into a Python 3.11+ environment:

```powershell
python -m pip install fastapi uvicorn pydantic pytest pypdf
```

Start the service:

```powershell
python main.py
```

Open:

```text
http://127.0.0.1:8000/
```

Useful endpoints:

- `GET /health`
- `GET /config`
- `POST /pipeline/run`
- `POST /pipeline/upload`

To upload a file in the web UI:

1. Open `http://127.0.0.1:8000/`
2. Choose a local file
3. Set the target locale and glossary JSON
4. Click `开始处理`
5. Preview the result or download the full output file

`/pipeline/run` is useful when the backend already knows the local file path. Example request:

```json
{
  "input_path": "G:\\path\\to\\document.pdf",
  "target_locale": "ja-JP",
  "chunk_size": 3200,
  "chunk_overlap": 350,
  "max_retries": 2,
  "glossary": {
    "NAIST": "NAIST",
    "student": "student"
  },
  "return_chunks": false,
  "write_output": true
}
```

## Running Tests

```powershell
python -m pytest
```

The tests cover blackboard snapshot/restore behavior and a verifier failure that forces rollback and retry before successful commit.

## Extension Points

- Add richer file readers in `harness.read_input()`.
- Replace or extend providers in `hello_agent.py`.
- Add style, formatting, or JSON-schema verifiers beside `GlossaryVerifierAgent`.
- Persist `BlackboardState` to a database if runs need to resume after process restarts.
- Add background task execution in `api.py` for very large documents.
