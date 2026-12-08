#!/usr/bin/env python3
"""把 ELF 存进本站 library 目录。

目录条目来自 http://45.56.67.85/payloads/payloads/<文件名>。
带 GitHub 发行版的条目（panplay）向 api.github.com 查 latest，再从
github.com 的 release 下载。加速策略见 scripts/github_fetch.py（psx.local.env）。
页面和 elfldr 都不访问这些站点：elfldr 只拿本站 /payloads/library/ 下的副本。
kstuff.elf / ftpsrv.elf / panplay.elf 这三个保存名要和 src/elfplan.js 一致。
"""

import argparse
import json
import os
import re
import secrets
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlsplit

import github_fetch

CATALOG_ELF_ROOT = "http://45.56.67.85/payloads/payloads/"
MAX_BYTES = 32 * 1024 * 1024
NAME = re.compile(r"^[A-Za-z0-9._-]+\.(elf|bin)$")
REPO_NAME = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")
TAG_NAME = re.compile(r"^[A-Za-z0-9._-]+$")
RESERVED = {
    "elfldr-ps5-1360.elf",
    "kexp_2026_05_25.bin",
    "payload_map.js",
}
PINNED = {"kstuff.elf", "ftpsrv.elf", "panplay.elf"}
# 内置 ELF 的文件名。发行版附件与这些同名时（如 kstuff-ng 发布的 kstuff.elf），
# 允许换个名字存进 library，避免被前端误当成内置条目。
BUILTIN_FILES = {"kstuff.elf", "ftpsrv.elf", "panplay.elf", "ps5-dualsense-deadzone.elf"}


def _local_target(remote_name, save_name, library_dir=None):
    remote_name = str(remote_name or "")
    if not NAME.fullmatch(remote_name) or remote_name in RESERVED:
        raise ValueError("非法 payload 文件名")
    local_name = remote_name if not save_name else str(save_name)
    if not NAME.fullmatch(local_name) or local_name in RESERVED:
        raise ValueError("非法 payload 文件名")
    if local_name != remote_name and local_name not in PINNED:
        if remote_name in BUILTIN_FILES:
            pass  # 内置同名附件换名保存，避免覆盖内置条目
        else:
            # 发行版附件名带版本号（如 kstuff-ng-1.3.0.elf），更新时要求写回 library
            # 里已有的旧文件名（kstuff-ng-1.2.3.elf）：只允许覆盖已存在的本站文件。
            if library_dir is None:
                raise ValueError("非法 payload 文件名")
            existing = os.path.join(os.path.realpath(library_dir), local_name)
            if not os.path.isfile(existing):
                raise ValueError("非法 payload 文件名")
    return local_name


def _library_file(library_dir, local_name):
    library_real = os.path.realpath(library_dir)
    os.makedirs(library_real, exist_ok=True)
    final = os.path.join(library_real, local_name)
    if os.path.dirname(os.path.realpath(final)) != library_real or os.path.islink(final):
        raise ValueError("非法 payload 文件名")
    return library_real, final


