#!/usr/bin/env python3
"""GitHub API / Release 下载：psx.local.env、HTTP 代理（Clash 等）、GH 镜像站。"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_LOCAL_ENV = os.path.join(ROOT, "psx.local.env")
_env_loaded = False

# ghfast.top 大文件快，但不支持 api.github.com（403）；gh-proxy 两者皆可。
DEFAULT_RELEASE_MIRRORS = ("https://ghfast.top/", "https://gh-proxy.com/")
DEFAULT_API_MIRRORS = ("https://gh-proxy.com/",)
API_SKIP_MIRROR_MARKERS = ("ghfast.top",)


def load_local_env() -> None:
    global _env_loaded
    if _env_loaded:
        return
    _env_loaded = True
    if not os.path.isfile(_LOCAL_ENV):
        return
    with open(_LOCAL_ENV, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[7:].strip()
            if "=" not in line:
                continue
            key, _, val = line.partition("=")
            key, val = key.strip(), val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
                val = val[1:-1]
            if key and key not in os.environ:
                os.environ[key] = val


def http_proxy_url() -> str:
    load_local_env()
    for key in ("PSX_HTTP_PROXY", "HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        raw = os.environ.get(key, "").strip()
        if raw:
            return raw
    return ""


def _env_mirror_prefixes() -> list[str]:
    """GH_PROXY 可设一个或多个镜像（逗号分隔），排在内置镜像前面。"""
    load_local_env()
    raw = os.environ.get("GH_PROXY")
    if raw is None:
        return []
    out: list[str] = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        out.append(part if part.endswith("/") else part + "/")
    return out


def gh_proxy_prefix() -> str:
    prefixes = _env_mirror_prefixes()
    return prefixes[0] if prefixes else ""


def _is_github_api(url: str) -> bool:
    return "api.github.com" in url


def _is_release_asset(url: str) -> bool:
    return "/releases/download/" in url


def _usable_mirror(prefix: str, for_api: bool) -> bool:
    if not for_api:
        return True
    lowered = prefix.lower()
    return not any(marker in lowered for marker in API_SKIP_MIRROR_MARKERS)


def _mirror_prefixes(for_api: bool) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    builtins = DEFAULT_API_MIRRORS if for_api else DEFAULT_RELEASE_MIRRORS
    for prefix in _env_mirror_prefixes() + list(builtins):
        if prefix not in seen and _usable_mirror(prefix, for_api):
            seen.add(prefix)
            out.append(prefix)
    return out


def mirror_urls(url: str) -> list[str]:
    """镜像前缀 URL（不含直连原址）。"""
    for_api = _is_github_api(url)
    return [prefix + url for prefix in _mirror_prefixes(for_api)]


def _opener(use_http_proxy: bool):
    if use_http_proxy:
        proxy = http_proxy_url()
        if proxy:
            return urllib.request.build_opener(
                urllib.request.ProxyHandler({"http": proxy, "https": proxy})
            )
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def fetch_candidates(url: str) -> list[tuple[str, bool]]:
    """(请求 URL, 是否走 HTTP 代理) 按优先级排列。"""
    seen: set[tuple[str, bool]] = set()
    out: list[tuple[str, bool]] = []

    def add(candidate: str, use_proxy: bool) -> None:
        key = (candidate, use_proxy)
        if key in seen:
            return
        seen.add(key)
        out.append(key)

    proxy = http_proxy_url()
    mirrors = mirror_urls(url)

    if _is_github_api(url):
        # API：直连 / gh-proxy 快；Clash 反而慢，ghfast 403。
        add(url, False)
        for mirror in mirrors:
            add(mirror, False)
        if proxy:
            add(url, True)
        return out

    if _is_release_asset(url):
        # 发行包：ghfast 最快，其次 Clash，再 gh-proxy。
        for mirror in mirrors:
            add(mirror, False)
        if proxy:
            add(url, True)
        add(url, False)
        return out

    # 其他 GitHub URL：镜像 → 代理 → 直连
    for mirror in mirrors:
        add(mirror, False)
    if proxy:
        add(url, True)
    add(url, False)
    return out


def github_open(url: str, timeout: float, headers: dict):
    """依次尝试镜像、HTTP 代理、原站。单次尝试上限 20s，卡住就换线路。"""
    last: Exception | None = None
    attempt_timeout = min(timeout, 20)
    for candidate, use_proxy in fetch_candidates(url):
        req = urllib.request.Request(candidate, headers=headers)
        try:
            return _opener(use_proxy).open(req, timeout=attempt_timeout)
        except Exception as error:
            last = error
    raise OSError(last)


def http_json(url: str, *, timeout: float = 90, user_agent: str = "psx-github-fetch") -> dict:
    last: Exception | None = None
    for candidate, use_proxy in fetch_candidates(url):
        req = urllib.request.Request(
            candidate,
            headers={"Accept": "application/vnd.github+json", "User-Agent": user_agent},
        )
        try:
            with _opener(use_proxy).open(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, ValueError) as error:
            last = error
    raise urllib.error.URLError(last)  # type: ignore[arg-type]


def download_bytes(url: str, *, timeout: float = 600, user_agent: str = "psx-github-fetch", max_bytes: int | None = None) -> bytes:
    last: Exception | None = None
    for candidate, use_proxy in fetch_candidates(url):
        req = urllib.request.Request(candidate, headers={"User-Agent": user_agent})
        try:
            with _opener(use_proxy).open(req, timeout=timeout) as resp:
                if max_bytes is None:
                    return resp.read()
                data = resp.read(max_bytes + 1)
                if len(data) > max_bytes:
                    raise ValueError(f"payload 超过 {max_bytes} 字节上限")
                return data
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, ValueError) as error:
            last = error
    raise urllib.error.URLError(last)  # type: ignore[arg-type]