"""
The verification port: what PaySplit needs from any identity-verification provider (scope Appendix B).

Views and models only talk to `VerificationProvider`; the Dojah adapter (dojah.py) sits behind it,
and router.py picks the provider for a user's country. Results are mapped to one internal shape.
"""
from dataclasses import dataclass


class VerificationError(Exception):
    """The provider could not be reached or gave an unexpected answer. Safe to try again later."""


class IdentityNotFound(Exception):
    """The provider has no record for this BVN or NIN."""


@dataclass
class SelfieResult:
    is_live: bool  # a real person was in front of the camera
    liveness_score: float  # 0-100
    face_matches: bool  # the face matches the photo on the BVN/NIN record
    match_confidence: float  # 0-100


class VerificationProvider:
    name = ""

    def check_identity(self, id_type, number):
        """Confirm a BVN or NIN exists. Raises IdentityNotFound or VerificationError."""
        raise NotImplementedError

    def check_selfie(self, id_type, number, image_base64):
        """Liveness plus a face match against the ID's photo. Returns SelfieResult."""
        raise NotImplementedError
