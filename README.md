# Comfy Model Web

A tiny WebUI for downloading model URLs onto the machine that runs ComfyUI.

It is meant for the common two-machine setup:

- browse model sites on a remote laptop or workstation
- run ComfyUI on a Linux GPU box
- download models directly onto the GPU box instead of downloading remotely and copying files afterward

## Stack

- Backend: Python 3
- Web framework: `aiohttp`
- Frontend: server-rendered HTML and CSS, no build step
- Downloader: Python streaming HTTP client via `aiohttp`
- Service manager: optional `systemd --user`

## Features

- Paste a model URL and choose the ComfyUI model folder.
- Converts Hugging Face `/blob/` file URLs to `/resolve/` download URLs.
- Supports Hugging Face bearer tokens.
- Can infer filenames from `Content-Disposition` headers when no filename is provided.
- Rejects obvious HTML, JSON, XML, and text responses saved as model files.
- Validates basic `.safetensors` file structure before marking a job successful.

## Run

```bash
python3 -m pip install -r requirements.txt
python3 server.py
```

By default the app listens on:

```text
0.0.0.0:8199
```

Open:

```text
http://GPU_PC_IP:8199
```

## Test

```bash
python3 -m pip install -r requirements-dev.txt
python3 -m pytest
```

## Configuration

Environment variables:

| Variable | Default | Purpose |
| --- | --- | --- |
| `COMFY_MODEL_ROOT` | `/home/vince/ai/models/comfyui` | Root folder that contains ComfyUI model subfolders |
| `COMFY_MODEL_WEB_HOST` | `0.0.0.0` | Bind address |
| `COMFY_MODEL_WEB_PORT` | `8199` | Port |
| `COMFY_MODEL_WEB_TOKEN_FILE` | `/home/vince/ai/user/comfyui/model-web-token` | File containing the app token |

## ComfyUI Model Paths

ComfyUI needs to know about the external model folder. On this machine that is done with:

```text
/home/vince/ai/apps/ComfyUI/extra_model_paths.yaml
```

The model root is:

```text
/home/vince/ai/models/comfyui
```

## Systemd User Service

An example service is included at:

```text
systemd/comfy-model-web.service
```

Install it with:

```bash
mkdir -p ~/.config/systemd/user
cp systemd/comfy-model-web.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now comfy-model-web.service
```

If a firewall is active, open the port:

```bash
sudo firewall-cmd --add-port=8199/tcp --permanent
sudo firewall-cmd --reload
```

## Security Notes

This app can download arbitrary URLs to your model folders. Keep it on your LAN, VPN, or Tailscale network. Do not expose it to the public internet without adding real authentication and TLS.

The app token protects the form and API from casual cross-site posts, but it is not a full internet-facing auth system.
