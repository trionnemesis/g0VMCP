"""DI 邊界:抽象 async HTTP getter。

正式邏輯絕不直接相依 httpx/web.pcc.gov.tw — fetcher 透過此 Protocol 取得回應,
測試時注入 fake getter(反爬倫理 + 可測性)。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable


@dataclass(frozen=True)
class Resp:
    """最小 HTTP 回應契約。"""

    status_code: int
    text: str
    url: str = ""


@runtime_checkable
class HttpGetter(Protocol):
    async def __call__(self, url: str) -> Resp: ...


def is_safe_relative_path(path: str) -> bool:
    """URL 片段是否可安全接在 _BASE 之後,仍留在 web.pcc.gov.tw(CWE-918)。

    PCC 回應中的 href / 閘門 URL 來自遠端,不可信。`_BASE + path` 的組法下:
      - 不以 "/" 開頭 → "@evil.example/x" 會變成 userinfo,主機被換掉;
        "\\tevil" 之類也會黏進主機名。
      - "//" → 協定相對 URL(或轉址目標)可指向其他主機。
      - "@" → 任何位置的 userinfo 分隔符都可能改寫主機。
    三者皆拒,只接受單純的絕對路徑。
    """
    return path.startswith("/") and "//" not in path and "@" not in path
