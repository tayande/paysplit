"""{% photo_url person 96 %}: the address of someone's profile photo, or "" (see profiles/photos.py)."""
from django import template

from profiles.photos import photo_url as build_photo_url

register = template.Library()


@register.simple_tag
def photo_url(person, size=96):
    return build_photo_url(person, size)
