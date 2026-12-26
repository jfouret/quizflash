"""Card images, stored in the database as base64 data URIs.

Every image is rewritten before it is stored: rasters are downscaled and re-encoded,
and nothing but the picture is kept (no EXIF, GPS position, XMP, colour profile,
comment or editor data).
"""

import base64
import binascii
import io
import re
from xml.etree import ElementTree

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import fromstring
from PIL import Image, ImageCms, ImageOps, ImageSequence

# What is stored. Input may be larger, since a raster shrinks on the way in.
MAX_MEDIA_BYTES = 1024 * 1024
MAX_INPUT_BYTES = 10 * 1024 * 1024
# Base64 grows by a third; the margin covers the `data:...;base64,` prefix.
MAX_INPUT_CHARS = MAX_INPUT_BYTES * 4 // 3 + 64
MAX_SIDE = 1600
# Above an 8k photo; counted over every frame, so a small file cannot exhaust memory.
MAX_PIXELS = 50_000_000
QUALITIES = (85, 70, 50)

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
XML_NS = "http://www.w3.org/XML/1998/namespace"
ElementTree.register_namespace("", SVG_NS)
ElementTree.register_namespace("xlink", XLINK_NS)


def sniff(data: bytes) -> str | None:
    """MIME type read from the content, for the formats a card accepts."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    if b"<svg" in data:
        return "image/svg+xml"
    return None


def decode(uri: str) -> tuple[str, bytes]:
    """MIME type and bytes of an image data URI."""
    header, _, payload = uri.partition(",")
    try:
        data = base64.b64decode(payload, validate=True)
    except binascii.Error:
        raise ValueError("media must be a base64 data URI") from None
    mime = sniff(data)
    if mime is None or header != f"data:{mime};base64":
        raise ValueError(
            "media must be a data:image/(png|jpeg|gif|webp|svg+xml);base64 URI matching its content"
        )
    return mime, data


def encode(data: bytes) -> str:
    """Data URI for uploaded bytes; validation happens in `decode`."""
    return f"data:{sniff(data)};base64,{base64.b64encode(data).decode()}"


def clean(uri: str) -> str:
    """The data URI to store: smaller, and stripped of everything but the picture."""
    mime, data = decode(uri)
    if len(data) > MAX_INPUT_BYTES:
        raise ValueError("media exceeds 10 MB")
    data = _clean_svg(data) if mime == "image/svg+xml" else _clean_raster(data)
    if len(data) > MAX_MEDIA_BYTES:
        raise ValueError("media is still over 1 MB once compressed")
    return encode(data)


def _frames(data: bytes) -> tuple[list[Image.Image], int]:
    """Cleaned frames (a still picture has one) and the animation's loop count."""
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.width * image.height * getattr(image, "n_frames", 1) > MAX_PIXELS:
                raise ValueError("media has too many pixels")
            frames = [_clean_frame(frame) for frame in ImageSequence.Iterator(image)]
            return frames, image.info.get("loop", 1)
    except ValueError:
        raise
    except Exception as exc:  # Pillow raises many unrelated types on damaged files.
        raise ValueError("media is not a readable image") from exc


def _clean_raster(data: bytes) -> bytes:
    """Re-encode as WebP, which keeps transparency and animation."""
    frames, loop = _frames(data)
    durations = [frame.info.pop("duration", 100) for frame in frames]
    for quality in QUALITIES:
        output = io.BytesIO()
        animation = (
            {"save_all": True, "append_images": frames[1:], "duration": durations, "loop": loop}
            if len(frames) > 1
            else {}
        )
        frames[0].save(output, "WEBP", quality=quality, exif=b"", xmp=b"", **animation)
        if output.tell() <= MAX_MEDIA_BYTES:
            break
    return output.getvalue()


