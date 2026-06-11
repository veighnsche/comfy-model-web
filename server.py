#!/usr/bin/env python3
import asyncio
import json
import html
import os
import secrets
import time
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlencode, urlparse, urlunparse

from aiohttp import ClientSession, ClientTimeout
from aiohttp import web


MODEL_ROOT = Path(os.environ.get("COMFY_MODEL_ROOT", "/home/vince/ai/models/comfyui"))
HOST = os.environ.get("COMFY_MODEL_WEB_HOST", "0.0.0.0")
PORT = int(os.environ.get("COMFY_MODEL_WEB_PORT", "8199"))
TOKEN_FILE = Path(os.environ.get("COMFY_MODEL_WEB_TOKEN_FILE", "/home/vince/ai/user/comfyui/model-web-token"))

JOBS = {}
MODEL_EXTENSIONS = {
    ".safetensors",
    ".ckpt",
    ".pt",
    ".pth",
    ".bin",
    ".gguf",
    ".onnx",
    ".vae",
}
TEXT_CONTENT_TYPES = {
    "text/html",
    "text/plain",
    "application/json",
    "application/xml",
    "text/xml",
}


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


def normalize_url(url):
    parsed = urlparse(url)
    if parsed.netloc == "huggingface.co" and "/blob/" in parsed.path:
        return urlunparse(parsed._replace(path=parsed.path.replace("/blob/", "/resolve/", 1)))
    return url


def infer_filename(url):
    name = unquote(Path(urlparse(url).path).name)
    if not name or name in {"download", "models"}:
        return ""
    return name


def parse_content_disposition(value):
    if not value:
        return ""
    parts = [part.strip() for part in value.split(";")]
    params = {}
    for part in parts[1:]:
        if "=" not in part:
            continue
        key, raw = part.split("=", 1)
        params[key.lower()] = raw.strip().strip('"')
    if "filename*" in params:
        encoded = params["filename*"]
        if "''" in encoded:
            encoded = encoded.split("''", 1)[1]
        return unquote(encoded)
    return params.get("filename", "")


def safe_filename(filename):
    name = Path(filename).name.strip()
    if not valid_name(name):
        raise ValueError("Could not determine a safe filename for this URL")
    return name


def content_type_base(content_type):
    return content_type.split(";", 1)[0].strip().lower()


def looks_like_text_response(content_type, first_bytes):
    base = content_type_base(content_type)
    if base in TEXT_CONTENT_TYPES:
        return True
    prefix = first_bytes.lstrip()[:64].lower()
    return prefix.startswith((b"<!doctype", b"<html", b"{", b"<?xml"))


def validate_download(path, content_type, final_name=None):
    with path.open("rb") as handle:
        data = handle.read(4096)
    suffix = Path(final_name or path.name).suffix.lower()
    if suffix in MODEL_EXTENSIONS and looks_like_text_response(content_type, data):
        raise ValueError(
            "Downloaded response looks like HTML, JSON, XML, or plain text, not a model file"
        )
    if suffix == ".safetensors":
        if path.stat().st_size < 16:
            raise ValueError("Safetensors file is too small to be valid")
        header_len = int.from_bytes(data[:8], "little", signed=False)
        if header_len <= 0 or header_len > path.stat().st_size - 8:
            raise ValueError("Safetensors header is invalid")
        with path.open("rb") as handle:
            handle.seek(8)
            header = handle.read(header_len)
        try:
            json.loads(header.decode("utf-8"))
        except Exception as exc:
            raise ValueError("Safetensors header is not valid JSON") from exc


def redact_url(url):
    parsed = urlparse(url)
    query = []
    for key, value in parse_qsl(parsed.query, keep_blank_values=True):
        if key.lower() in {"token", "api_key", "apikey", "access_token"}:
            value = "REDACTED"
        query.append((key, value))
    return urlunparse(parsed._replace(query=urlencode(query)))


