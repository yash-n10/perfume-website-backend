from datetime import datetime, timedelta, timezone
import logging
import secrets
import smtplib

import sqlite3

try:
    import psycopg
    from psycopg.errors import UniqueViolation
except ImportError:
    psycopg = None
    UniqueViolation = sqlite3.IntegrityError


from fastapi import APIRouter, Depends, HTTPException, status
from app.config import settings

from app.database import get_connection
from app.email_service import send_otp_email
from app.schemas import (
    AuthResponse,
    LoginRequest,
    OtpSendRequest,
    OtpSendResponse,
    OtpVerifyRequest,
    OtpVerifyResponse,
    PasswordResetRequest,
    SignupRequest,
    UserResponse,
)
from app.security import (
    create_access_token,
    get_current_user,
    hash_otp,
    hash_password,
    verify_password,
)


logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/auth", tags=["auth"])


def normalize_email(email: str) -> str:
    return email.strip().lower()


def _as_utc(value: datetime | str) -> datetime:
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _issue_otp(email: str, purpose: str = "verification") -> None:
    code = f"{secrets.randbelow(10_000):04d}"
    otp_digest = hash_otp(code)
    now = datetime.now(timezone.utc)

    with get_connection() as connection:
        sent_rows = connection.execute(
            "SELECT created_at FROM email_otps WHERE lower(email) = %s",
            (email,),
        ).fetchall()
        recent_sends = [
            _as_utc(row["created_at"])
            for row in sent_rows
            if now - _as_utc(row["created_at"]) < timedelta(hours=1)
        ]
        if len(recent_sends) >= 5:
            raise HTTPException(status_code=429, detail="OTP send limit reached. Try again later.")

        if recent_sends:
            elapsed = (now - max(recent_sends)).total_seconds()
            remaining = settings.otp_resend_cooldown_seconds - int(elapsed)
            if remaining > 0:
                raise HTTPException(
                    status_code=429,
                    detail=f"Please wait {remaining} seconds before requesting another code.",
                    headers={"Retry-After": str(remaining)},
                )

        row = connection.execute(
            """
            INSERT INTO email_otps (email, otp_hash, expires_at)
            VALUES (%s, %s, %s)
            RETURNING id
            """,
            (email, otp_digest, now + timedelta(minutes=settings.otp_expiration_minutes)),
        ).fetchone()
        challenge_id = row["id"]

    try:
        send_otp_email(email, code, purpose)
    except (OSError, RuntimeError, smtplib.SMTPException):
        logger.exception("Could not send email verification code")
        with get_connection() as connection:
            connection.execute("DELETE FROM email_otps WHERE id = %s", (challenge_id,))
        raise HTTPException(status_code=503, detail="Could not send the verification email.")


@router.post("/send-otp", response_model=OtpSendResponse)
def send_otp(payload: OtpSendRequest) -> OtpSendResponse:
    email = normalize_email(str(payload.email))

    with get_connection() as connection:
        existing_user = connection.execute(
            "SELECT id FROM users WHERE lower(email) = %s",
            (email,),
        ).fetchone()
        if existing_user:
            raise HTTPException(
                status_code=409,
                detail="This email is already registered. Please log in instead.",
            )

    _issue_otp(email)

    return OtpSendResponse(
        message="Verification code sent.",
        expires_in_seconds=settings.otp_expiration_minutes * 60,
    )


@router.post("/verify-otp", response_model=OtpVerifyResponse)
def verify_otp(payload: OtpVerifyRequest) -> OtpVerifyResponse:
    email = normalize_email(str(payload.email))
    otp_digest = hash_otp(payload.code)
    is_invalid = False

    with get_connection() as connection:
        challenge = connection.execute(
            """
            SELECT id, otp_hash, expires_at, verified_at, attempts
            FROM email_otps
            WHERE lower(email) = %s
            ORDER BY created_at DESC
            LIMIT 1
            FOR UPDATE
            """,
            (email,),
        ).fetchone()

        if challenge is None or _as_utc(challenge["expires_at"]) <= datetime.now(timezone.utc):
            raise HTTPException(status_code=400, detail="Code is invalid or expired.")
        if challenge["verified_at"] is not None:
            return OtpVerifyResponse(verified=True)
        if challenge["attempts"] >= settings.otp_max_attempts:
            raise HTTPException(status_code=429, detail="Too many incorrect attempts. Request a new code.")

        if secrets.compare_digest(challenge["otp_hash"].strip(), otp_digest):
            connection.execute(
                "UPDATE email_otps SET verified_at = %s WHERE id = %s",
                (datetime.now(timezone.utc), challenge["id"]),
            )
        else:
            connection.execute(
                "UPDATE email_otps SET attempts = attempts + 1 WHERE id = %s",
                (challenge["id"],),
            )
            is_invalid = True

    if is_invalid:
        raise HTTPException(status_code=400, detail="Code is invalid or expired.")
    return OtpVerifyResponse(verified=True)


