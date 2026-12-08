#!/usr/bin/env python3
"""对照 GitHub Release 检查/同步 payloads/ 与 elfplan.js 版本（加速见 psx.local.env）。

  python scripts/sync_payloads.py --check
  python scripts/sync_payloads.py --sync
  python scripts/sync_payloads.py --sync smp websrv
"""

from __future__ import annotations

import argparse
import os
import re

from github_fetch import download_bytes, http_json

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ELFPLAN_PATH = os.path.join(ROOT, "src", "elfplan.js")
PAYLOAD_DIR = os.path.join(ROOT, "payloads")
GITHUB_API = "https://api.github.com"

# id 对应 elfplan.js；asset 为 release 文件名，{tag} 替换 tag_name
SPECS = [
    {
        "id": "kstuff",
        "repo": "EchoStretch/kstuff-lite",
        "file": "kstuff.elf",
        "asset": "kstuff.elf",
    },
    {
        "id": "ftpsrv",
        "repo": "ps5-payload-dev/ftpsrv",
        "file": "ftpsrv.elf",
        "asset": "ftpsrv-ps5.elf",
    },
    {
        "id": "panplay",
        "repo": "cnwinds/pan-play",
        "file": "panplay.elf",
        "asset": "panplay-{tag}-ps5.elf",
    },
    {
        "id": "deadzone",
        "repo": "fvaha/ps5-dualsense-deadzone-13.60",
        "file": "ps5-dualsense-deadzone.elf",
        "asset": "ps5-dualsense-deadzone.elf",
    },
    {
        "id": "smp",
        "repo": "drakmor/ShadowMountPlus",
        "file": "shadowmountplus.elf",
        "asset": "shadowmountplus.elf",
    },
    {
        "id": "websrv",
        "repo": "ps5-payload-dev/websrv",
        "file": "websrv.elf",
        "asset": "websrv-ps5.elf",
    },
]


def latest_release(repo: str) -> dict:
    return http_json(
        f"{GITHUB_API}/repos/{repo}/releases/latest",
        user_agent="psx-sync-payloads",
    )


def normalize_version(tag: str) -> str:
    return tag.lstrip("vV")


def _version_parts(ver: str) -> list:
    out: list = []
    for matched in re.finditer(r"\d+|[a-zA-Z]+", normalize_version(ver)):
        token = matched.group(0)
        out.append(int(token) if token.isdigit() else token.lower())
    return out


def compare_versions(a: str, b: str) -> int:
    pa = _version_parts(a)
    pb = _version_parts(b)
    for i in range(max(len(pa), len(pb))):
        xa = pa[i] if i < len(pa) else None
        xb = pb[i] if i < len(pb) else None
        if xa is None:
            return -1
        if xb is None:
            return 1
        if xa == xb:
            continue
        if isinstance(xa, int) and isinstance(xb, int):
            return -1 if xa < xb else 1
        sa, sb = str(xa), str(xb)
        if sa < sb:
            return -1
        if sa > sb:
            return 1
    return 0


def read_elfplan_entry(entry_id: str) -> tuple[str, int] | None:
    with open(ELFPLAN_PATH, encoding="utf-8") as f:
        text = f.read()
    block = re.search(
        rf'id: "{re.escape(entry_id)}",.*?ver: "([^"]+)".*?size: (\d+)',
        text,
        re.DOTALL,
    )
    if not block:
        return None
    return block.group(1), int(block.group(2))


def patch_elfplan(entry_id: str, version: str, size: int) -> bool:
    with open(ELFPLAN_PATH, encoding="utf-8") as f:
        text = f.read()
    block = re.search(
        rf'(\{{\s*\n\s*id: "{re.escape(entry_id)}",.*?\n\s*\}},)',
        text,
        re.DOTALL,
    )
    if not block:
        return False
    chunk = block.group(1)
    chunk = re.sub(r'(\n\s*ver: ")[^"]+(")', rf"\g<1>{version}\2", chunk, count=1)
    chunk = re.sub(r"(\n\s*size: )\d+(,)", rf"\g<1>{size}\2", chunk, count=1)
    text = text[: block.start(1)] + chunk + text[block.end(1) :]
    with open(ELFPLAN_PATH, "w", encoding="utf-8") as f:
        f.write(text)
    return True


