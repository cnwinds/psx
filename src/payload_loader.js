// 页面内加载 payload：漏洞链跑通后 elfldr 监听 127.0.0.1:9021。
// 浏览器用同源 fetch 读取 payloads/（走 HTTPS 用户指南页，不触发 elfldr 的 HTTP 客户端），
// 再用 ROP socket 把 ELF 字节流写入 9021。内置文件在 payloads/；目录加入的在 payloads/library/。
// 发送哪些、按什么顺序，全部由 elfplan（幕二的勾选与排序）决定。

import { loadPlan, itemById, itemByFile } from "./elfplan.js";

const AF_INET = 2;
const SOCK_STREAM = 1;
const ELFLDR_PORT = 9021;
const ELF_MAGIC = 0x464c457f;
const MAX_PAYLOAD_BYTES = 32 * 1024 * 1024;
const WRITE_LOG_EVERY = 512 * 1024;

// 开始提权时用刚得到的 chain 探一次 9021。只根据这一次 connect 的结果分叉：
// 连上说明 elfldr 还在，调用方跳过内核；没连上（含套接字失败）就走原来的内核链。
// 不做发送 ELF 时的退避重试，避免第一次提权被空等拖住。
export async function elfldrPortOpen(p, chain) {
  let fd = -1;
  try {
    const addr = p.malloc(0x10, 1);
    for (let i = 0; i < 0x10; i++) p.write1(addr.add32(i), 0);
    p.write1(addr.add32(0x0), 0x10);
    p.write1(addr.add32(0x1), AF_INET);
    p.write2(addr.add32(0x2), ((ELFLDR_PORT & 0xff) << 8) | ((ELFLDR_PORT >> 8) & 0xff));
    p.write4(addr.add32(0x4), (127) | (0 << 8) | (0 << 16) | (1 << 24));

    fd = ((await chain.syscall(SYS_SOCKET, AF_INET, SOCK_STREAM, 0)).low | 0);
    if (fd < 0) return false;
    const connected = ((await chain.syscall(SYS_CONNECT, fd, addr, 0x10)).low | 0);
    return connected === 0;
  } catch (error) {
    return false;
  } finally {
    if (fd >= 0) {
      try { await chain.syscall(SYS_CLOSE, fd); } catch (error) {}
    }
  }
}

const AUTO_STEP_DELAY_MS = 4000;
const GUIDE_HOST = "manuals.playstation.net";

let runtime = null;
let running = false;
let chainRunning = false;
/** elfldr 拉取 ELF 时用局域网 IP，避免 sceHttp 访问 *.playstation.net 绕开 DNS 劫持。 */
let elfFetchHost = null;
let elfFetchPort = 80;

