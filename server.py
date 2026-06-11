#!/usr/bin/env python3
import asyncio
import html
import os
import secrets
import shlex
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from aiohttp import web


MODEL_ROOT = Path(os.environ.get("COMFY_MODEL_ROOT", "/home/vince/ai/models/comfyui"))
HOST = os.environ.get("COMFY_MODEL_WEB_HOST", "0.0.0.0")
PORT = int(os.environ.get("COMFY_MODEL_WEB_PORT", "8199"))
TOKEN_FILE = Path(os.environ.get("COMFY_MODEL_WEB_TOKEN_FILE", "/home/vince/ai/user/comfyui/model-web-token"))

JOBS = {}


def ensure_token():
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    if not TOKEN_FILE.exists():
        TOKEN_FILE.write_text(secrets.token_urlsafe(24) + "\n")
        TOKEN_FILE.chmod(0o600)
    return TOKEN_FILE.read_text().strip()


APP_TOKEN = ensure_token()


def model_types():
    MODEL_ROOT.mkdir(parents=True, exist_ok=True)
    return sorted(p.name for p in MODEL_ROOT.iterdir() if p.is_dir())


def valid_name(value):
    return value and "/" not in value and value not in {".", ".."}


def add_query_token(url, token):
    if not token:
        return url
    parsed = urlparse(url)
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    query.setdefault("token", token)
    return urlunparse(parsed._replace(query=urlencode(query)))


def infer_filename(url):
    name = Path(urlparse(url).path).name
    if not name or name in {"download", "models"}:
        return ""
    return name


