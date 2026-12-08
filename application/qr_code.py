"""QR code generation utility for public business URLs."""

import base64
from io import BytesIO

import qrcode  # type: ignore[import-untyped]
from qrcode.image.styledpil import StyledPilImage  # type: ignore[import-untyped]
from qrcode.image.styles.colormasks import SolidFillColorMask  # type: ignore[import-untyped]
from qrcode.image.styles.moduledrawers import RoundedModuleDrawer  # type: ignore[import-untyped]


def generate_qr_code(data: str, *, box_size: int = 10, border: int = 4) -> str:
    """Generate a QR code as a base64-encoded PNG data URI.

    Args:
        data: The data to encode in the QR code (typically a URL).
        box_size: Size of each box in pixels.
        border: Number of boxes for the border.

    Returns:
        A data URI string (data:image/png;base64,...) suitable for <img src>.
    """
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=box_size,
        border=border,
    )
    qr.add_data(data)
    qr.make(fit=True)

    img = qr.make_image(
        image_factory=StyledPilImage,
        module_drawer=RoundedModuleDrawer(),
        color_mask=SolidFillColorMask(back_color=(255, 255, 255), front_color=(20, 99, 255)),
    )

    buffered = BytesIO()
    img.save(buffered, format="PNG")
    img_base64 = base64.b64encode(buffered.getvalue()).decode("ascii")
    return f"data:image/png;base64,{img_base64}"


def generate_qr_code_svg(data: str, *, box_size: int = 10, border: int = 4) -> str:
    """Generate a QR code as an SVG string.

    Args:
        data: The data to encode in the QR code.
        box_size: Size of each box in pixels.
        border: Number of boxes for the border.

    Returns:
        An SVG string suitable for inline embedding or download.
    """
    from qrcode.image.svg import SvgPathImage  # type: ignore[import-untyped]

    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=box_size,
        border=border,
        image_factory=SvgPathImage,
    )
    qr.add_data(data)
    qr.make(fit=True)

    img = qr.make_image()
    from io import StringIO

    output = StringIO()
    img.save(output)
    return output.getvalue()
