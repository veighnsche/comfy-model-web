import json

import pytest

import server


def fake_safetensors_bytes():
    header = json.dumps({"weight": {"dtype": "F32", "shape": [1], "data_offsets": [0, 4]}}).encode()
    return len(header).to_bytes(8, "little") + header + b"\0\0\0\0"


def test_hugging_face_blob_urls_are_normalized_to_resolve_urls():
    url = "https://huggingface.co/Lykon/DreamShaper/blob/main/DreamShaper_8_pruned.safetensors"

    assert (
        server.normalize_url(url)
        == "https://huggingface.co/Lykon/DreamShaper/resolve/main/DreamShaper_8_pruned.safetensors"
    )


def test_non_hugging_face_urls_are_left_alone():
    url = "https://example.com/models/model.safetensors"

    assert server.normalize_url(url) == url


def test_content_disposition_filename_star_is_decoded():
    header = "attachment; filename*=UTF-8''DreamShaper%208.safetensors"

    assert server.parse_content_disposition(header) == "DreamShaper 8.safetensors"


def test_html_saved_as_safetensors_is_rejected(tmp_path):
    path = tmp_path / "model.safetensors"
    path.write_text("<!doctype html><html><body>not a model</body></html>")

    with pytest.raises(ValueError, match="not a model file"):
        server.validate_download(path, "text/html; charset=utf-8")


def test_part_file_is_validated_against_final_filename(tmp_path):
    path = tmp_path / "model.safetensors.part"
    path.write_text("<!doctype html><html><body>not a model</body></html>")

    with pytest.raises(ValueError, match="not a model file"):
        server.validate_download(path, "application/octet-stream", "model.safetensors")


def test_valid_safetensors_header_passes(tmp_path):
    path = tmp_path / "model.safetensors"
    path.write_bytes(fake_safetensors_bytes())

    server.validate_download(path, "application/octet-stream")
