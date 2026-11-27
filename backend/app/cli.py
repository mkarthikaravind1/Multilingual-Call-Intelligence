"""Operator commands, run from the backend directory against DATABASE_URL:

    python -m app.cli create-user --email admin@dealer.com --role ADMIN
    python -m app.cli reset-password --email admin@dealer.com
    python -m app.cli list-users
    python -m app.cli reset-data
    python -m app.cli backfill-call-customers
    python -m app.cli rate-calls [--limit N]

reset-data deletes every call and all AI data (transcripts, complaints,
escalations, learning evidence and improvements) but keeps user accounts,
so a test environment can start fresh. It refuses to run in production.

backfill-call-customers looks up, in the CRM, the customer of every call
that has a caller number but no customer name stored yet, so the call list
can show and search names for calls made before names were stored.

rate-calls has the AI model rate how the executive spoke on every completed
call that has no rating yet (calls made before ratings existed), oldest
first. It waits out short LLM rate limits and stops at a long one; run it
again later to carry on. The backend's background job does the same, a
few calls at a time.

The password is asked for interactively, or read from the environment
variable named by --password-env (for scripted deployments). It is never
taken as a command-line argument, where it would end up in shell history.
"""

import argparse
import getpass
import os
import sys
import time

from pydantic import EmailStr, TypeAdapter, ValidationError
from sqlalchemy import text

from app.composition.database import build_production_repositories
from app.core.config import get_settings
from app.infrastructure.database import models as _models  # noqa: F401  (registers tables)
from app.infrastructure.database.base import Base
from app.infrastructure.database.engine import build_engine
from app.infrastructure.database.repositories.call_numbers import CALL_NUMBER_SEQUENCE
from app.services.call_renumbering import renumber_calls
from app.composition.providers import create_customer_directory
from app.domain.user import UserRole
from app.services.call_customer_service import CallCustomerService
from app.services.auth_service import AuthService, EmailAlreadyRegisteredError
from app.services.user_management_service import (
    UserManagementError,
    UserManagementService,
    normalize_email,
)


def _login_email(value: str) -> str:
    """The email, if the login page would accept it; else exit. Without
    this, an account could be created that can never sign in."""
    try:
        return TypeAdapter(EmailStr).validate_python(value.strip())
    except ValidationError as exc:
        sys.exit(f"{value!r} cannot be used to sign in: {exc.errors()[0]['msg']}")


def _password(args: argparse.Namespace) -> str:
    if args.password_env:
        value = os.environ.get(args.password_env, "")
        if not value:
            sys.exit(f"Environment variable {args.password_env} is empty or not set.")
        return value
    first = getpass.getpass("Password: ")
    if first != getpass.getpass("Repeat password: "):
        sys.exit("Passwords do not match.")
    return first


# Never cleared by reset-data.
KEPT_TABLES = frozenset({"users"})


def tables_to_reset() -> list[str]:
    return [table.name for table in Base.metadata.sorted_tables if table.name not in KEPT_TABLES]


def _reset_data(confirmed: bool) -> None:
    settings = get_settings()
    if settings.is_production:
        sys.exit("Refusing to reset data with APP_ENV=production.")
    tables = tables_to_reset()
    print("This permanently deletes all rows from:")
    for name in tables:
        print(f"  {name}")
    print("User accounts are kept.")
    if not confirmed and input("Type 'reset' to continue: ").strip() != "reset":
        sys.exit("Cancelled; nothing was deleted.")
    quoted = ", ".join(f'"{name}"' for name in tables)
    with build_engine(settings).begin() as connection:
        connection.execute(text(f"TRUNCATE {quoted} RESTART IDENTITY"))
        # No calls are left: the next one is CALL-000001 again.
        connection.execute(text(f"ALTER SEQUENCE IF EXISTS {CALL_NUMBER_SEQUENCE} RESTART"))
    print(f"Cleared {len(tables)} tables. Restart the backend to clear in-memory live state.")