def _clean_frame(frame: Image.Image) -> Image.Image:
    """An upright, downscaled sRGB copy that carries no metadata."""
    frame.load()
    duration = frame.info.get("duration", 100)
    profile = frame.info.get("icc_profile")
    image = ImageOps.exif_transpose(frame)  # The orientation tag is about to be lost.
    if profile and image.mode in ("RGB", "RGBA", "CMYK"):
        try:
            # Convert the colours, so that the profile itself need not be kept.
            converted = ImageCms.profileToProfile(
                image,
                ImageCms.ImageCmsProfile(io.BytesIO(profile)),
                ImageCms.createProfile("sRGB"),
                outputMode="RGBA" if image.mode == "RGBA" else "RGB",
            )
            image = converted or image
        except ImageCms.PyCMSError:
            pass  # An unusable profile is dropped like the rest.
    image = image.convert("RGBA" if image.has_transparency_data else "RGB")
    image.thumbnail((MAX_SIDE, MAX_SIDE))
    image.info = {"duration": duration}
    return image


def _clean_svg(data: bytes) -> bytes:
    """Keep the drawing only: no comment, metadata, description or editor attribute."""
    if len(data) > MAX_MEDIA_BYTES:
        raise ValueError("SVG media exceeds 1 MB")
    try:
        # The parser already drops comments, processing instructions and the DOCTYPE.
        root = fromstring(data)
    except DefusedXmlException:
        raise ValueError("SVG media cannot declare entities") from None
    except ElementTree.ParseError as exc:
        raise ValueError("media is not a readable SVG") from exc
    if root.tag != f"{{{SVG_NS}}}svg":
        raise ValueError("SVG media needs an <svg xmlns='http://www.w3.org/2000/svg'> root")
    _clean_element(root)
    return ElementTree.tostring(root)


def _clean_element(element: ElementTree.Element) -> None:
    for name in list(element.attrib):
        namespace = name[1:].split("}")[0] if name.startswith("{") else ""
        if namespace not in ("", XLINK_NS, XML_NS) or name.startswith("data-"):
            del element.attrib[name]
        elif name.rsplit("}", 1)[-1] == "href":
            value = element.attrib[name].strip()
            if value.startswith("data:"):
                # An embedded photo carries its own EXIF data.
                element.attrib[name] = clean(value)
            elif not value.startswith("#"):
                del element.attrib[name]  # A path or URL: never loaded through <img>.
    if element.tag == f"{{{SVG_NS}}}style" and element.text:
        element.text = re.sub(r"/\*.*?\*/", "", element.text, flags=re.S)
    for child in list(element):
        drop = tuple(f"{{{SVG_NS}}}{name}" for name in ("metadata", "title", "desc"))
        if not child.tag.startswith(f"{{{SVG_NS}}}") or child.tag in drop:
            # Text that followed the removed element belongs to the parent: keep it.
            _keep_tail(element, child)
            element.remove(child)
        else:
            _clean_element(child)


def _keep_tail(parent: ElementTree.Element, child: ElementTree.Element) -> None:
    tail = child.tail or ""
    index = list(parent).index(child)
    if index:
        previous = parent[index - 1]
        previous.tail = (previous.tail or "") + tail
    else:
        parent.text = (parent.text or "") + tail


# --- Response images ----------------------------------------------------------
# A card answered by a click. The right zone is the white part of a mask (raster)
# or the shapes of some classes (SVG).

SVG_SHAPES = ("path", "rect", "circle", "ellipse", "line", "polyline", "polygon")
SVG_SIDE = 800
SVG_GEOMETRY = frozenset(
    "viewBox preserveAspectRatio width height x y x1 y1 x2 y2 cx cy r rx ry d points"
    " transform fill-rule stroke-width".split()
)


def clean_target(uri: str) -> str:
    """A response image to store. An SVG also gets a definite size and a viewBox.

    Without a size, a browser may show the picture at zero width; without a viewBox, the
    zones laid over it would not scale with it.
    """
    uri = clean(uri)
    mime, data = decode(uri)
    if mime != "image/svg+xml":
        return uri
    root = fromstring(data)
    size = [
        re.fullmatch(r"\s*(\d*\.?\d+)(?:px)?\s*", root.get(name, ""))
        for name in ("width", "height")
    ]
    box = [float(n) for n in re.findall(r"-?\d*\.?\d+(?:[eE][-+]?\d+)?", root.get("viewBox", ""))]
    if size[0] and size[1]:
        width, height = float(size[0][1]), float(size[1][1])
    elif len(box) == 4:
        width, height = box[2:]
    else:
        raise ValueError("an SVG response image needs a viewBox")
    if width <= 0 or height <= 0:
        raise ValueError("an SVG response image cannot be empty")
    if len(box) != 4:
        root.set("viewBox", f"0 0 {width:g} {height:g}")
    # One display size for all, large enough to tap; the page shrinks it when needed.
    scale = SVG_SIDE / max(width, height)
    root.set("width", f"{width * scale:g}")
    root.set("height", f"{height * scale:g}")
    return encode(ElementTree.tostring(root))


