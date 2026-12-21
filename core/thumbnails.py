from functools import lru_cache
from io import BytesIO
from urllib.parse import urlsplit
from urllib.request import urlopen

from PIL import Image, ImageOps


@lru_cache(maxsize=128)
def fetch_thumbnail(url: str) -> Image.Image:
    if urlsplit(url).scheme != "https":
        raise ValueError("Insecure thumbnail URL")
    max_bytes = 2 * 1024 * 1024
    with urlopen(url, timeout=4) as response:
        data = response.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError("Thumbnail is too large")

    with Image.open(BytesIO(data)) as image:
        return ImageOps.fit(image.convert("RGB"), (96, 96), Image.Resampling.LANCZOS)
