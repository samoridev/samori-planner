"""Single-user login: one password, stored only as a scrypt hash.

Hash format: scrypt:<n>:<r>:<p>:<salt base64>:<hash base64>
Create one with:  python -m scripts.make_password_hash
"""

import base64
import hashlib
import hmac
import secrets

from fastapi import HTTPException, Request, status

N, R, P = 2**14, 8, 1


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=N, r=R, p=P)
    b64 = base64.b64encode
    return f"scrypt:{N}:{R}:{P}:{b64(salt).decode()}:{b64(digest).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt_b64, hash_b64 = stored.split(":")
        if scheme != "scrypt":
            return False
        expected = base64.b64decode(hash_b64)
        digest = hashlib.scrypt(
            password.encode(),
            salt=base64.b64decode(salt_b64),
            n=int(n),
            r=int(r),
            p=int(p),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest, expected)


def is_logged_in(request: Request) -> bool:
    return request.session.get("auth") is True


def require_page_login(request: Request) -> None:
    """For HTML pages: send a visitor who is not logged in to the login page.

    HTMX requests get a header instead, so the whole page goes to the login page
    rather than the login form appearing inside a card.
    """
    if is_logged_in(request):
        return
    if request.headers.get("HX-Request") == "true":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, headers={"HX-Redirect": "/app/login"})
    raise HTTPException(status_code=status.HTTP_303_SEE_OTHER, headers={"Location": "/app/login"})


def require_api_login(request: Request) -> None:
    """For JSON endpoints: answer 401 instead of redirecting."""
    if not is_logged_in(request):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED)