@router.post("/signup", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
def signup(payload: SignupRequest) -> AuthResponse:
    email = normalize_email(str(payload.email))
    name = payload.name.strip()
    phone = payload.phone.strip()
    if not name or not phone:
        raise HTTPException(status_code=422, detail="Name and phone are required.")

    try:
        with get_connection() as connection:
            existing_user = connection.execute(
                "SELECT id FROM users WHERE lower(email) = %s",
                (email,),
            ).fetchone()
            if existing_user:
                raise HTTPException(
                    status_code=409,
                    detail="This email is already registered. Please log in instead.",
                )

            now = datetime.now(timezone.utc)
            challenge = connection.execute(
                """
                SELECT id, verified_at
                FROM email_otps
                WHERE lower(email) = %s
                  AND verified_at IS NOT NULL
                  AND verified_at > %s
                  AND expires_at > %s
                ORDER BY created_at DESC
                LIMIT 1
                FOR UPDATE
                """,
                (email, now - timedelta(minutes=15), now),
            ).fetchone()
            if challenge is None:
                raise HTTPException(status_code=400, detail="Verify this email before signing up.")

            connection.execute("DELETE FROM email_otps WHERE id = %s", (challenge["id"],))
            user = connection.execute(
                """
                INSERT INTO users (name, email, phone, password_hash, email_verified_at)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING id, name, email, phone, created_at
                """,
                (name, email, phone, hash_password(payload.password), challenge["verified_at"]),
            ).fetchone()
    except UniqueViolation as exc:
        raise HTTPException(
            status_code=409,
            detail="This email is already registered. Please log in instead.",
        ) from exc

    user_response = UserResponse.model_validate(user)
    token = create_access_token(user_response.id, str(user_response.email))
    return AuthResponse(access_token=token, user=user_response)


@router.post("/password-reset/send-otp", response_model=OtpSendResponse)
def send_password_reset_otp(payload: OtpSendRequest) -> OtpSendResponse:
    email = normalize_email(str(payload.email))
    with get_connection() as connection:
        user = connection.execute(
            "SELECT id FROM users WHERE lower(email) = %s",
            (email,),
        ).fetchone()

    if user:
        _issue_otp(email, "password reset")

    return OtpSendResponse(
        message="If an account exists for this email, a password reset code has been sent.",
        expires_in_seconds=settings.otp_expiration_minutes * 60,
    )


@router.post("/password-reset")
def reset_password(payload: PasswordResetRequest) -> dict[str, str]:
    email = normalize_email(str(payload.email))
    otp_digest = hash_otp(payload.code)
    is_invalid = False

    with get_connection() as connection:
        user = connection.execute(
            "SELECT id FROM users WHERE lower(email) = %s",
            (email,),
        ).fetchone()
        challenge = connection.execute(
            """
            SELECT id, otp_hash, expires_at, attempts
            FROM email_otps
            WHERE lower(email) = %s
            ORDER BY created_at DESC
            LIMIT 1
            FOR UPDATE
            """,
            (email,),
        ).fetchone()

        if (
            user is None
            or challenge is None
            or _as_utc(challenge["expires_at"]) <= datetime.now(timezone.utc)
        ):
            raise HTTPException(status_code=400, detail="Code is invalid or expired.")
        if challenge["attempts"] >= settings.otp_max_attempts:
            raise HTTPException(status_code=429, detail="Too many incorrect attempts. Request a new code.")

        if secrets.compare_digest(challenge["otp_hash"].strip(), otp_digest):
            connection.execute(
                "UPDATE users SET password_hash = %s WHERE id = %s",
                (hash_password(payload.new_password), user["id"]),
            )
            connection.execute("DELETE FROM email_otps WHERE lower(email) = %s", (email,))
        else:
            connection.execute(
                "UPDATE email_otps SET attempts = attempts + 1 WHERE id = %s",
                (challenge["id"],),
            )
            is_invalid = True

    if is_invalid:
        raise HTTPException(status_code=400, detail="Code is invalid or expired.")

    return {"message": "Password updated. You can now sign in."}


@router.post("/login", response_model=AuthResponse)
def login(payload: LoginRequest) -> AuthResponse:
    email = normalize_email(str(payload.email))

    with get_connection() as connection:
        user = connection.execute(
            """
            SELECT id, name, email, phone, password_hash, created_at
            FROM users
            WHERE lower(email) = %s
            """,
            (email,),
        ).fetchone()

    if user is None or not verify_password(payload.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid email or password.")

    user_response = UserResponse.model_validate(user)
    token = create_access_token(user_response.id, str(user_response.email))
    return AuthResponse(access_token=token, user=user_response)


@router.get("/me", response_model=UserResponse)
def get_me(user: UserResponse = Depends(get_current_user)) -> UserResponse:
    return user