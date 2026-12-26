"""Ask for a password and print the APP_PASSWORD_HASH line for the .env file.

Usage:  python -m scripts.make_password_hash
"""

from getpass import getpass

from app.auth import hash_password


def main() -> None:
    password = getpass("New password: ")
    if len(password) < 12:
        raise SystemExit("Use at least 12 characters.")
    if password != getpass("Again: "):
        raise SystemExit("The two passwords are different.")
    print(f"APP_PASSWORD_HASH={hash_password(password)}")


if __name__ == "__main__":
    main()
