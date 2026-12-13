"""
Rate limiting for sensitive forms (scope §6 "Rate limiting & abuse protection").

The counts live in Django's cache, which settings.py stores in the database, so every server process
and every restart sees the same numbers (a limit kept in one process's memory could be dodged by
landing on another process). Each count expires on its own after its time window.
"""
from functools import wraps

from django.core.cache import cache
from django.shortcuts import render


def client_ip(request):
    """
    The visitor's IP address. On Render, requests come through a proxy that adds the real address to
    the end of X-Forwarded-For, so the last entry is the one the proxy saw (earlier ones can be faked).
    """
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if forwarded:
        return forwarded.split(",")[-1].strip()
    return request.META.get("REMOTE_ADDR", "unknown")


def hit(key, limit, window_seconds):
    """Count one attempt for this key. Returns True when the limit has been reached (refuse it)."""
    cache.add(key, 0, window_seconds)  # starts the window the first time only
    try:
        count = cache.incr(key)
    except ValueError:  # the window expired between add and incr
        cache.set(key, 1, window_seconds)
        count = 1
    return count > limit


def limit_posts(name, limit, window_seconds, message):
    """
    Decorator for a view: allow at most `limit` form submissions (POST) per visitor IP in the window.
    Viewing the page is never limited. When over the limit, show a friendly page with status 429.
    """
    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if request.method == "POST" and hit(f"rate:{name}:{client_ip(request)}", limit, window_seconds):
                return render(request, "rate_limited.html", {"message": message}, status=429)
            return view(request, *args, **kwargs)
        return wrapper
    return decorator
