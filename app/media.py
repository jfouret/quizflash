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


def _clean_raster(data: bytes) -> bytes:
    """Re-encode as WebP, which keeps transparency and animation."""
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.width * image.height * getattr(image, "n_frames", 1) > MAX_PIXELS:
                raise ValueError("media has too many pixels")
            frames = [_clean_frame(frame) for frame in ImageSequence.Iterator(image)]
            durations = [frame.info.pop("duration", 100) for frame in frames]
            loop = image.info.get("loop", 1)
    except ValueError:
        raise
    except Exception as exc:  # Pillow raises many unrelated types on damaged files.
        raise ValueError("media is not a readable image") from exc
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