def clean_mask(uri: str) -> str:
    """A black and white PNG: white is the right zone, transparent counts as black."""
    mime, data = decode(uri)
    if mime == "image/svg+xml":
        raise ValueError("target_mask must be a PNG, JPEG, WebP or GIF image")
    if len(data) > MAX_INPUT_BYTES:
        raise ValueError("target_mask exceeds 10 MB")
    frame = _frames(data)[0][0].convert("RGBA")
    flat = Image.alpha_composite(Image.new("RGBA", frame.size, "black"), frame).convert("L")
    mask = flat.point(lambda level: 255 if level >= 128 else 0).convert("1")
    if len(mask.getcolors() or []) < 2:
        raise ValueError("target_mask needs both white (the right zone) and black")
    output = io.BytesIO()
    mask.save(output, "PNG", optimize=True)
    return encode(output.getvalue())


def svg_zones(data: bytes) -> bytes:
    """The bare shapes of an SVG, safe to put in a page, with classes as `data-zone`.

    Rebuilt from an allowlist: no script, style, link, id or text can come through, and
    the classes are renamed so that they never meet the application's own stylesheet.
    """
    zones = _zone(fromstring(data))
    # The page stretches the layer over the picture.
    zones.attrib.pop("width", None)
    zones.attrib.pop("height", None)
    return ElementTree.tostring(zones)


def _zone(element: ElementTree.Element) -> ElementTree.Element:
    copy = ElementTree.Element(
        element.tag, {k: v for k, v in element.attrib.items() if k in SVG_GEOMETRY}
    )
    if element.get("class"):
        copy.set("data-zone", " ".join(element.get("class", "").split()))
    for child in element:
        name = child.tag.removeprefix(f"{{{SVG_NS}}}")
        if child.get("display") == "none" or child.get("visibility") == "hidden":
            continue
        if name in SVG_SHAPES or name in ("svg", "g"):
            zone = _zone(child)
            if name in SVG_SHAPES or len(zone):  # A group without a shape is no zone.
                copy.append(zone)
    return copy


def check_target(target: str, mask: str, classes: list[str]) -> None:
    """Refuse a response image that could not be graded."""
    if not target:
        if mask or classes:
            raise ValueError("target_mask and target_classes need a response image (target)")
        return
    mime, data = decode(target)
    if mime == "image/svg+xml":
        if mask:
            raise ValueError("an SVG response image takes target_classes, not target_mask")
        if not classes:
            raise ValueError("an SVG response image needs target_classes")
        drawn = fromstring(svg_zones(data)).iter()
        missing = set(classes).difference(*(node.get("data-zone", "").split() for node in drawn))
        if missing:
            raise ValueError(f"no shape of the SVG has the class {', '.join(sorted(missing))}")
        return
    if classes:
        raise ValueError("target_classes are for SVG; this response image takes target_mask")
    if not mask:
        raise ValueError("this response image needs a target_mask")
    with Image.open(io.BytesIO(data)) as image, Image.open(io.BytesIO(decode(mask)[1])) as zone:
        ratio = (image.width * zone.height) / (image.height * zone.width)
    if not 0.99 <= ratio <= 1.01:
        raise ValueError("target_mask must have the same proportions as the response image")


def zones(target: str, mask: str) -> tuple[str, bytes]:
    """MIME type and bytes of what shows the zones: the mask, or the shapes of an SVG."""
    if mask:
        return decode(mask)
    mime, data = decode(target)
    return mime, svg_zones(data)


def mask_hit(mask: str, x: float, y: float) -> bool:
    """Whether a point, in fractions of the width and height, is in the white part."""
    with Image.open(io.BytesIO(decode(mask)[1])) as zone:
        column = min(int(x * zone.width), zone.width - 1)
        row = min(int(y * zone.height), zone.height - 1)
        return bool(zone.getpixel((column, row)))