def page(title, body):
    return web.Response(
        text=f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(title)}</title>
  <style>
    :root {{ color-scheme: dark; --bg:#101214; --panel:#181b1f; --line:#303741; --text:#eef2f6; --muted:#aab4c0; --accent:#58c4a3; --bad:#ff7d7d; }}
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; font: 15px/1.45 system-ui, -apple-system, Segoe UI, sans-serif; background: var(--bg); color: var(--text); }}
    main {{ max-width: 1040px; margin: 0 auto; padding: 28px; }}
    h1 {{ font-size: 24px; margin: 0 0 20px; }}
    h2 {{ font-size: 16px; margin: 26px 0 12px; }}
    form, .panel {{ background: var(--panel); border: 1px solid var(--line); border-radius: 8px; padding: 18px; }}
    label {{ display: block; margin: 0 0 12px; color: var(--muted); }}
    input, select, textarea, button {{ width: 100%; border: 1px solid var(--line); border-radius: 6px; padding: 10px 11px; background: #0d0f12; color: var(--text); font: inherit; }}
    textarea {{ min-height: 90px; resize: vertical; }}
    button {{ cursor: pointer; background: var(--accent); color: #06110d; border: 0; font-weight: 700; }}
    .row {{ display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }}
    .muted {{ color: var(--muted); }}
    .jobs {{ display: grid; gap: 12px; }}
    .job {{ background: var(--panel); border: 1px solid var(--line); border-radius: 8px; padding: 14px; }}
    code, pre {{ background: #0b0d0f; border: 1px solid var(--line); border-radius: 6px; }}
    code {{ padding: 2px 5px; }}
    pre {{ overflow: auto; padding: 12px; white-space: pre-wrap; }}
    a {{ color: var(--accent); }}
    .ok {{ color: var(--accent); }} .bad {{ color: var(--bad); }}
    @media (max-width: 720px) {{ main {{ padding: 18px; }} .row {{ grid-template-columns: 1fr; }} }}
  </style>
</head>
<body><main>{body}</main></body>
</html>""",
        content_type="text/html",
    )


async def index(request):
    types = model_types()
    selected = request.query.get("type", "checkpoints")
    url = request.query.get("url", "")
    options = "\n".join(
        f'<option value="{html.escape(t)}" {"selected" if t == selected else ""}>{html.escape(t)}</option>'
        for t in types
    )
    token_url = f"{request.scheme}://{request.host}/civitai.user.js?token={APP_TOKEN}"
    body = f"""
<h1>ComfyUI Model Downloader</h1>
<form method="post" action="/download">
  <input type="hidden" name="app_token" value="{html.escape(APP_TOKEN)}">
  <label>Model URL
    <textarea name="url" placeholder="https://civitai.com/api/download/models/... or https://huggingface.co/...">{html.escape(url)}</textarea>
  </label>
  <div class="row">
    <label>ComfyUI folder
      <select name="type">{options}</select>
    </label>
    <label>Filename, optional
      <input name="filename" placeholder="leave blank to infer from URL/header">
    </label>
  </div>
  <div class="row">
    <label>Civitai API token, optional
      <input name="civitai_token" type="password" autocomplete="off">
    </label>
    <label>Hugging Face token, optional
      <input name="hf_token" type="password" autocomplete="off">
    </label>
  </div>
  <button type="submit">Download On GPU PC</button>
</form>

<h2>Remote Browser Helper</h2>
<div class="panel">
  <p class="muted">Install this Tampermonkey/Violentmonkey userscript in the browser you use for Civitai. It adds forwarding for Civitai download links so the file lands on this GPU PC.</p>
  <p><a href="{html.escape(token_url)}">Install Civitai forwarder userscript</a></p>
  <p class="muted">Receiver URL: <code>{html.escape(request.scheme)}://{html.escape(request.host)}</code></p>
</div>

<h2>Jobs</h2>
<div class="jobs">
  {render_jobs()}
</div>
"""
    return page("ComfyUI Model Downloader", body)


def render_jobs():
    if not JOBS:
        return '<div class="panel muted">No downloads yet.</div>'
    chunks = []
    for job_id, job in sorted(JOBS.items(), key=lambda item: item[1]["created"], reverse=True):
        status_class = "ok" if job["status"] == "done" else "bad" if job["status"] == "failed" else ""
        log = html.escape("".join(job["log"])[-6000:])
        chunks.append(
            f"""<div class="job">
  <strong>{html.escape(job["filename"] or "(server filename)")}</strong>
  <span class="{status_class}">{html.escape(job["status"])}</span>
  <div class="muted">{html.escape(job["type"])} · {html.escape(job["target_dir"])}</div>
  <pre>{log}</pre>
</div>"""
        )
    return "\n".join(chunks)


async def download(request):
    data = await request.post()
    if data.get("app_token") != APP_TOKEN:
        raise web.HTTPForbidden(text="Bad token")

    job_id = await create_job(
        url=(data.get("url") or "").strip(),
        mtype=(data.get("type") or "").strip(),
        filename=(data.get("filename") or "").strip(),
        civitai_token=(data.get("civitai_token") or "").strip(),
        hf_token=(data.get("hf_token") or "").strip(),
    )
    raise web.HTTPSeeOther(f"/job/{job_id}")


async def create_job(url, mtype, filename="", civitai_token="", hf_token=""):

    if not url.startswith(("http://", "https://")):
        raise web.HTTPBadRequest(text="URL must start with http:// or https://")
    if not valid_name(mtype):
        raise web.HTTPBadRequest(text="Invalid model type")
    if filename and not valid_name(filename):
        raise web.HTTPBadRequest(text="Invalid filename")

    if "civitai.com" in urlparse(url).netloc:
        url = add_query_token(url, civitai_token)

    target_dir = MODEL_ROOT / mtype
    target_dir.mkdir(parents=True, exist_ok=True)
    if filename and (target_dir / filename).exists():
        raise web.HTTPConflict(text="Target file already exists")

    job_id = secrets.token_hex(8)
    JOBS[job_id] = {
        "created": time.time(),
        "status": "queued",
        "type": mtype,
        "filename": filename or infer_filename(url),
        "target_dir": str(target_dir),
        "log": [],
    }
    asyncio.create_task(run_download(job_id, url, target_dir, filename, hf_token))
    return job_id


async def run_download(job_id, url, target_dir, filename, hf_token):
    job = JOBS[job_id]
    job["status"] = "running"
    headers = []
    if hf_token:
        headers = ["-H", f"Authorization: Bearer {hf_token}"]

    if filename:
        tmp = f"{filename}.part"
        command = [
            "bash",
            "-lc",
            "curl --fail --location --continue-at - --retry 5 --retry-delay 3 "
            + " ".join(shlex.quote(x) for x in headers)
            + f" --output {shlex.quote(tmp)} {shlex.quote(url)} && mv {shlex.quote(tmp)} {shlex.quote(filename)}",
        ]
    else:
        command = [
            "curl",
            "--fail",
            "--location",
            "--remote-name",
            "--remote-header-name",
            "--retry",
            "5",
            "--retry-delay",
            "3",
            *headers,
            url,
        ]

    job["log"].append("$ " + " ".join(shlex.quote(x) for x in command) + "\n\n")
    proc = await asyncio.create_subprocess_exec(
        *command,
        cwd=str(target_dir),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    assert proc.stdout
    async for raw in proc.stdout:
        job["log"].append(raw.decode(errors="replace"))
        job["log"] = job["log"][-300:]
    code = await proc.wait()
    job["status"] = "done" if code == 0 else "failed"
    job["log"].append(f"\nExit code: {code}\n")


async def job_page(request):
    job_id = request.match_info["job_id"]
    if job_id not in JOBS:
        raise web.HTTPNotFound(text="No such job")
    body = f"""
<meta http-equiv="refresh" content="3">
<h1>Download Job</h1>
<p><a href="/">Back to downloader</a></p>
<div class="jobs">{render_jobs()}</div>
"""
    return page("Download Job", body)


async def api_download(request):
    data = await request.json()
    if data.get("token") != APP_TOKEN:
        raise web.HTTPForbidden(text="Bad token")
    job_id = await create_job(
        url=(data.get("url") or "").strip(),
        mtype=(data.get("type") or "checkpoints").strip(),
        filename=(data.get("filename") or "").strip(),
        civitai_token=(data.get("civitai_token") or "").strip(),
        hf_token=(data.get("hf_token") or "").strip(),
    )
    return web.json_response({"ok": True, "job": f"/job/{job_id}"})


async def userscript(request):
    token = request.query.get("token", "")
    receiver = f"{request.scheme}://{request.host}"
    script = f"""// ==UserScript==
// @name         Civitai to ComfyUI GPU Downloader
// @namespace    local.comfyui.model.downloader
// @version      0.1
// @description  Forward Civitai model download links to your GPU PC instead of downloading on this browser machine.
// @match        https://civitai.com/*
// @grant        GM_xmlhttpRequest
// @grant        GM_getValue
// @grant        GM_setValue
// @grant        GM_registerMenuCommand
// @connect      {request.host.split(':')[0]}
// ==/UserScript==
(function () {{
  const RECEIVER = {receiver!r};
  const TOKEN = {token!r};
  const DEFAULT_TYPE = "checkpoints";

  GM_registerMenuCommand("Set Civitai API token for GPU downloads", function () {{
    const current = GM_getValue("civitaiToken", "");
    const next = prompt("Civitai API token for gated downloads", current);
    if (next !== null) GM_setValue("civitaiToken", next.trim());
  }});

  function modelTypeFromText(text) {{
    const t = (text || "").toLowerCase();
    if (t.includes("lora") || t.includes("lycoris")) return "loras";
    if (t.includes("vae")) return "vae";
    if (t.includes("controlnet")) return "controlnet";
    if (t.includes("embedding")) return "embeddings";
    return DEFAULT_TYPE;
  }}

  function send(url, type) {{
    GM_xmlhttpRequest({{
      method: "POST",
      url: RECEIVER + "/api/download",
      headers: {{ "Content-Type": "application/json" }},
      data: JSON.stringify({{ token: TOKEN, url, type, civitai_token: GM_getValue("civitaiToken", "") }}),
      onload: function (res) {{
        if (res.status >= 200 && res.status < 300) alert("Sent to GPU downloader");
        else alert("GPU downloader rejected it: " + res.status + "\\n" + res.responseText);
      }},
      onerror: function () {{ alert("Could not reach GPU downloader at " + RECEIVER); }}
    }});
  }}

  document.addEventListener("click", function (event) {{
    const link = event.target.closest("a[href]");
    if (!link) return;
    const href = link.href;
    if (!href.includes("civitai.com/api/download/models/")) return;
    event.preventDefault();
    event.stopPropagation();
    send(href, modelTypeFromText(document.body.innerText));
  }}, true);
}})();
"""
    return web.Response(text=script, content_type="application/javascript")


def main():
    app = web.Application(client_max_size=1024**2)
    app.add_routes(
        [
            web.get("/", index),
            web.post("/download", download),
            web.get("/job/{job_id}", job_page),
            web.post("/api/download", api_download),
            web.get("/civitai.user.js", userscript),
        ]
    )
    web.run_app(app, host=HOST, port=PORT)


if __name__ == "__main__":
    main()