def _renumber_calls(apply: bool) -> None:
    result = renumber_calls(build_engine(get_settings()), apply=apply)
    if not result.renamed:
        print("Every call already has a number; nothing to rename.")
    else:
        first, last = list(result.renamed.values())[0], list(result.renamed.values())[-1]
        print(f"{len(result.renamed)} calls, oldest first: {first} to {last}.")
        for name, count in sorted(result.rows_changed.items()):
            print(f"  {name}: {count} rows")
    for call_id, reason in result.kept.items():
        print(f"Kept as it is: {call_id} ({reason}).")
    if result.left_behind:
        print(f"WARNING: {result.left_behind} rows still name a renamed call.")
    if result.applied:
        print("Done. Start the backend again.")
    else:
        print("Dry run: nothing was changed. Stop the backend, then run it again with --yes.")


def _backfill_call_customers() -> None:
    settings = get_settings()
    service = CallCustomerService(
        build_production_repositories(settings).call_customer,
        create_customer_directory(settings),
        default_country_code=settings.phone_default_country_code,
    )
    named, checked = service.refresh_customer_names()
    print(f"Checked {checked} calls without a customer name; named {named}.")


# A rate limit shorter than this is waited out; a longer one stops the run.
_RATE_CALLS_MAX_WAIT_SECONDS = 120.0


def _rate_calls(limit: int | None) -> None:
    from app.ai.communication.llm_rater import CommunicationRater
    from app.composition.providers import create_llm_client
    from app.services.communication_rating_service import CommunicationRatingService

    settings = get_settings()
    repositories = build_production_repositories(settings)
    service = CommunicationRatingService(
        repositories.communication_rating,
        repositories.conversation.get,
        CommunicationRater(create_llm_client(settings), settings.groq_model).rate,
        min_age_seconds=settings.post_call_repair_min_age_seconds,
    )
    rated = not_rated = 0
    while limit is None or rated + not_rated < limit:
        batch = 5 if limit is None else min(5, limit - rated - not_rated)
        run = service.rate_pending(batch)
        rated += run.rated
        not_rated += run.not_rated
        print(f"Rated {rated} calls so far ({not_rated} could not be rated).", flush=True)
        if run.stopped is not None:
            wait = service.paused_until - time.time()
            if wait > _RATE_CALLS_MAX_WAIT_SECONDS:
                print(f"{run.stopped} Run this again in about {wait / 60:.0f} minutes.")
                break
            time.sleep(max(1.0, wait + 1.0))
            continue
        if run.rated + run.not_rated == 0:
            print("Every completed call is rated.")
            break


def _erase_customer(phone: str | None, customer_id: str | None, apply: bool) -> None:
    """Every call linked to one customer, and all stored about them, erased
    (a customer's request under India's DPDP Act, say). A dry run unless
    apply; the erasure itself is written to the audit log."""
    import hashlib

    from app.domain.phone_number import normalize_phone_number
    from app.services.audit_log import AuditEntry
    from app.services.call_erasure import CallErasureService
    from app.services.object_storage import build_object_storage

    settings = get_settings()
    numbers: list[str] = []
    if phone:
        normalized = normalize_phone_number(phone, settings.phone_default_country_code)
        if normalized is None:
            sys.exit("That is not a phone number.")
        # As stored ("+91..."), and as an older call may have kept it.
        numbers = sorted({normalized, normalized.lstrip("+"), phone.strip()})
    repositories = build_production_repositories(settings)
    service = CallErasureService(
        repositories.call_erasure,
        recording_dir=settings.recording_dir,
        storage=build_object_storage(settings),
    )
    call_ids = service.calls_of_customer(numbers, customer_id)
    if not call_ids:
        print("No calls are linked to that customer; nothing to erase.")
        return
    print(f"{len(call_ids)} calls are linked to that customer:")
    for call_id in call_ids:
        print(f"  {call_id}")
    if not apply:
        print("Dry run: nothing was erased. Run it again with --yes to erase them for good.")
        return
    erased = service.erase_calls(call_ids)
    # Who it was is not written down: only a fingerprint, to answer "was
    # this customer's erasure done?" later.
    who = hashlib.sha256((phone or customer_id or "").strip().encode("utf-8")).hexdigest()[:16]
    repositories.audit_log.add_many(
        [
            AuditEntry(
                occurred_at=time.time(),
                action="erase_customer",
                method="CLI",
                path="python -m app.cli erase-customer",
                status_code=200,
                role="operator",
                target_type="customer",
                target_id=who,
                detail={
                    "calls": len(erased.call_ids),
                    "recordings": len(erased.recording_files),
                    "offsite_copies": len(erased.archive_keys),
                    "operator": getpass.getuser(),
                },
            )
        ]
    )
    print(
        f"Erased {len(erased.call_ids)} calls, {len(erased.recording_files)} recordings and "
        f"{len(erased.archive_keys)} off-site copies. Database backups taken before now still "
        f"hold them until they expire (BACKUP_RETENTION_DAYS); the CRM is not changed."
    )


