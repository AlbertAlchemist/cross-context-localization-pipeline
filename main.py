"""本地 FastAPI 服务的 CLI 入口。

CLI entry point for the local FastAPI service.
"""

from __future__ import annotations

import uvicorn


def main() -> None:
    uvicorn.run("api:app", host="127.0.0.1", port=8000, reload=False)


if __name__ == "__main__":
    main()
