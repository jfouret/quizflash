"""Card images and multiple-choice cards."""

import base64
import io
import re
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageCms

from app.media import clean, decode
from tests.conftest import FakeJudge, FakeTeacher, FakeTTS, mcp_token, mcp_tool


def picture(fmt: str = "PNG", size: tuple[int, int] = (8, 8), **options: Any) -> bytes:
    output = io.BytesIO()
    Image.new("RGB", size, "red").save(output, fmt, **options)
    return output.getvalue()


PNG = picture()
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
CHOICES = [
    {"text": "Paris", "correct": True},
    {"text": "Lyon", "correct": False},
    {"text": "Nice", "correct": True},
]


def uri(data: bytes, mime: str = "image/png") -> str:
    return f"data:{mime};base64,{base64.b64encode(data).decode()}"


def make(client: TestClient, deck: dict[str, Any], **extra: Any) -> dict[str, Any]:
    body = {"deck_id": deck["id"], "question": "Which are cities?", "choices": CHOICES, **extra}
    response = client.post("/api/cards", json=body)
    assert response.status_code == 201, response.text
    data: dict[str, Any] = response.json()
    return data


def answer(client: TestClient, card: dict[str, Any], selected: list[int], **extra: Any) -> Any:
    body = {
        "card_id": card["id"],
        "input_method": "text",
        "response_time_ms": 100,
        "selected": selected,
        **extra,
    }
    return client.post("/api/study/answer", json=body)


def test_choice_card_is_graded_locally(
    client: TestClient, deck: dict[str, Any], fake_judge: FakeJudge
) -> None:
    card = make(client, deck)
    assert card["answer"] == "Paris\nNice"

    right = answer(client, card, [2, 0]).json()
    assert (right["status"], right["mode"], right["rating"], right["is_correct"]) == (
        "reviewed",
        "choice",
        5,
        True,
    )
    # Partial, extra and empty picks all earn 0, whatever rating the client claims.
    for picked in ([0], [0, 1, 2], []):
        wrong = answer(client, card, picked, confirmed=True, rating=5, is_correct=True).json()
        assert (wrong["rating"], wrong["is_correct"]) == (0, False)
    assert answer(client, card, [0], preview=True).json()["status"] == "pending"
    assert answer(client, card, [7]).status_code == 400
    assert fake_judge.calls == []
    history = client.get("/api/history").json()["items"]
    assert "Paris\nNice" in [item["answer_text"] for item in history]


def test_choice_and_media_validation(client: TestClient, deck: dict[str, Any]) -> None:
    base = {"deck_id": deck["id"], "question": "Q", "answer": "A"}
    bad: list[dict[str, Any]] = [
        {"choices": CHOICES[:1]},
        {"choices": [CHOICES[1], {"text": "Nice"}]},
        {"choices": [CHOICES[0], CHOICES[0]]},
        {"media": "https://example.com/a.png"},
        {"media": uri(b"<html></html>")},
        {"media": uri(PNG, "image/jpeg")},
        {"media": uri(PNG[:20])},
        {"media": uri(PNG + b"\x00" * 10 * 1024 * 1024)},
        {"media": uri(b"<svg", "image/svg+xml")},
        {"answer": ""},
    ]
    for extra in bad:
        assert client.post("/api/cards", json={**base, **extra}).status_code == 422, extra


def test_media_is_served_sandboxed_updated_copied_and_private(
    client: TestClient, client_b: TestClient, deck: dict[str, Any]
) -> None:
    card = make(client, deck, media=uri(SVG, "image/svg+xml"), media_alt="A map")
    assert card["has_media"] and "media" not in card
    url = f"/api/cards/{card['id']}/media"

    served = client.get(url)
    assert b"alert(1)" in served.content
    assert served.headers["content-type"].startswith("image/svg+xml")
    assert served.headers["content-security-policy"].startswith("sandbox")
    assert client_b.get(url).status_code == 404

    copied = client.post(f"/decks/{deck['id']}/copy", follow_redirects=False)
    copy_id = copied.headers["location"].split("?")[0].rsplit("/", 1)[1]
    (twin,) = client.get(f"/api/cards?deck_id={copy_id}").json()
    assert client.get(f"/api/cards/{twin['id']}/media").content == served.content
    assert twin["choices"] == card["choices"]

    patch = f"/api/cards/{card['id']}"
    assert client.patch(patch, json={"question": "Q2"}).json()["has_media"]
    assert not client.patch(patch, json={"media": ""}).json()["has_media"]
    assert client.get(url).status_code == 404
    assert client.patch(patch, json={"choices": []}).status_code == 400
    text = client.patch(patch, json={"choices": [], "answer": "Paris"}).json()
    assert (text["choices"], text["answer"]) == ([], "Paris")
    assert client.delete(f"/api/cards/{twin['id']}").status_code == 204


