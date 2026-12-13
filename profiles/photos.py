"""
Profile photos, stored on Cloudinary.

Render's free plan wipes its disk on every deploy, so uploaded files cannot live on the server. The photo
is checked here first (a real JPEG, PNG or WebP, at most 5 MB), then sent to Cloudinary, which crops it to
a square around the face and keeps a 512 x 512 copy. Only the photo's id and version are saved on the user.
Each photo gets a random id, so its address cannot be guessed from the user's name or email.
"""
import uuid

import cloudinary.uploader
import cloudinary.utils
from django.conf import settings
from PIL import Image, UnidentifiedImageError

MAX_BYTES = 5 * 1024 * 1024
ALLOWED_FORMATS = {"JPEG": "JPG", "PNG": "PNG", "WEBP": "WebP"}
FOLDER = "paysplit/profile-photos"


class PhotoError(Exception):
    """The photo cannot be used; the message is safe to show to the user."""


def enabled():
    return settings.PROFILE_PHOTOS_ENABLED


def check_image(file):
    """Refuse anything that is not a real JPEG, PNG or WebP image of 5 MB or less."""
    if file.size > MAX_BYTES:
        raise PhotoError("That photo is over 5 MB. Please choose a smaller one.")
    try:
        with Image.open(file) as image:
            kind = image.format
            image.verify()  # reads the whole file: a renamed or broken file fails here
    except (UnidentifiedImageError, OSError, SyntaxError):
        raise PhotoError("That file is not a photo we can read. Use a JPG, PNG or WebP image.")
    finally:
        file.seek(0)
    if kind not in ALLOWED_FORMATS:
        raise PhotoError("Use a JPG, PNG or WebP image.")


def upload_photo(user, file):
    """Check the photo, send it to Cloudinary, save its id on the user and delete the old one."""
    if not enabled():
        raise PhotoError("Photo uploads are not available right now.")
    check_image(file)
    try:
        result = cloudinary.uploader.upload(
            file,
            public_id=uuid.uuid4().hex,
            folder=FOLDER,
            resource_type="image",
            # Stored already cropped to a square around the face and shrunk, so no large original is kept
            transformation=[{"width": 512, "height": 512, "crop": "fill", "gravity": "face"}],
        )
    except Exception:  # Cloudinary unreachable, wrong key, or refused the file
        raise PhotoError("We could not upload your photo right now. Please try again.")
    old = user.photo_public_id
    user.photo_public_id, user.photo_version = result["public_id"], result.get("version")
    user.save(update_fields=["photo_public_id", "photo_version"])
    if old:
        _delete(old)


def remove_photo(user):
    """Delete the user's photo from Cloudinary and go back to their initials."""
    old = user.photo_public_id
    user.photo_public_id, user.photo_version = "", None
    user.save(update_fields=["photo_public_id", "photo_version"])
    if old:
        _delete(old)


def _delete(public_id):
    if not enabled():
        return
    try:
        cloudinary.uploader.destroy(public_id, resource_type="image", invalidate=True)
    except Exception:
        pass  # the user's record is already updated; an orphaned photo is harmless


def photo_url(user, size=96):
    """The address of the user's photo at the given size (square), or "" when they have none."""
    if not user or not getattr(user, "photo_public_id", "") or not enabled():
        return ""
    url, _ = cloudinary.utils.cloudinary_url(
        user.photo_public_id, version=user.photo_version, secure=True,
        width=size * 2, height=size * 2, crop="fill", gravity="face",  # twice the size for sharp screens
        fetch_format="auto", quality="auto",
    )
    return url
