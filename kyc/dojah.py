"""
Dojah adapter (https://docs.dojah.io). Every request sends the App ID and the secret key as headers.

- check_identity: BVN Validate (GET /api/v1/kyc/bvn) or NIN Lookup (GET /api/v1/kyc/nin)
- check_selfie: Liveness Check (POST /api/v1/ml/liveness), then BVN/NIN with selfie
  (POST /api/v1/kyc/{bvn|nin}/verify), which matches the face against the ID's photo

The ID number and the selfie are sent to Dojah only; they are never logged or stored here.
"""
import requests
from django.conf import settings

from .provider import IdentityNotFound, SelfieResult, VerificationError, VerificationProvider

TIMEOUT_SECONDS = 30
LIVENESS_PASS_MARK = 50  # Dojah: a liveness probability above 50 means a live person
FACE_MATCH_PASS_MARK = 80  # minimum confidence for the face to count as a match


class DojahProvider(VerificationProvider):
    name = "dojah"

    def __init__(self):
        self.base_url = settings.DOJAH_BASE_URL.rstrip("/")
        self.headers = {"AppId": settings.DOJAH_APP_ID, "Authorization": settings.DOJAH_SECRET_KEY}

    def _call(self, method, path, **kwargs):
        if not self.headers["AppId"] or not self.headers["Authorization"]:
            raise VerificationError("The verification provider is not configured.")
        try:
            response = requests.request(
                method, f"{self.base_url}{path}", headers=self.headers, timeout=TIMEOUT_SECONDS, **kwargs
            )
            body = response.json()
        except (requests.RequestException, ValueError) as error:
            raise VerificationError("The verification provider could not be reached.") from error
        return response.status_code, body

    def check_identity(self, id_type, number):
        path = "/api/v1/kyc/bvn" if id_type == "bvn" else "/api/v1/kyc/nin"
        status, body = self._call("GET", path, params={id_type: number})
        if status == 200 and body.get("entity"):
            return
        if status in (400, 404):
            raise IdentityNotFound()
        raise VerificationError("The identity check failed. Please try again.")

    def check_selfie(self, id_type, number, image_base64):
        status, body = self._call("POST", "/api/v1/ml/liveness", json={"image": image_base64})
        if status != 200 or "entity" not in body:
            raise VerificationError("The liveness check failed. Please try again.")
        liveness = body["entity"].get("liveness", {})
        score = float(liveness.get("liveness_probability") or 0)
        # Some responses give the probability as 0-1, others as 0-100
        score = score * 100 if score <= 1 else score
        is_live = bool(liveness.get("liveness_check")) and score > LIVENESS_PASS_MARK

        status, body = self._call(
            "POST", f"/api/v1/kyc/{id_type}/verify", json={id_type: number, "selfie_image": image_base64}
        )
        if status in (400, 404):
            raise IdentityNotFound()
        if status != 200 or "entity" not in body:
            raise VerificationError("The face match failed. Please try again.")
        selfie = body["entity"].get("selfie_verification") or {}
        confidence = float(selfie.get("confidence_value") or 0)
        face_matches = bool(selfie.get("match")) and confidence >= FACE_MATCH_PASS_MARK
        return SelfieResult(
            is_live=is_live, liveness_score=round(score, 2), face_matches=face_matches, match_confidence=round(confidence, 2)
        )