def asset_url(repo: str, tag: str, asset_template: str) -> str:
    name = asset_template.replace("{tag}", tag)
    return f"https://github.com/{repo}/releases/download/{tag}/{name}"


def find_asset(release: dict, asset_name: str) -> dict | None:
    for a in release.get("assets", []):
        if a.get("name") == asset_name:
            return a
    return None


def download(url: str, dest: str) -> int:
    data = download_bytes(url, user_agent="psx-sync-payloads")
    if len(data) < 1024 or data[:4] != b"\x7fELF":
        raise ValueError(f"无效 ELF ({len(data)} B)")
    tmp = dest + ".part"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, dest)
    return len(data)


def inspect_spec(spec: dict) -> dict:
    rel = latest_release(spec["repo"])
    tag = rel["tag_name"]
    asset_name = spec["asset"].replace("{tag}", tag)
    asset = find_asset(rel, asset_name)
    local_path = os.path.join(PAYLOAD_DIR, spec["file"])
    local_size = os.path.getsize(local_path) if os.path.isfile(local_path) else 0
    plan = read_elfplan_entry(spec["id"])
    plan_ver, plan_size = plan if plan else ("?", 0)
    remote_size = asset["size"] if asset else 0
    remote_ver = normalize_version(tag)
    file_ok = asset is not None and local_size == remote_size and local_size > 0
    if plan is None:
        up_to_date = file_ok
    else:
        up_to_date = file_ok and plan_ver == remote_ver and plan_size == remote_size
        if not up_to_date and local_size > 0 and compare_versions(plan_ver, remote_ver) > 0:
            up_to_date = True
    return {
        "id": spec["id"],
        "repo": spec["repo"],
        "tag": tag,
        "asset": asset_name,
        "local_size": local_size,
        "remote_size": remote_size,
        "plan_ver": plan_ver,
        "plan_size": plan_size,
        "up_to_date": up_to_date,
        "url": asset_url(spec["repo"], tag, spec["asset"]) if asset else None,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--sync", action="store_true")
    parser.add_argument("ids", nargs="*", help="只处理指定 id（如 smp websrv）")
    args = parser.parse_args()
    if not args.check and not args.sync:
        parser.error("请指定 --check 或 --sync")

    specs = SPECS
    if args.ids:
        wanted = set(args.ids)
        specs = [s for s in SPECS if s["id"] in wanted]
        missing = wanted - {s["id"] for s in specs}
        if missing:
            raise SystemExit(f"未知 id: {', '.join(sorted(missing))}")

    rows = [inspect_spec(s) for s in specs]
    for row in rows:
        status = "OK" if row["up_to_date"] else "NEED UPDATE"
        print(
            f"[{status}] {row['id']}: plan {row['plan_ver']} ({row['plan_size']} B) "
            f"remote {row['tag']} ({row['remote_size']} B) local {row['local_size']} B"
        )

        if args.sync and not row["up_to_date"]:
            if not row["url"]:
                print(f"  跳过 {row['id']}: 发行版无对应附件")
                continue
            print(f"  下载 {row['url']}")
            dest = os.path.join(PAYLOAD_DIR, next(s["file"] for s in specs if s["id"] == row["id"]))
            size = download(row["url"], dest)
            ver = normalize_version(row["tag"])
            if patch_elfplan(row["id"], ver, size):
                print(f"  已更新 elfplan.js: {row['id']} -> {ver}, {size} B")
            else:
                print(f"  已写入 {dest} ({size} B)，elfplan.js 无对应条目")


if __name__ == "__main__":
    main()