function log(message, type = "log") {
  if (typeof window.writeLog !== "function") return;
  window.writeLog(message, type);
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function setRow(id, state, bytes) {
  if (id && window.setElfRowState) window.setElfRowState(id, state, bytes);
}

function enabledChain() {
  // 幕二当前顺序里的勾选项：[{id, file, name}]
  const plan = loadPlan();
  return plan.order
    .map((id) => itemById(id))
    .filter((item) => item && !plan.off.has(item.id))
    .map((item) => ({ id: item.id, file: item.file, name: item.name }));
}

function isPrivateIpv4(hostname) {
  const m = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(hostname);
  if (!m) return false;
  const a = Number(m[1]);
  const b = Number(m[2]);
  if ([a, b, Number(m[3]), Number(m[4])].some((n) => n > 255)) return false;
  if (a === 10 || a === 127) return true;
  if (a === 192 && b === 168) return true;
  if (a === 172 && b >= 16 && b <= 31) return true;
  return false;
}

// 自签的用户指南站 / 内网 HTTPS 同时在 80 提供同一份文件。
// elfldr 自己下载，用明文 HTTP 避开它不认浏览器已放行的自签证书。
// 公网 HTTPS（如 GitHub Pages）保持原样。
function preferPlainHttp(page) {
  const defaultHttps = page.protocol === "https:" && (page.port === "" || page.port === "443");
  if (!defaultHttps) return false;
  return page.hostname === GUIDE_HOST || isPrivateIpv4(page.hostname);
}

function guideStyleHost(page) {
  return page.hostname === GUIDE_HOST || page.hostname.endsWith(".playstation.net");
}

function httpAuthority(page) {
  if (elfFetchHost && isPrivateIpv4(elfFetchHost)) {
    const port = elfFetchPort || 80;
    return port === 80 ? elfFetchHost : elfFetchHost + ":" + port;
  }
  if (isPrivateIpv4(page.hostname)) {
    const port = page.protocol === "http:" && page.port ? Number(page.port) : 80;
    return port === 80 ? page.hostname : page.hostname + ":" + port;
  }
  if (guideStyleHost(page)) {
    const port = elfFetchPort || 80;
    return port === 80 ? page.hostname : page.hostname + ":" + port;
  }
  return page.host;
}

/** 用户指南域名下先解析本站 LAN IP，再让 elfldr 用 http://IP/payloads/… 下载。 */
export async function primeElfFetchHost(href) {
  if (typeof fetch !== "function") return;
  const page = new URL(href || pageHref());
  if (!preferPlainHttp(page)) return;
  if (isPrivateIpv4(page.hostname)) {
    elfFetchHost = page.hostname;
    if (page.protocol === "http:" && page.port) elfFetchPort = Number(page.port) || 80;
    return;
  }
  if (!guideStyleHost(page)) return;
  try {
    const response = await fetch("/api/host", { cache: "no-store" });
    if (!response.ok) return;
    const data = await response.json();
    if (data.host_ip && isPrivateIpv4(data.host_ip)) elfFetchHost = data.host_ip;
    if (data.http_port) elfFetchPort = Number(data.http_port) || 80;
  } catch (error) {}
}

const PAYLOAD_FILE = /^(?:library\/)?[A-Za-z0-9._-]+\.(elf|bin)$/i;

export function payloadFetchUrl(file, pageHref) {
  const name = String(file || "");
  if (!PAYLOAD_FILE.test(name)) throw new Error("非法 payload 文件名");
  const page = new URL(pageHref);
  if (!page.pathname.endsWith("/") && !/\.html?$/i.test(page.pathname)) page.pathname += "/";
  const same = new URL("payloads/" + name, page);
  same.search = "";
  same.hash = "";
  if (preferPlainHttp(page)) return "http://" + httpAuthority(page) + same.pathname;
  return same.href;
}

export function payloadUrlForItem(item, href) {
  const name = item && item.library ? "library/" + item.file : item.file;
  return payloadFetchUrl(name, href);
}

export function payloadRelativePath(item) {
  const name = item && item.library ? "library/" + item.file : item.file;
  if (!PAYLOAD_FILE.test(name)) throw new Error("非法 payload 文件名");
  return "payloads/" + name;
}

export function elfldrGetRequest(payloadUrl) {
  return "GET /?uri=" + encodeURIComponent(payloadUrl) + " HTTP/1.1\r\n" +
    "Host: 127.0.0.1:" + ELFLDR_PORT + "\r\n" +
    "Connection: close\r\n\r\n";
}

function pageHref() {
  if (typeof location !== "undefined" && location && location.href) return location.href;
  throw new Error("无法确定本站地址");
}

// elfldr 打印"监听中"与套接字真正就绪之间存在竞态（kstuff 是第一个连接，
// 最容易撞上），connect 失败时退避重试而不是直接放弃。
const CONNECT_ATTEMPTS = 4;

async function connectElfldr(addr) {
  const chain = runtime.chain;
  for (let attempt = 1; ; attempt++) {
    const fd = ((await chain.syscall(SYS_SOCKET, AF_INET, SOCK_STREAM, 0)).low | 0);
    if (fd < 0) throw new Error("socket() 失败 (" + fd + ")");
    const connected = (await chain.syscall(SYS_CONNECT, fd, addr, 0x10)).low | 0;
    if (connected === 0) return fd;
    await chain.syscall(SYS_CLOSE, fd);
    if (attempt >= CONNECT_ATTEMPTS)
      throw new Error(
        "connect() 127.0.0.1:" + ELFLDR_PORT + " 失败"
      );
    log("  connect 未就绪，" + (attempt * 1.2).toFixed(1) + " 秒后重试（" + attempt + "/" + CONNECT_ATTEMPTS + "）…");
    await sleep(1200 * attempt);
  }
}

async function loadIntoMemory(relativePath) {
  const response = await fetch(relativePath + "?v=" + Date.now());
  if (!response.ok) throw new Error(relativePath + " 下载失败 HTTP " + response.status);
  const bytes = new Uint8Array(await response.arrayBuffer());
  if (!bytes.length) throw new Error(relativePath + " 为空");
  if (bytes.length > MAX_PAYLOAD_BYTES) throw new Error(relativePath + " 过大");

  const magic = (bytes[0] | (bytes[1] << 8) | (bytes[2] << 16) | (bytes[3] << 24)) >>> 0;
  if (magic !== ELF_MAGIC) throw new Error(relativePath + " 不是有效的 ELF");

  const p = runtime.p;
  const buffer = p.malloc(bytes.length + 0x10, 1);
  if (!buffer.backing || typeof buffer.backing.set !== "function")
    throw new Error("无法分配发送缓冲区");
  buffer.backing.set(bytes);
  if ((p.read4(buffer) >>> 0) !== ELF_MAGIC) throw new Error(relativePath + " 内存副本校验失败");
  return { ptr: buffer, size: bytes.length };
}

async function sendRawToElfldr(ptr, size) {
  const p = runtime.p;
  const chain = runtime.chain;

  const addr = p.malloc(0x10, 1);
  for (let i = 0; i < 0x10; i++) p.write1(addr.add32(i), 0);
  p.write1(addr.add32(0x0), 0x10);
  p.write1(addr.add32(0x1), AF_INET);
  p.write2(addr.add32(0x2), ((ELFLDR_PORT & 0xff) << 8) | ((ELFLDR_PORT >> 8) & 0xff));
  p.write4(addr.add32(0x4), (127) | (0 << 8) | (0 << 16) | (1 << 24));

  const fd = await connectElfldr(addr);
  try {
    let sent = 0;
    let nextLog = WRITE_LOG_EVERY;
    while (sent < size) {
      const written = (await chain.syscall(SYS_WRITE, fd, ptr.add32(sent), size - sent)).low | 0;
      if (written < 0) throw new Error("write() 失败 (" + written + ")");
      if (written === 0) throw new Error("write() 返回 0，连接被对端关闭");
      sent += written;
      if (sent >= nextLog || sent === size) {
        log("  已写入 elfldr " + sent + " / " + size + " 字节");
        nextLog = sent + WRITE_LOG_EVERY;
      }
    }
  } finally {
    await chain.syscall(SYS_CLOSE, fd);
  }
}

export async function sendPayload(key, fromChain = false) {
  if (!runtime) throw new Error("漏洞利用尚未完成");
  if (chainRunning && !fromChain) {
    log("自动加载正在运行", "info");
    return false;
  }
  if (running) {
    log("正在发送", "error");
    return false;
  }

  const item = itemById(key) || itemByFile(key);
  if (!item) {
    log("没有这个 ELF", "error");
    return false;
  }
  const title = item.name;
  running = true;
  setRow(item.id, "sending");

  try {
    const rel = payloadRelativePath(item);
    log("加载 " + title + " ← " + rel + "，经 127.0.0.1:" + ELFLDR_PORT + " 直传…", "info");
    const { ptr, size } = await loadIntoMemory(rel);
    await sendRawToElfldr(ptr, size);
    setRow(item.id, "done");
    log(title + " 已发送（" + size + " 字节）", "success");
    return true;
  } catch (error) {
    setRow(item.id, "failed");
    log(title + " 发送失败: " + (error instanceof Error ? error.message : error), "error");
    return false;
  } finally {
    running = false;
  }
}

export async function runAutoChain() {
  if (!runtime || running || chainRunning) return;
  chainRunning = true;
  const button = document.getElementById("btn-runplan");
  if (button) button.disabled = true;
  try {
    const wanted = enabledChain();
    if (!wanted.length) {
      log("没有勾选 ELF", "error");
      return;
    }

    log("按顺序加载: " + wanted.map((it) => it.file).join(" → "), "info");
    for (let i = 0; i < wanted.length; i++) {
      if (!await sendPayload(wanted[i].id, true)) {
        log(wanted[i].name + " 加载失败，已停止", "error");
        return;
      }
      if (i < wanted.length - 1) {
        log("等待 " + AUTO_STEP_DELAY_MS / 1000 + " 秒后发送下一个…");
        await sleep(AUTO_STEP_DELAY_MS);
      }
    }
    log("顺序加载结束", "success");
    if (typeof window.onFlowComplete === "function") window.onFlowComplete();
  } finally {
    chainRunning = false;
    if (button) button.disabled = false;
  }
}

export function initializePayloadSender(p, chain) {
  runtime = { p, chain };

  const rows = document.getElementById("elf-rows");
  if (rows && typeof rows.addEventListener === "function" && !rows._psxSendWired) {
    rows._psxSendWired = true;
    rows.addEventListener("click", (event) => {
      const button = event.target && event.target.closest ? event.target.closest("[data-send], [data-file]") : null;
      if (!button || button.disabled) return;
      sendPayload(button.dataset.send || button.dataset.file);
    });
  }

  const run = document.getElementById("btn-runplan");
  if (run && typeof run.addEventListener === "function" && !run._psxRunWired) {
    run._psxRunWired = true;
    run.addEventListener("click", () => {
      runAutoChain();
    });
  }
}