async def preflight(session, url, hf_token):
    headers = {}
    if hf_token:
        headers["Authorization"] = f"Bearer {hf_token}"
    async with session.head(url, headers=headers, allow_redirects=True) as response:
        response.raise_for_status()
        return {
            "final_url": str(response.url),
            "content_type": response.headers.get("Content-Type", ""),
            "content_length": response.headers.get("Content-Length", ""),
            "filename": parse_content_disposition(response.headers.get("Content-Disposition")),
        }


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
    body = f"""
<h1>ComfyUI Model Downloader</h1>
<form method="post" action="/download">
  <input type="hidden" name="app_token" value="{html.escape(APP_TOKEN)}">
  <label>Model URL
    <textarea name="url" placeholder="https://huggingface.co/owner/repo/blob/main/model.safetensors or any direct file URL">{html.escape(url)}</textarea>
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
    <label>Hugging Face token, optional
      <input name="hf_token" type="password" autocomplete="off">
    </label>
  </div>
  <button type="submit">Download On GPU PC</button>
</form>

<h2>URL Handling</h2>
<div class="panel">
  <p class="muted">Paste the URL you have. Hugging Face <code>/blob/</code> file pages are converted to downloadable <code>/resolve/</code> URLs automatically. The app rejects HTML/error pages saved as model files.</p>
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
        details = []
        if job.get("final_path"):
            details.append(html.escape(job["final_path"]))
        if job.get("bytes"):
            details.append(f'{job["bytes"]:,} bytes')
        if job.get("content_type"):
            details.append(html.escape(job["content_type"]))
        details_html = f'<div class="muted">{" · ".join(details)}</div>' if details else ""
        chunks.append(
            f"""<div class="job">
  <strong>{html.escape(job["filename"] or "(server filename)")}</strong>
  <span class="{status_class}">{html.escape(job["status"])}</span>
  <div class="muted">{html.escape(job["type"])} · {html.escape(job["target_dir"])}</div>
  {details_html}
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
        hf_token=(data.get("hf_token") or "").strip(),
    )
    raise web.HTTPSeeOther(f"/job/{job_id}")


async def create_job(url, mtype, filename="", hf_token=""):

    if not url.startswith(("http://", "https://")):
        raise web.HTTPBadRequest(text="URL must start with http:// or https://")
    if not valid_name(mtype):
        raise web.HTTPBadRequest(text="Invalid model type")
    if filename and not valid_name(filename):
        raise web.HTTPBadRequest(text="Invalid filename")

    original_url = url
    url = normalize_url(url)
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
        "original_url": original_url,
        "download_url": url,
        "final_path": "",
        "bytes": 0,
        "content_type": "",
        "log": [],
    }
    asyncio.create_task(run_download(job_id, url, target_dir, filename, hf_token))
    return job_id


async def run_download(job_id, url, target_dir, filename, hf_token):
    job = JOBS[job_id]
    job["status"] = "running"
    headers = {}
    if hf_token:
        headers["Authorization"] = f"Bearer {hf_token}"

    timeout = ClientTimeout(total=None, connect=30, sock_connect=30, sock_read=120)
    try:
        async with ClientSession(timeout=timeout) as session:
            job["log"].append(f"URL: {redact_url(job['original_url'])}\n")
            if job["original_url"] != url:
                job["log"].append(f"Normalized URL: {redact_url(url)}\n")

            info = await preflight(session, url, hf_token)
            job["content_type"] = info["content_type"]
            resolved_name = safe_filename(filename or info["filename"] or infer_filename(info["final_url"]) or infer_filename(url))
            job["filename"] = resolved_name
            target = target_dir / resolved_name
            tmp = target_dir / f"{resolved_name}.part"
            if target.exists():
                raise FileExistsError(f"Target already exists: {target}")

            job["final_path"] = str(target)
            if info["content_length"]:
                job["log"].append(f"Expected size: {info['content_length']} bytes\n")
            if info["content_type"]:
                job["log"].append(f"Content-Type: {info['content_type']}\n")
            job["log"].append(f"Saving to: {target}\n\n")

            async with session.get(url, headers=headers, allow_redirects=True) as response:
                response.raise_for_status()
                content_type = response.headers.get("Content-Type", info["content_type"])
                job["content_type"] = content_type
                with tmp.open("wb") as handle:
                    async for chunk in response.content.iter_chunked(1024 * 1024):
                        handle.write(chunk)
                        job["bytes"] += len(chunk)
                        if job["bytes"] % (50 * 1024 * 1024) < len(chunk):
                            job["log"].append(f"Downloaded {job['bytes']:,} bytes\n")
                            job["log"] = job["log"][-300:]

            validate_download(tmp, job["content_type"], target.name)
            tmp.rename(target)
            job["status"] = "done"
            job["log"].append(f"\nDownloaded {job['bytes']:,} bytes\nValidation: passed\n")
    except Exception as exc:
        job["status"] = "failed"
        job["log"].append(f"\nError: {exc}\n")
        if "tmp" in locals() and tmp.exists():
            tmp.unlink()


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
        hf_token=(data.get("hf_token") or "").strip(),
    )
    return web.json_response({"ok": True, "job": f"/job/{job_id}"})


def main():
    app = web.Application(client_max_size=1024**2)
    app.add_routes(
        [
            web.get("/", index),
            web.post("/download", download),
            web.get("/job/{job_id}", job_page),
            web.post("/api/download", api_download),
        ]
    )
    web.run_app(app, host=HOST, port=PORT)


if __name__ == "__main__":
    main()