def test_web_form_creates_and_edits_a_choice_card_with_an_image(
    client: TestClient, deck: dict[str, Any]
) -> None:
    form = {"question": "Q", "choices": "*Paris\nLyon\n", "shuffle": "on", "answer": ""}
    created = client.post(
        f"/decks/{deck['id']}/cards",
        data=form,
        files={"media_file": ("a.png", PNG, "application/octet-stream")},
        follow_redirects=False,
    )
    assert created.status_code == 303, created.text
    (card,) = client.get(f"/api/cards?deck_id={deck['id']}").json()
    assert (card["answer"], card["shuffle"], card["has_media"]) == ("Paris", True, True)

    # No new file: the image stays. The checkbox removes it.
    edit = {**form, "deck_id": str(deck["id"])}
    update = f"/cards/{card['id']}/update"
    empty = {"media_file": ("", b"", "application/octet-stream")}
    assert client.post(update, data=edit, files=empty, follow_redirects=False).status_code == 303
    assert client.get(f"/api/cards/{card['id']}").json()["has_media"]
    client.post(update, data={**edit, "remove_media": "on"}, files=empty)
    assert not client.get(f"/api/cards/{card['id']}").json()["has_media"]
    assert "Choices" in client.get(f"/decks/{deck['id']}").text


def test_teacher_off_and_prompt_text(
    client: TestClient,
    deck: dict[str, Any],
    fake_teacher: FakeTeacher,
    fake_judge: FakeJudge,
) -> None:
    silent = make(client, deck, teacher_off=True)
    assert client.post("/api/study/explain", json={"card_id": silent["id"]}).status_code == 403
    assert fake_teacher.calls == []

    card = make(client, deck, question="Pick", media=uri(PNG), media_alt="A map")
    assert client.post("/api/study/explain", json={"card_id": card["id"]}).status_code == 200
    asked = fake_teacher.calls[0]["question"]
    assert "A map" in asked and "- Lyon" in asked


def test_read_aloud_lists_choices_in_screen_order(
    client: TestClient, deck: dict[str, Any], fake_tts: FakeTTS
) -> None:
    card = make(client, deck)
    client.patch("/api/settings", json={"tts_enabled": True})
    body = {"card_id": card["id"], "order": [2, 0, 1]}

    assert client.post("/api/study/speak-question", json=body).status_code == 200
    assert fake_tts.calls[-1][0] == "Which are cities?\n1. Nice.\n2. Paris.\n3. Lyon."
    body["order"] = [0, 0, 1]
    assert client.post("/api/study/speak-question", json=body).status_code == 400


def test_agent_can_create_a_card_with_choices_and_an_image(
    client: TestClient, deck: dict[str, Any]
) -> None:
    token = mcp_token(client)
    arguments = {
        "deck_id": deck["id"],
        "question": "Q",
        "choices": CHOICES,
        "media": uri(PNG),
    }
    card = mcp_tool(client, token, "create_card", arguments)
    assert card["answer"] == "Paris\nNice" and card["has_media"] and "media" not in card
    removed = mcp_tool(client, token, "update_card", {"card_id": card["id"], "data": {"media": ""}})
    assert not removed["has_media"]


def stored(data: bytes, mime: str) -> tuple[str, bytes]:
    return decode(clean(uri(data, mime)))


def test_photo_is_downscaled_and_loses_its_metadata() -> None:
    exif = Image.Exif()
    exif[0x0112] = 6  # Orientation: rotated a quarter turn.
    exif[0x010F] = "SecretCamera"
    exif.get_ifd(0x8825)[1] = "N"  # GPS latitude reference.
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    photo = picture("JPEG", (7680, 4320), exif=exif, icc_profile=profile, comment=b"SecretComment")

    mime, data = stored(photo, "image/jpeg")

    assert mime == "image/webp"
    assert b"Secret" not in data
    with Image.open(io.BytesIO(data)) as image:
        assert image.size == (900, 1600)  # Upright, then 1600 px on the long side.
        assert not image.getexif() and not {"exif", "xmp", "icc_profile"} & set(image.info)


def test_animation_survives_without_its_comment() -> None:
    frames = [Image.new("RGB", (8, 8), colour) for colour in ("red", "blue")]
    output = io.BytesIO()
    frames[0].save(output, "GIF", save_all=True, append_images=frames[1:], comment=b"SecretComment")

    _, data = stored(output.getvalue(), "image/gif")

    assert b"Secret" not in data
    with Image.open(io.BytesIO(data)) as image:
        assert getattr(image, "n_frames", 1) == 2


def test_svg_keeps_the_drawing_only() -> None:
    exif = Image.Exif()
    exif[0x010F] = "SecretCamera"
    embedded = uri(picture("JPEG", exif=exif), "image/jpeg")
    svg = f"""<?xml version="1.0"?><!-- SecretComment -->
    <svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"
         xmlns:ink="http://ink" ink:docname="SecretPath" data-user="SecretUser">
      <metadata>SecretAuthor</metadata><title>SecretTitle</title><ink:view>SecretView</ink:view>
      <style>/* SecretStyle */ rect {{ fill: red }}</style>
      <rect width="4" height="4"/><text>Paris</text>
      <image xlink:href="{embedded}"/><image href="/home/SecretName/a.png"/>
    </svg>"""

    _, data = stored(svg.encode(), "image/svg+xml")

    assert b"Secret" not in data and b"Paris" in data and b"<rect" in data
    inner = re.search(rb"data:image/webp;base64,[A-Za-z0-9+/=]+", data)
    assert inner and b"Secret" not in decode(inner[0].decode())[1]
    with pytest.raises(ValueError, match="entities"):
        clean(uri(b'<!DOCTYPE svg [<!ENTITY a "b">]><svg/>', "image/svg+xml"))
