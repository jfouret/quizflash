"""Cards answered by a click on a response image."""

import io
import re
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.media import clean_mask, clean_target, decode, mask_hit
from tests.conftest import FakeJudge, mcp_token, mcp_tool
from tests.test_media_choices import CHOICES, PNG, picture, uri

SVG = b"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50" onload="alert(1)">
  <style>.x { fill: red }</style><script>alert(1)</script>
  <g class="leg left"><path class="femur" id="submit" style="fill:red" onclick="alert(1)"
     d="M0 0h10v10z"/><text class="label">Femur</text></g>
  <a href="javascript:alert(1)"><rect class="linked" width="5" height="5"/></a>
  <g class="empty"/><rect class="gone" display="none" width="5" height="5"/>
  <circle class="skull" cx="80" cy="20" r="9"/>
</svg>"""


def half_mask(size: tuple[int, int] = (100, 50), fmt: str = "PNG") -> bytes:
    """White on the left half."""
    mask = Image.new("L", size, 0)
    mask.paste(255, (0, 0, size[0] // 2, size[1]))
    output = io.BytesIO()
    mask.save(output, fmt)
    return output.getvalue()


RASTER = {"target": uri(picture(size=(200, 100))), "target_mask": uri(half_mask())}
VECTOR = {"target": uri(SVG, "image/svg+xml"), "target_classes": ["femur"]}


def post(client: TestClient, deck: dict[str, Any], **extra: Any) -> Any:
    body = {"deck_id": deck["id"], "question": "Where is it?", "answer": "Femur", **extra}
    return client.post("/api/cards", json=body)


def make(client: TestClient, deck: dict[str, Any], **extra: Any) -> dict[str, Any]:
    response = post(client, deck, **extra)
    assert response.status_code == 201, response.text
    data: dict[str, Any] = response.json()
    return data


def click(client: TestClient, card: dict[str, Any], point: Any, **extra: Any) -> dict[str, Any]:
    body = {"card_id": card["id"], "input_method": "text", "response_time_ms": 1, "click": point}
    response = client.post("/api/study/answer", json={**body, **extra})
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    return data


def test_raster_click_is_graded_with_the_mask(
    client: TestClient, deck: dict[str, Any], fake_judge: FakeJudge
) -> None:
    card = make(client, deck, media=uri(PNG), **RASTER)
    assert card["has_target"] and card["has_media"] and card["answer"] == "Femur"
    assert "target" not in card and "target_mask" not in card

    right = click(client, card, {"x": 0.25, "y": 0.5})
    assert (right["status"], right["mode"], right["rating"], right["is_correct"]) == (
        "reviewed",
        "click",
        5,
        True,
    )
    # Neither a client-sent grade nor a class can turn a miss into a hit.
    forged = {"confirmed": True, "rating": 5, "is_correct": True}
    wrong = click(client, card, {"x": 0.75, "y": 0.5, "classes": ["femur"]}, **forged)
    assert (wrong["rating"], wrong["is_correct"]) == (0, False)
    assert not click(client, card, None)["is_correct"]
    assert click(client, card, {"x": 0, "y": 0}, preview=True)["status"] == "pending"

    items = client.get("/api/history").json()["items"]
    texts = {item["answer_text"] for item in items}
    assert texts == {"Inside the zone (25%, 50%)", "Outside the zone (75%, 50%)", ""}
    assert all(item["has_target"] for item in items)
    assert "/target" in client.get("/history").text
    assert not getattr(fake_judge, "calls", [])


def test_mask_edges_and_bounds(client: TestClient, deck: dict[str, Any]) -> None:
    mask = clean_mask(uri(half_mask()))
    assert mask_hit(mask, 0, 0) and mask_hit(mask, 0.499, 1)
    assert not mask_hit(mask, 0.5, 0) and not mask_hit(mask, 1, 1)
    card = make(client, deck, **RASTER)
    body = {"card_id": card["id"], "input_method": "text", "response_time_ms": 1}
    outside = client.post("/api/study/answer", json={**body, "click": {"x": 1.1, "y": 0}})
    assert outside.status_code == 422


def test_mask_formats() -> None:
    # A soft or JPEG mask becomes pure black and white, and a transparent one works.
    mime, data = decode(clean_mask(uri(half_mask((3200, 1600), "JPEG"), "image/jpeg")))
    with Image.open(io.BytesIO(data)) as image:
        assert (mime, image.mode, image.size) == ("image/png", "1", (1600, 800))
    clear = Image.new("RGBA", (10, 10), (255, 255, 255, 0))
    clear.paste((255, 255, 255, 255), (0, 0, 5, 10))
    output = io.BytesIO()
    clear.save(output, "PNG")
    mask = clean_mask(uri(output.getvalue()))
    assert mask_hit(mask, 0.1, 0.5) and not mask_hit(mask, 0.9, 0.5)
    for colour in ("black", "white"):
        output = io.BytesIO()
        Image.new("L", (8, 8), colour).save(output, "PNG")
        with pytest.raises(ValueError, match="needs both"):
            clean_mask(uri(output.getvalue()))
    with pytest.raises(ValueError, match="must be a PNG"):
        clean_mask(uri(SVG, "image/svg+xml"))


def test_mask_matches_a_rotated_photo_as_it_is_seen(
    client: TestClient, deck: dict[str, Any]
) -> None:
    exif = Image.Exif()
    exif[0x0112] = 6  # Stored lying down, seen upright.
    photo = uri(picture("JPEG", (200, 100), exif=exif), "image/jpeg")
    make(client, deck, target=photo, target_mask=uri(half_mask((50, 100))))
    assert post(client, deck, target=photo, target_mask=uri(half_mask())).status_code != 201


def test_svg_click_is_graded_by_class(client: TestClient, deck: dict[str, Any]) -> None:
    card = make(client, deck, **VECTOR)
    hit = {"x": 0.05, "y": 0.1, "classes": ["femur", "leg", "left"]}
    assert click(client, card, hit)["is_correct"]
    assert not click(client, card, {"x": 0.8, "y": 0.4, "classes": ["skull"]})["is_correct"]
    assert not click(client, card, {"x": 0.5, "y": 0.9})["is_correct"]
    texts = [item["answer_text"] for item in client.get("/api/history").json()["items"]]
    assert sorted(texts) == ["Outside every zone", "femur leg left", "skull"]

    group = make(client, deck, target=VECTOR["target"], target_classes=["leg", "skull"])
    assert click(client, group, hit)["is_correct"]


def test_zones_of_an_svg_are_bare_shapes(client: TestClient, deck: dict[str, Any]) -> None:
    card = make(client, deck, **VECTOR)
    served = client.get(f"/api/cards/{card['id']}/target/zones")
    assert served.headers["content-type"].startswith("image/svg+xml")
    assert served.headers["content-security-policy"].startswith("sandbox")
    assert 'data-zone="femur"' in served.text and 'data-zone="leg left"' in served.text
    for banned in ("alert", "script", "style", "onclick", "onload", "id=", "class=", "href"):
        assert banned not in served.text, banned
    for dropped in ("Femur", "linked", "gone", "empty"):
        assert dropped not in served.text, dropped


@pytest.mark.parametrize(
    ("attributes", "stored"),
    [
        ('width="40px" height="20"', b'width="800" height="400" viewBox="0 0 40 20"'),
        ('viewBox="0 0 10 40"', b'viewBox="0 0 10 40" width="200" height="800"'),
        ('width="100%" viewBox="0,0,10,40"', b'width="200" viewBox="0,0,10,40" height="800"'),
        # The box keeps its own shape, the drawing is centred in it.
        ('width="9" height="9" viewBox="0 0 4 2"', b'width="800" height="800" viewBox="0 0 4 2"'),
        ('width="100%"', None),
        ('viewBox="0 0 0 0"', None),
    ],
)
def test_svg_gets_a_size_and_a_viewbox(attributes: str, stored: bytes | None) -> None:
    svg = uri(f'<svg xmlns="http://www.w3.org/2000/svg" {attributes}/>'.encode(), "image/svg+xml")
    if stored is None:
        with pytest.raises(ValueError, match="SVG response image"):
            clean_target(svg)
    else:
        data = decode(clean_target(svg))[1]
        assert all(part.encode() in data for part in re.findall(r'\w+="[^"]*"', stored.decode()))


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"target": RASTER["target"]}, "needs a target_mask"),
        ({"target": VECTOR["target"]}, "needs target_classes"),
        ({**RASTER, "target_classes": ["femur"]}, "are for SVG"),
        ({**VECTOR, "target_mask": RASTER["target_mask"]}, "not target_mask"),
        ({**VECTOR, "target_classes": ["femur", "gone"]}, "has the class gone"),
        ({**RASTER, "target_mask": uri(half_mask((50, 50)))}, "same proportions"),
        ({"target_mask": RASTER["target_mask"]}, "need a response image"),
        ({**RASTER, "choices": CHOICES}, "not both"),
    ],
)
def test_ungradable_cards_are_refused(
    client: TestClient, deck: dict[str, Any], fields: dict[str, Any], message: str
) -> None:
    response = post(client, deck, **fields)
    assert response.status_code == 400
    assert message in response.text
    assert client.get(f"/api/cards?deck_id={deck['id']}").json() == []


def test_zone_can_be_corrected_alone(client: TestClient, deck: dict[str, Any]) -> None:
    card = make(client, deck, **RASTER)
    url = f"/api/cards/{card['id']}"
    inverted = Image.new("L", (100, 50), 255)
    inverted.paste(0, (0, 0, 50, 50))
    output = io.BytesIO()
    inverted.save(output, "PNG")
    fixed = client.patch(url, json={"target_mask": uri(output.getvalue())})
    assert fixed.status_code == 200, fixed.text
    assert click(client, card, {"x": 0.75, "y": 0.5})["is_correct"]

    # The old mask never grades a new picture.
    assert client.patch(url, json={"target": RASTER["target"]}).status_code == 400
    assert client.patch(url, json={"question": "Q2"}).json()["has_target"]
    swapped = client.patch(url, json=VECTOR).json()
    assert swapped["target_classes"] == ["femur"]
    assert client.patch(url, json={"target_classes": ["nope"]}).status_code == 400
    assert client.get(url).json()["target_classes"] == ["femur"]
    assert client.patch(url, json={"choices": CHOICES}).status_code == 400

    removed = client.patch(url, json={"target": ""}).json()
    assert (removed["has_target"], removed["target_classes"]) == (False, [])
    assert client.get(f"{url}/target").status_code == 404


def test_copy_perimeter_and_delete(
    client: TestClient, client_b: TestClient, deck: dict[str, Any]
) -> None:
    for fields in (RASTER, VECTOR):
        card = make(client, deck, target_alt="A leg", **fields)
        for path in ("target", "target/zones"):
            assert client.get(f"/api/cards/{card['id']}/{path}").status_code == 200
            assert client_b.get(f"/api/cards/{card['id']}/{path}").status_code == 404
    copied = client.post(f"/decks/{deck['id']}/copy", follow_redirects=False)
    copy_id = copied.headers["location"].split("?")[0].rsplit("/", 1)[1]
    raster, vector = client.get(f"/api/cards?deck_id={copy_id}").json()
    assert click(client, raster, {"x": 0.1, "y": 0.1})["is_correct"]
    assert (vector["target_classes"], vector["target_alt"]) == (["femur"], "A leg")
    assert client.delete(f"/api/cards/{raster['id']}").status_code == 204
    assert client.delete(f"/api/decks/{copy_id}").status_code == 204


def test_web_form(client: TestClient, deck: dict[str, Any]) -> None:
    form = {"question": "Q", "answer": "Femur", "deck_id": str(deck["id"])}
    files = {
        "target_file": ("a.png", picture(size=(200, 100)), "image/png"),
        "mask_file": ("m.png", half_mask(), "image/png"),
    }
    created = client.post(
        f"/decks/{deck['id']}/cards", data=form, files=files, follow_redirects=False
    )
    assert created.status_code == 303, created.text
    (card,) = client.get(f"/api/cards?deck_id={deck['id']}").json()
    assert card["has_target"]
    assert "/target/zones" in client.get(f"/decks/{deck['id']}").text

    update = f"/cards/{card['id']}/update"
    svg = {"target_file": ("a.svg", SVG, "image/svg+xml")}
    data = {**form, "target_classes": "femur  skull"}
    assert client.post(update, data=data, files=svg, follow_redirects=False).status_code == 303
    assert client.get(f"/api/cards/{card['id']}").json()["target_classes"] == ["femur", "skull"]
    assert client.post(update, data=data, follow_redirects=False).status_code == 303
    gone = client.post(update, data={**data, "remove_target": "on"}, follow_redirects=False)
    assert gone.status_code == 303
    assert not client.get(f"/api/cards/{card['id']}").json()["has_target"]


def test_agent_creates_and_corrects_a_click_card(client: TestClient, deck: dict[str, Any]) -> None:
    token = mcp_token(client)
    arguments = {"deck_id": deck["id"], "question": "Q", "answer": "Femur", **RASTER}
    card = mcp_tool(client, token, "create_card", arguments)
    assert card["has_target"] and "target_mask" not in card
    whole = Image.new("L", (100, 50), 255)
    whole.putpixel((0, 0), 0)
    output = io.BytesIO()
    whole.save(output, "PNG")
    patch = {"card_id": card["id"], "data": {"target_mask": uri(output.getvalue())}}
    mcp_tool(client, token, "update_card", patch)
    assert click(client, card, {"x": 0.9, "y": 0.5})["is_correct"]


def test_documented_mcp_example_works(client: TestClient, deck: dict[str, Any]) -> None:
    token = mcp_token(client)
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream"}
    request = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    listed = client.post("/mcp/", json=request, headers=headers).json()["result"]["tools"]
    (doc,) = [tool["description"] for tool in listed if tool["name"] == "create_card"]
    example = re.search(r"<svg.*?</svg>", doc, re.S)
    assert example
    fields = {
        "deck_id": deck["id"],
        "question": "Click the right atrium",
        "answer": "Right atrium",
        "target": uri(example[0].encode(), "image/svg+xml"),
        "target_classes": ["right-atrium"],
    }
    assert mcp_tool(client, token, "create_card", fields)["has_target"]


def test_choice_card_becomes_a_click_card(client: TestClient, deck: dict[str, Any]) -> None:
    card = make(client, deck, choices=CHOICES)
    patch = {"choices": [], "answer": "Femur", **VECTOR}
    changed = client.patch(f"/api/cards/{card['id']}", json=patch)
    assert changed.status_code == 200, changed.text
    assert (changed.json()["has_target"], changed.json()["choices"]) == (True, [])


def test_edit_form_is_not_boosted(client: TestClient, deck: dict[str, Any]) -> None:
    """htmx reads a boosted form's action once, before deck.js sets it to the card's URL."""
    page = client.get(f"/decks/{deck['id']}").text
    assert re.search(r'<form[^>]*hx-boost="false"[^>]*id="edit-card-form"', page)
