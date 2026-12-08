"""Обмеження декодування та захист приватного файлового шляху."""
from io import BytesIO
import os
import pytest
from PIL import Image
from pasture_db.api_errors import ApiError
from pasture_db.photo_storage import LocalPhotoStore, validate_image


@pytest.mark.parametrize("key",["../secret","/absolute","C:\\private\\secret","a.bin/..","0"*32+".bin:stream"])
def test_storage_key_cannot_escape_private_root(tmp_path,key):
    with pytest.raises(ApiError) as caught:
        LocalPhotoStore(tmp_path/"photos").read(key,1,"0"*64)
    assert caught.value.status==503
    assert not (tmp_path/"photos").exists()


def test_hardlink_and_directory_are_not_served(tmp_path):
    root=tmp_path/"photos"
    root.mkdir()
    original=tmp_path/"private-source"
    original.write_bytes(b"hidden")
    linked=root/("a"*32+".bin")
    os.link(original,linked)
    with pytest.raises(ApiError):
        LocalPhotoStore(root).read(linked.name,6,"0"*64)
    folder=root/("b"*32+".bin")
    folder.mkdir()
    with pytest.raises(ApiError):
        LocalPhotoStore(root).read(folder.name,6,"0"*64)


def test_configuration_rejects_unignored_repository_path():
    from pathlib import Path
    import secrets
    from pasture_db.web_config import WebSettings
    from pasture_db.config import ConfigurationError
    project=Path(__file__).resolve().parents[1]
    with pytest.raises(ConfigurationError):
        WebSettings(secrets.token_urlsafe(48),photo_storage_root=project/"unsafe-public-files")
    with pytest.raises(ConfigurationError):
        WebSettings(secrets.token_urlsafe(48),photo_storage_root=project/"photos"/".."/"src")


def test_image_pixel_and_animation_limits(monkeypatch):
    import pasture_db.photo_storage as module
    buffer=BytesIO()
    Image.new("RGB",(10,10)).save(buffer,format="PNG")
    monkeypatch.setattr(module,"MAX_PHOTO_PIXELS",99)
    with pytest.raises(ApiError) as caught:
        validate_image(buffer.getvalue(),"image/png")
    assert caught.value.code=="PHOTO_IMAGE_LIMIT"
    monkeypatch.setattr(module,"MAX_PHOTO_PIXELS",20_000_000)
    buffer=BytesIO()
    Image.new("RGB",(4,4)).save(buffer,format="PNG",save_all=True,append_images=[Image.new("RGB",(4,4),"red")])
    with pytest.raises(ApiError) as caught:
        validate_image(buffer.getvalue(),"image/png")
    assert caught.value.code=="PHOTO_IMAGE_LIMIT"


@pytest.mark.parametrize("format",["PNG","JPEG"])
def test_truncated_and_gps_images_are_rejected(format):
    buffer=BytesIO()
    image=Image.new("RGB",(4,4))
    image.save(buffer,format=format)
    mime="image/png" if format=="PNG" else "image/jpeg"
    with pytest.raises(ApiError):
        validate_image(buffer.getvalue()[:len(buffer.getvalue())//2],mime)
    exif=Image.Exif()
    exif[34853]={1:"N",2:(49.0,0.0,0.0)}
    buffer=BytesIO()
    image.save(buffer,format=format,exif=exif)
    with pytest.raises(ApiError) as caught:
        validate_image(buffer.getvalue(),mime)
    assert caught.value.code=="PHOTO_GPS_METADATA"