def _service() -> UserManagementService:
    repository = build_production_repositories().user
    return UserManagementService(repository, AuthService(repository))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    commands = parser.add_subparsers(dest="command", required=True)

    create = commands.add_parser("create-user", help="Create a user.")
    create.add_argument("--email", required=True)
    create.add_argument("--role", choices=[r.value for r in UserRole], default="ICR")
    create.add_argument("--password-env", help="Read the password from this variable.")

    reset = commands.add_parser("reset-password", help="Set a new password for a user.")
    reset.add_argument("--email", required=True)
    reset.add_argument("--password-env", help="Read the password from this variable.")

    commands.add_parser("list-users", help="List users.")

    reset_data = commands.add_parser(
        "reset-data", help="Delete all calls and AI data, keeping user accounts."
    )
    reset_data.add_argument("--yes", action="store_true", help="Skip the confirmation prompt.")

    renumber = commands.add_parser(
        "renumber-calls",
        help="Rename calls with an older id to CALL-<number>, oldest first (backend stopped).",
    )
    renumber.add_argument("--yes", action="store_true", help="Do it (default: a dry run).")

    commands.add_parser(
        "backfill-call-customers",
        help="Store CRM customer names and vehicle numbers on calls that lack them.",
    )

    rate = commands.add_parser(
        "rate-calls",
        help="Have the AI rate the executive's communication on calls not rated yet.",
    )
    rate.add_argument("--limit", type=int, default=None, help="Rate at most this many calls.")

    erase = commands.add_parser(
        "erase-customer",
        help="Erase every call linked to one customer, and all stored about them.",
    )
    who = erase.add_mutually_exclusive_group(required=True)
    who.add_argument("--phone", help="The number the customer called from or was called on.")
    who.add_argument("--customer-id", help="The customer's id in the CRM.")
    erase.add_argument("--yes", action="store_true", help="Do it (default: a dry run).")

    args = parser.parse_args(argv)
    if args.command == "erase-customer":
        _erase_customer(args.phone, args.customer_id, args.yes)
        return 0
    if args.command == "rate-calls":
        _rate_calls(args.limit)
        return 0
    if args.command == "reset-data":
        _reset_data(args.yes)
        return 0
    if args.command == "backfill-call-customers":
        _backfill_call_customers()
        return 0
    if args.command == "renumber-calls":
        _renumber_calls(args.yes)
        return 0
    service = _service()

    try:
        if args.command == "create-user":
            email = _login_email(args.email)
            user = service.create_user(email, _password(args), UserRole(args.role))
            print(f"Created {user.role.value} {user.email} ({user.user_id}).")
        elif args.command == "reset-password":
            email = normalize_email(args.email)
            user = next((u for u in service.list_users() if u.email.lower() == email), None)
            if user is None:
                sys.exit(f"No user with email {email}.")
            service.reset_password(user.user_id, _password(args), acting_user=user)
            print(f"Password updated for {user.email}.")
        else:
            for user in service.list_users():
                state = "active" if user.is_active else "inactive"
                print(f"{user.email}\t{user.role.value}\t{state}\t{user.user_id}")
    except (EmailAlreadyRegisteredError, UserManagementError) as exc:
        sys.exit(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