def _store_response(library_dir, remote_name, save_name, refresh, open_response):
    local_name = _local_target(remote_name, save_name, library_dir)
    library_real, final = _library_file(library_dir, local_name)
    if os.path.isfile(final) and not refresh:
        return local_name, os.path.getsize(final)
    fd, part = tempfile.mkstemp(prefix="." + local_name + ".", suffix=".part", dir=library_real)
    try:
        with os.fdopen(fd, "wb") as out:
            with open_response() as resp:
                if getattr(resp, "status", 200) != 200:
                    raise OSError("下载失败")
                total = 0
                while True:
                    chunk = resp.read(64 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_BYTES:
                        raise OSError("文件过大")
                    out.write(chunk)
        if total < 4:
            raise OSError("文件过小")
        with open(part, "rb") as fh:
            magic = fh.read(4)
        if local_name.lower().endswith(".elf") and magic != b"\x7fELF":
            raise OSError("不是 ELF")
        os.replace(part, final)
    except Exception:
        try:
            os.remove(part)
        except OSError:
            pass
        raise
    return local_name, os.path.getsize(final)


def save_catalog_payload(library_dir, remote_name, save_name=None, refresh=False):
    url = CATALOG_ELF_ROOT + quote(str(remote_name or ""))

    def open_response():
        req = urllib.request.Request(url, headers={"User-Agent": "psx-payload", "Accept": "*/*"})
        return urllib.request.urlopen(req, timeout=60)

    return _store_response(library_dir, remote_name, save_name, refresh, open_response)


def latest_release(repo, tag=""):
    repo = str(repo or "")
    if not REPO_NAME.fullmatch(repo):
        raise ValueError("非法仓库")
    tag = str(tag or "").strip()
    if tag and not TAG_NAME.fullmatch(tag):
        raise ValueError("没有发行版")
    path = "releases/tags/%s" % quote(tag) if tag else "releases/latest"
    url = "https://api.github.com/repos/%s/%s" % (repo, path)
    with github_fetch.github_open(url, 20, {
        "Accept": "application/vnd.github+json",
        "User-Agent": "psx-payload",
    }) as resp:
        if getattr(resp, "status", 200) != 200:
            raise OSError("无法检查更新")
        raw = resp.read(1024 * 1024)
    data = json.loads(raw.decode("utf-8"))
    tag = str(data.get("tag_name") or "")
    if not TAG_NAME.fullmatch(tag):
        raise OSError("没有发行版")
    assets = []
    for asset in data.get("assets") or []:
        name = str(asset.get("name") or "")
        if NAME.fullmatch(name) and name not in RESERVED:
            assets.append({"name": name, "size": int(asset.get("size") or 0)})
    version = tag[1:] if tag[:1] in ("v", "V") else tag
    return {"tag": tag, "version": version, "assets": assets}


def save_github_release(library_dir, repo, tag, asset, save_name=None, refresh=False):
    repo = str(repo or "")
    tag = str(tag or "")
    if not REPO_NAME.fullmatch(repo) or not TAG_NAME.fullmatch(tag):
        raise ValueError("非法 payload 文件名")
    url = "https://github.com/%s/releases/download/%s/%s" % (repo, quote(tag), quote(str(asset or "")))

    def open_response():
        return github_fetch.github_open(url, 90, {"User-Agent": "psx-payload", "Accept": "*/*"})

    return _store_response(library_dir, asset, save_name, refresh, open_response)


JOB_TTL_SEC = 3600
_MAX_JOBS = 64
_jobs_lock = threading.Lock()
_jobs = {}


def _manifest_path(library_dir):
    return os.path.join(os.path.realpath(library_dir), ".psx-installed.json")


def _read_manifest(library_dir):
    path = _manifest_path(library_dir)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _write_manifest_entry(library_dir, local_name, ver, size):
    local_name = str(local_name or "")
    if not NAME.fullmatch(local_name):
        return
    manifest = _read_manifest(library_dir)
    entry = {"size": int(size)}
    cleaned = str(ver or "").strip()
    if cleaned:
        entry["ver"] = cleaned.lstrip("vV")
    manifest[local_name] = entry
    path = _manifest_path(library_dir)
    library_real = os.path.realpath(library_dir)
    fd, part = tempfile.mkstemp(prefix=".manifest.", suffix=".part", dir=library_real)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(manifest, out, ensure_ascii=False, separators=(",", ":"))
            out.write("\n")
        os.replace(part, path)
    except Exception:
        try:
            os.remove(part)
        except OSError:
            pass


def _parse_fetch_query(qs):
    remote = (qs.get("file") or [""])[0]
    save = (qs.get("save") or [None])[0] or None
    refresh = (qs.get("refresh") or ["0"])[0] in ("1", "true", "yes")
    repo = (qs.get("repo") or [""])[0]
    tag = (qs.get("tag") or [""])[0]
    target_ver = (qs.get("ver") or [""])[0]
    return remote, save, refresh, repo, tag, target_ver


def _validate_fetch_query(library_dir, remote, save, repo, tag):
    """在主线程校验参数，避免后台任务才报错。"""
    _local_target(remote, save or None, library_dir)
    if repo:
        if not REPO_NAME.fullmatch(str(repo or "")) or not TAG_NAME.fullmatch(str(tag or "")):
            raise ValueError("非法 payload 文件名")


def _run_fetch(library_dir, remote, save, refresh, repo, tag, target_ver):
    if repo:
        name, size = save_github_release(library_dir, repo, tag, remote, save, refresh)
    else:
        name, size = save_catalog_payload(library_dir, remote, save, refresh)
    _write_manifest_entry(library_dir, name, target_ver, size)
    return name, size


def _purge_old_jobs(now=None):
    now = now or time.time()
    stale = [jid for jid, row in _jobs.items() if now - row.get("created", now) > JOB_TTL_SEC]
    for jid in stale:
        _jobs.pop(jid, None)


def _job_worker(job_id, library_dir, remote, save, refresh, repo, tag, target_ver):
    with _jobs_lock:
        row = _jobs.get(job_id)
        if not row:
            return
        row["status"] = "running"
    try:
        name, size = _run_fetch(library_dir, remote, save, refresh, repo, tag, target_ver)
        with _jobs_lock:
            row = _jobs.get(job_id)
            if row:
                row["status"] = "done"
                row["file"] = "library/" + name
                row["size"] = size
    except ValueError as error:
        with _jobs_lock:
            row = _jobs.get(job_id)
            if row:
                row["status"] = "error"
                row["error"] = str(error)
    except Exception as error:
        sys.stderr.write("payload job failed: %s\n" % error)
        with _jobs_lock:
            row = _jobs.get(job_id)
            if row:
                row["status"] = "error"
                row["error"] = "无法保存到本站"


def start_payload_fetch_job(library_dir, qs):
    remote, save, refresh, repo, tag, target_ver = _parse_fetch_query(qs)
    _validate_fetch_query(library_dir, remote, save, repo, tag)
    job_id = secrets.token_hex(8)
    with _jobs_lock:
        _purge_old_jobs()
        if len(_jobs) >= _MAX_JOBS:
            raise ValueError("下载任务过多，请稍后再试")
        _jobs[job_id] = {"status": "pending", "created": time.time()}
    threading.Thread(
        target=_job_worker,
        args=(job_id, library_dir, remote, save, refresh, repo, tag, target_ver),
        daemon=True,
    ).start()
    return job_id


def serve_payload_installed(library_dir):
    manifest = _read_manifest(library_dir)
    library_real = os.path.realpath(library_dir)
    files = {}
    for name, meta in manifest.items():
        if not NAME.fullmatch(name) or not isinstance(meta, dict):
            continue
        final = os.path.join(library_real, name)
        if not os.path.isfile(final):
            continue
        size = os.path.getsize(final)
        row = {"size": size}
        ver = str(meta.get("ver") or "").strip()
        if ver:
            row["ver"] = ver.lstrip("vV")
        files[name] = row
    return 200, {"files": files}


def serve_payload_ack(library_dir, save_name, ver):
    save_name = str(save_name or "")
    ver = str(ver or "").strip()
    if not NAME.fullmatch(save_name):
        return 400, {"error": "非法 payload 文件名"}
    if not ver:
        return 400, {"error": "缺少版本号"}
    library_real, final = _library_file(library_dir, save_name)
    if not os.path.isfile(final):
        return 404, {"error": "本站还没有这个文件"}
    size = os.path.getsize(final)
    _write_manifest_entry(library_dir, save_name, ver, size)
    return 200, {"file": "library/" + save_name, "ver": ver.lstrip("vV"), "size": size}


def get_payload_fetch_job(job_id):
    job_id = str(job_id or "")
    if not re.fullmatch(r"[0-9a-f]{16}", job_id):
        return None
    with _jobs_lock:
        row = _jobs.get(job_id)
        return dict(row) if row else None


def serve_payload_fetch(library_dir, qs, async_mode):
    if async_mode:
        try:
            job_id = start_payload_fetch_job(library_dir, qs)
        except ValueError as error:
            return 400, {"error": str(error)}
        return 202, {"job": job_id}
    remote, save, refresh, repo, tag, target_ver = _parse_fetch_query(qs)
    try:
        name, size = _run_fetch(library_dir, remote, save, refresh, repo, tag, target_ver)
    except ValueError as error:
        return 400, {"error": str(error)}
    except Exception as error:
        sys.stderr.write("payload save failed: %s\n" % error)
        return 502, {"error": "无法保存到本站"}
    return 200, {"file": "library/" + name, "size": size}


def serve_payload_job(job_id):
    row = get_payload_fetch_job(job_id)
    if not row:
        return 404, {"error": "未知任务"}
    status = row.get("status")
    if status == "done":
        return 200, {"status": "done", "file": row["file"], "size": row["size"]}
    if status == "error":
        return 502, {"status": "error", "error": row.get("error") or "无法保存到本站"}
    return 200, {"status": status or "pending"}


def serve(bind, library_dir):
    host, sep, port = bind.rpartition(":")
    if not sep or not port.isdigit():
        raise SystemExit("bind 需要 host:port")
    library_dir = os.path.abspath(library_dir)
    os.makedirs(library_dir, exist_ok=True)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urlsplit(self.path)
            qs = parse_qs(parsed.query)
            if parsed.path == "/api/host":
                host_ip = os.environ.get("PSX_HOST_IP", "").strip()
                try:
                    http_port = int(os.environ.get("PSX_HTTP_PORT", "80"))
                except ValueError:
                    http_port = 80
                self._json(200, {"host_ip": host_ip or None, "http_port": http_port})
                return
            if parsed.path == "/api/payload/release":
                try:
                    info = latest_release((qs.get("repo") or [""])[0])
                except ValueError as error:
                    self._json(400, {"error": str(error)})
                    return
                except Exception as error:
                    sys.stderr.write("payload release failed: %s\n" % error)
                    self._json(502, {"error": "无法检查更新"})
                    return
                self._json(200, info)
                return
            if parsed.path == "/api/payload/job":
                code, payload = serve_payload_job((qs.get("id") or [""])[0])
                self._json(code, payload)
                return
            if parsed.path == "/api/payload/installed":
                code, payload = serve_payload_installed(library_dir)
                self._json(code, payload)
                return
            if parsed.path == "/api/payload/ack":
                code, payload = serve_payload_ack(
                    library_dir,
                    (qs.get("save") or [""])[0],
                    (qs.get("ver") or [""])[0],
                )
                self._json(code, payload)
                return
            if parsed.path != "/api/payload/fetch":
                self._json(404, {"error": "未知接口"})
                return
            async_mode = (qs.get("async") or ["0"])[0] in ("1", "true", "yes")
            code, payload = serve_payload_fetch(library_dir, qs, async_mode)
            self._json(code, payload)

        def _json(self, code, payload):
            body = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):
            sys.stderr.write("payload-store: " + (fmt % args) + "\n")

    httpd = ThreadingHTTPServer((host, int(port)), Handler)
    sys.stderr.write("payload-store listening on %s root %s\n" % (bind, library_dir))
    httpd.serve_forever()


