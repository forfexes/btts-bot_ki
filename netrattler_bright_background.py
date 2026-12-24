from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from PIL import Image, ImageChops

VERSION = 'owner-bright-stadium-20261224'
PATH = Path(__file__).resolve().parent/'assets/premium_master/netrattler_combo_stadium_20261224.png'
DIGEST = '1246b80eeae7cfa87ada45bf0885ef7a49f4aed741687654734e2d0177dcbcd9'
HEADER=(0,0,1122,248)
_active=ContextVar('netrattler_card_background',default=None)

def active():
    return _active.get()==VERSION

@contextmanager
def background(version):
    if version not in (None, VERSION):
        raise ValueError('Unknown card background version')
    token=_active.set(version)
    try:
        yield
    finally:
        _active.reset(token)

def load_bright_master(path=PATH,digest=DIGEST):
    from netrattler_stadium_portrait import load_master
    raw=Path(path).read_bytes()
    if sha256(raw).hexdigest()!=digest:
        raise ValueError('combo_stadium_master_sha256_mismatch')
    with Image.open(BytesIO(raw)) as src:
        if src.format!='PNG' or src.size!=(1122,1402):
            raise ValueError('combo_stadium_master_dimensions_mismatch')
        im=src.convert('RGB')
    if ImageChops.difference(im.crop(HEADER),load_master().crop(HEADER)).getbbox():
        raise ValueError('combo_stadium_owner_masthead_mismatch')
    return im.convert('RGBA')
