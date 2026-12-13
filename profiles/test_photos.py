"""Profile photos on Cloudinary: checked before upload, replaced and removed cleanly, private to the owner."""
from io import BytesIO
from unittest import mock

import cloudinary
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from PIL import Image

from accounts.models import User
from audit.models import AuditLog

from . import photos


def image_file(fmt="PNG", name="me.png", size=(40, 40)):
    buffer = BytesIO()
    Image.new("RGB", size, "teal").save(buffer, fmt)
    return SimpleUploadedFile(name, buffer.getvalue(), content_type=f"image/{fmt.lower()}")


def fake_upload(file, public_id, folder, **kwargs):
    return {"public_id": f"{folder}/{public_id}", "version": 1765600000}


@override_settings(PROFILE_PHOTOS_ENABLED=True)
@mock.patch("profiles.photos.cloudinary.uploader.destroy")
@mock.patch("profiles.photos.cloudinary.uploader.upload", side_effect=fake_upload)
class ProfilePhotoTests(TestCase):
    def setUp(self):
        cloudinary.config(cloud_name="paysplit-test")  # only to build addresses; nothing is sent
        self.user = User.objects.create_user(email="ada@example.com", password="Str0ng-pass-2026",
                                             first_name="Ada", last_name="Obi")
        self.client.force_login(self.user)

    def post_photo(self, file):
        return self.client.post("/profile/", {"section": "photo", "photo": file})

    def test_upload_saves_the_photo_and_shows_it(self, upload, destroy):
        self.post_photo(image_file())
        self.user.refresh_from_db()
        self.assertTrue(self.user.photo_public_id.startswith("paysplit/profile-photos/"))
        self.assertEqual(upload.call_args.kwargs["transformation"][0]["crop"], "fill")
        page = self.client.get("/profile/")
        self.assertContains(page, "res.cloudinary.com/paysplit-test/image/upload/")
        self.assertContains(page, "Remove photo")
        self.assertTrue(AuditLog.objects.filter(details="Profile photo changed").exists())

    def test_a_new_photo_deletes_the_old_one(self, upload, destroy):
        self.post_photo(image_file())
        self.user.refresh_from_db()
        first = self.user.photo_public_id
        self.post_photo(image_file("JPEG", "me.jpg"))
        destroy.assert_called_once()
        self.assertEqual(destroy.call_args.args[0], first)

    def test_not_an_image_is_refused(self, upload, destroy):
        fake = SimpleUploadedFile("cv.png", b"%PDF-1.7 not really a picture", content_type="image/png")
        response = self.post_photo(fake)
        self.assertContains(self.client.get(response.url), "not a photo we can read")
        upload.assert_not_called()

    def test_wrong_format_is_refused(self, upload, destroy):
        self.post_photo(image_file("GIF", "me.gif"))
        upload.assert_not_called()

    def test_too_big_is_refused(self, upload, destroy):
        big = image_file()
        big.size = photos.MAX_BYTES + 1
        with self.assertRaisesMessage(photos.PhotoError, "over 5 MB"):
            photos.check_image(big)

    def test_remove_photo(self, upload, destroy):
        self.post_photo(image_file())
        self.client.post("/profile/", {"section": "photo_remove"})
        self.user.refresh_from_db()
        self.assertEqual(self.user.photo_public_id, "")
        destroy.assert_called_once()
        self.assertContains(self.client.get("/profile/"), "Upload photo")

    def test_closing_the_account_deletes_the_photo(self, upload, destroy):
        self.post_photo(image_file())
        self.client.post("/profile/close/", {"password": "Str0ng-pass-2026"})
        self.user.refresh_from_db()
        self.assertIsNotNone(self.user.closed_at)
        self.assertEqual(self.user.photo_public_id, "")
        destroy.assert_called_once()

    def test_upload_failure_keeps_the_initials(self, upload, destroy):
        upload.side_effect = Exception("Cloudinary down")
        response = self.post_photo(image_file())
        self.assertContains(self.client.get(response.url), "could not upload your photo")
        self.user.refresh_from_db()
        self.assertEqual(self.user.photo_public_id, "")


@override_settings(PROFILE_PHOTOS_ENABLED=False)
class PhotosSwitchedOffTests(TestCase):
    def test_no_upload_form_and_initials_shown(self):
        user = User.objects.create_user(email="bo@example.com", password="Str0ng-pass-2026", first_name="Bo", last_name="Ka")
        self.client.force_login(user)
        page = self.client.get("/profile/")
        self.assertNotContains(page, "Upload photo")
        self.assertContains(page, ">BK<")