def self_test():
    import shutil

    original = urllib.request.urlopen
    directory = tempfile.mkdtemp()
    try:
        final = os.path.join(directory, "kstuff.elf")
        with open(final, "wb") as fh:
            fh.write(b"\x7fELF" + b"\0" * 8)

        def boom(*args, **kwargs):
            raise AssertionError("network")

        urllib.request.urlopen = boom
        name, size = save_catalog_payload(directory, "kstuff-lite.elf", "kstuff.elf", False)
        if (name, size) != ("kstuff.elf", 12):
            raise SystemExit("cache miss %s %s" % (name, size))
        bad = [
            ("../x.elf", None),
            ("payload_map.js", None),
            ("elfldr-ps5-1360.elf", None),
            ("kexp_2026_05_25.bin", None),
            ("a/b.elf", None),
            ("etaHEN.elf", "not-pinned.elf"),
            ("etaHEN.elf", "payload_map.js"),
        ]
        for remote, save in bad:
            try:
                save_catalog_payload(directory, remote, save, True)
            except ValueError:
                continue
            raise SystemExit("accepted %s %s" % (remote, save))
        try:
            save_catalog_payload(directory, "kstuff-lite.elf", "kstuff.elf", True)
        except AssertionError:
            pass
        else:
            raise SystemExit("refresh did not download")

        class Body:
            def __init__(self, data):
                self.data = data
                self.status = 200
                self.off = 0

            def read(self, n):
                chunk = self.data[self.off:self.off + n]
                self.off += len(chunk)
                return chunk

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        urllib.request.urlopen = lambda req, timeout=60: Body(b"NOPE" + b"\0" * 16)
        try:
            save_catalog_payload(directory, "kstuff-lite.elf", "kstuff.elf", True)
        except OSError:
            pass
        else:
            raise SystemExit("bad elf accepted")
        with open(final, "rb") as fh:
            if fh.read(4) != b"\x7fELF":
                raise SystemExit("original overwritten")
        if any(name.endswith(".part") for name in os.listdir(directory)):
            raise SystemExit("part file left behind")

        blob = b"\x7fELF" + b"\x01" * 20
        urllib.request.urlopen = lambda req, timeout=60: Body(blob)
        name, size = save_catalog_payload(directory, "kstuff-lite.elf", "kstuff.elf", True)
        if name != "kstuff.elf" or size != len(blob):
            raise SystemExit("refresh write failed")
        with open(final, "rb") as fh:
            if fh.read() != blob:
                raise SystemExit("bytes mismatch")
        name, size = save_catalog_payload(directory, "etaHEN.elf", None, True)
        if name != "etaHEN.elf" or not os.path.isfile(os.path.join(directory, "etaHEN.elf")):
            raise SystemExit("extra save failed")

        previous_open = github_fetch.github_open

        def fake_open(url, timeout, headers):
            if url.endswith("/releases/latest"):
                payload = json.dumps({
                    "tag_name": "v0.17.0",
                    "assets": [{"name": "panplay-v0.17.0-ps5.elf", "size": 24}],
                }).encode("utf-8")
                return Body(payload)
            if url.endswith("/releases/tags/v0.16.0"):
                payload = json.dumps({
                    "tag_name": "v0.16.0",
                    "assets": [{"name": "panplay-v0.16.0-ps5.elf", "size": 12}],
                }).encode("utf-8")
                return Body(payload)
            if "/releases/download/" in url:
                return Body(b"\x7fELF" + b"\x02" * 20)
            raise AssertionError(url)

        github_fetch.github_open = fake_open
        try:
            try:
                latest_release("https://evil.example")
            except ValueError:
                pass
            else:
                raise SystemExit("bad repo accepted")
            info = latest_release("cnwinds/pan-play")
            if info["tag"] != "v0.17.0" or info["version"] != "0.17.0":
                raise SystemExit("release parse failed")
            if info["assets"][0]["name"] != "panplay-v0.17.0-ps5.elf":
                raise SystemExit("asset missing")
            tagged = latest_release("cnwinds/pan-play", "v0.16.0")
            if tagged["tag"] != "v0.16.0" or tagged["assets"][0]["name"] != "panplay-v0.16.0-ps5.elf":
                raise SystemExit("tagged release parse failed")
            name, size = save_github_release(
                directory, "cnwinds/pan-play", "v0.17.0",
                "panplay-v0.17.0-ps5.elf", "panplay.elf", True,
            )
            if name != "panplay.elf" or size != 24:
                raise SystemExit("github save failed")
            with open(os.path.join(directory, "panplay.elf"), "rb") as fh:
                if fh.read(4) != b"\x7fELF":
                    raise SystemExit("github bytes mismatch")

            # 发行版附件名带版本号时，更新要求写回 library 已有的旧文件名。
            old = os.path.join(directory, "kstuff-ng-1.2.3.elf")
            with open(old, "wb") as fh:
                fh.write(b"\x7fELF" + b"\x03" * 8)
            name, size = save_github_release(
                directory, "EchoStretch/kstuff-ng", "v1.3.0",
                "kstuff-ng-1.3.0.elf", "kstuff-ng-1.2.3.elf", True,
            )
            if name != "kstuff-ng-1.2.3.elf" or size != 24:
                raise SystemExit("release update save failed")
            with open(old, "rb") as fh:
                if fh.read(4) != b"\x7fELF":
                    raise SystemExit("release update bytes mismatch")
            try:
                save_github_release(
                    directory, "EchoStretch/kstuff-ng", "v1.3.0",
                    "kstuff-ng-1.3.0.elf", "not-installed.elf", True,
                )
            except ValueError:
                pass
            else:
                raise SystemExit("rename to missing file accepted")

            # 附件与内置 ELF 同名时允许换名保存（kstuff-ng 发布的 kstuff.elf）。
            name, size = save_github_release(
                directory, "EchoStretch/kstuff-ng", "v1.04",
                "kstuff.elf", "kstuff-ng.elf", True,
            )
            if name != "kstuff-ng.elf" or size != 24:
                raise SystemExit("builtin-name alias save failed")
            with open(os.path.join(directory, "kstuff-ng.elf"), "rb") as fh:
                if fh.read(4) != b"\x7fELF":
                    raise SystemExit("builtin-name alias bytes mismatch")
        finally:
            github_open = previous_open

        # github_fetch 候选：发行包镜像（ghfast 优先）→ 代理 → 直连；API 直连优先、不走 ghfast。
        os.environ.pop("GH_PROXY", None)
        os.environ.pop("PSX_HTTP_PROXY", None)
        os.environ.pop("HTTP_PROXY", None)
        os.environ.pop("HTTPS_PROXY", None)
        os.environ.pop("http_proxy", None)
        os.environ.pop("https_proxy", None)
        github_fetch._env_loaded = True  # 忽略 psx.local.env，只看进程环境
        direct = "https://github.com/a/b/releases/download/v1/x.elf"
        plan = github_fetch.fetch_candidates(direct)
        if not plan[0][0].startswith(github_fetch.DEFAULT_RELEASE_MIRRORS[0]) or plan[0][1]:
            raise SystemExit("release mirror should come first")
        if plan[-1] != (direct, False):
            raise SystemExit("direct fallback missing")
        api_plan = github_fetch.fetch_candidates("https://api.github.com/repos/a/b/releases/latest")
        if api_plan[0] != ("https://api.github.com/repos/a/b/releases/latest", False):
            raise SystemExit("api should try direct first")
        if any(c[0].startswith("https://ghfast.top/") for c in api_plan):
            raise SystemExit("api must not use ghfast")
        os.environ["GH_PROXY"] = "https://mirror.example/, https://ghfast.top"
        plan = github_fetch.fetch_candidates(direct)
        if plan[0][0] != "https://mirror.example/" + direct:
            raise SystemExit("GH_PROXY override wrong")
        api_plan = github_fetch.fetch_candidates("https://api.github.com/repos/a/b/releases/latest")
        api_mirror_urls = [c[0] for c in api_plan if "/" not in c[0].replace("https://", "", 1).split("/")[0]]
        if any(u.startswith("https://ghfast.top/") for u in api_mirror_urls):
            raise SystemExit("api must skip ghfast even from GH_PROXY")
        if not any(u.startswith("https://mirror.example/") for u in api_mirror_urls):
            raise SystemExit("api should keep usable env mirrors")
        os.environ.pop("GH_PROXY", None)

        print("payload_store ok")
    finally:
        urllib.request.urlopen = original
        shutil.rmtree(directory)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--bind", default="127.0.0.1:8765")
    parser.add_argument("--root")
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return
    if not args.root:
        parser.error("--root is required")
    serve(args.bind, args.root)


if __name__ == "__main__":
    main()
