"""
Build the whole demonstration database in one command.

A defence runs for an hour and the demonstration has to be the same one every
time it is opened. This script is the single command that produces it: a fresh
``demo.db``, the schema, the thirty demonstration mentors, one mentor with a
record of several price reviews behind her, an administrator who can sign in,
and an operations dashboard with real traffic in it.

**It never touches the working database.** Everything goes into ``demo.db``.
``DATABASE_URL`` is set to it here, and a value already in the environment
that names anything else stops the run rather than being quietly overridden:
pointing a script that begins with a delete at ``app.db`` is the one mistake
that would cost real work.

**Nothing in here decides a price.** Every price stored by this script comes
out of the same prediction service the API uses, from a row built by the same
mapping layer, so a figure on the demonstration dashboard is a figure the
running system would give for the same answers. The only things this script
chooses are the answers: a group size, a set of skills, and what the mentor
did about the advice.

**The traffic is real traffic.** The request log is not written here. The API
is started against ``demo.db``, ``scripts/replay_demo_traffic.py`` calls it,
and every logged row is one the API wrote itself with the duration it really
took. No response time in this project is invented.

**It is repeatable.** Run it twice and the mentors, their addresses, their
track records, the stored prices and the administrator's password are the
same. The only figures that move are the measured durations of the replayed
calls and the timestamps on them.

Run from the project root:

    python scripts/prepare_demo.py
    python scripts/prepare_demo.py --count 200
    python scripts/prepare_demo.py --skip-traffic

The administrator's password comes from ``ADMIN_PASSWORD``, defaulting to the
documented local demonstration value. The mentors' password comes from
``DEMO_PASSWORD`` exactly as the seed script reads it. Neither is printed:
both are in the README's demo section, and a terminal is a place passwords
get shared by accident.

Needs the processed dataset, the raw review files and ``app_assets/`` in
place, which is the same requirement the seed script and the API already
have. A missing one fails with a message naming it.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# ---------------------------------------------------------------------------
# Where this runs
#
# Set before anything imports the database layer, so there is no window in
# which a module could create an engine against the wrong file. The engine in
# src.db.session is created lazily and reads the environment when it is, and
# .env is loaded with override=False, so a value set here wins over the one a
# developer keeps in .env for ordinary work.
# ---------------------------------------------------------------------------
DEMO_DATABASE_FILE = "demo.db"
DEMO_DATABASE_URL = f"sqlite:///./{DEMO_DATABASE_FILE}"
DATABASE_VARIABLE = "DATABASE_URL"


class PrepareError(RuntimeError):
    """Something the operator has to fix before the demonstration can build."""


def claim_demo_database() -> str:
    """
    Point this process at ``demo.db``, or stop.

    An unset variable is set. A variable already naming the demonstration
    database is accepted, because that is what the launch script sets. Any
    other value is refused by name: this script deletes the database it is
    given, and a run that silently redirected itself away from ``app.db``
    would be a run that deleted it.
    """
    given = (os.environ.get(DATABASE_VARIABLE) or "").strip()
    if given and DEMO_DATABASE_FILE not in given:
        raise PrepareError(
            f"{DATABASE_VARIABLE} is set to {given!r}, which is not the "
            f"demonstration database. This script rebuilds the database from "
            f"empty, so it will only run against {DEMO_DATABASE_URL}. Unset "
            f"{DATABASE_VARIABLE} or set it to that."
        )
    os.environ[DATABASE_VARIABLE] = given or DEMO_DATABASE_URL
    return os.environ[DATABASE_VARIABLE]


claim_demo_database()

from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from scripts import seed_admin, seed_demo_mentors  # noqa: E402
from src.db import Mentor, Service, create_db_engine  # noqa: E402
from src.db.mentor_models import (  # noqa: E402
    MentorActivity,
    PricingDecision,
    PricingRecommendation,
    RequestLog,
)
from src.mentor import mapping  # noqa: E402
from src.mentor.app import complete_history  # noqa: E402
from src.mentor.prediction import (  # noqa: E402
    AssetsUnavailableError,
    PricingService,
    load_pricing_service,
)

# ---------------------------------------------------------------------------
# The administrator
#
# A documented default password, because this is a local demonstration
# database full of fictional accounts and the person running it has to be able
# to sign in without first reading a script. It is overridable, it is never
# printed, and nothing in this project ships a default password for anything
# that is not demo.db.
# ---------------------------------------------------------------------------
ADMIN_EMAIL = "admin@example.com"
DEFAULT_ADMIN_PASSWORD = "admin123"

# ---------------------------------------------------------------------------
# The mentor with a record behind her
#
# One of the thirty, chosen because she is the only one of them charging
# below her advised range, which is the case worth walking somebody through.
# ---------------------------------------------------------------------------
DEMO_MENTOR_EMAIL = "nyanchama.b@example.com"


@dataclass(frozen=True)
class Review:
    """
    One earlier price review in that mentor's record.

    ``days_ago`` is when she asked, ``answered_after_days`` is how long she
    took to answer. ``max_mentees`` and ``skills`` are the answers her service
    carried at the time, which is the whole reason the advice differs between
    these rows: the price comes from the model, and what changes between one
    review and the next is what she asked about.

    ``action`` is her answer. The price she settled on is derived from the
    advice rather than typed in: an acceptance takes the advised price, a
    modification takes the bottom of the advised range, and a rejection
    carries nothing, which is a mentor who declined and did not say what she
    charges instead.
    """

    days_ago: int
    answered_after_days: int
    max_mentees: int
    skills: int
    action: str


# Spread across the eleven months she has been on the platform, which is what
# her track record says: a tenure of 0.92 years, with her first review three
# months ago. Not evenly spaced, because nobody reviews their price on a
# schedule. The oldest is inside her tenure, and each answer lands before the
# next review is asked for.
#
# The story they tell: she started with small groups and a short skill list
# and grew both, so the advice rose with each review. She accepted the first
# one, took the bottom of the advised range when she moved her price, and
# declined when she did not. It ends where the seeding script left her,
# charging 334 against advice of 535, which is below her range.
EARLIER_REVIEWS: tuple[Review, ...] = (
    Review(
        days_ago=304, answered_after_days=4, max_mentees=3, skills=12, action="accepted"
    ),
    Review(
        days_ago=239, answered_after_days=3, max_mentees=4, skills=14, action="modified"
    ),
    Review(
        days_ago=152, answered_after_days=6, max_mentees=5, skills=16, action="rejected"
    ),
    Review(
        days_ago=61, answered_after_days=2, max_mentees=6, skills=18, action="modified"
    ),
)

# When the price she is looking at now was given, and when she answered it.
# The seeding script writes it as of the moment it runs, which would put her
# latest review and her oldest one in the same second.
LATEST_DAYS_AGO = 12
LATEST_ANSWERED_AFTER_DAYS = 5

# Her account is dated a day before her first price review. The seed creates
# all thirty as of now, which would leave her answering advice from before she
# had an account. It moves her out of the twelve-week window on the
# administrator's sign-up chart, which still carries the other twenty-nine.
ACCOUNT_DAYS_BEFORE_FIRST_REVIEW = 1

# ---------------------------------------------------------------------------
# The traffic
# ---------------------------------------------------------------------------
API_HOST = "127.0.0.1"
API_PORT = 8000
API_URL = f"http://{API_HOST}:{API_PORT}"

# How many calls fill the dashboard. 150 at 50 a minute is about three
# minutes, which is long enough to give every chart something and short
# enough to sit through.
DEFAULT_TRAFFIC_CALLS = 150
TRAFFIC_RATE = 50

# How long to wait for the API to load two models and the comparables table.
STARTUP_TIMEOUT_SECONDS = 120
STARTUP_POLL_SECONDS = 1.0

# The log writer runs after the response is sent, so the last few rows are
# still being written when the final call returns.
LOG_SETTLE_SECONDS = 3.0


# ---------------------------------------------------------------------------
# Step 1: an empty database with the current schema
# ---------------------------------------------------------------------------
def delete_database() -> list[str]:
    """
    Remove ``demo.db`` and the journal files SQLite keeps beside it.

    The journals matter: a stale ``-wal`` left next to a deleted database is
    how a "fresh" build comes back with yesterday's rows in it.
    """
    removed = []
    for suffix in ("", "-wal", "-shm", "-journal"):
        path = PROJECT_ROOT / f"{DEMO_DATABASE_FILE}{suffix}"
        if path.exists():
            path.unlink()
            removed.append(path.name)
    return removed


def child_environment() -> dict[str, str]:
    """The environment for a child process, pointed at the demo database."""
    environment = dict(os.environ)
    environment[DATABASE_VARIABLE] = DEMO_DATABASE_URL
    return environment


def run_migrations() -> None:
    """Bring the empty file up to head with Alembic, as a deployment would."""
    finished = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=PROJECT_ROOT,
        env=child_environment(),
        capture_output=True,
        text=True,
    )
    if finished.returncode != 0:
        raise PrepareError(
            "alembic upgrade head failed:\n"
            + (finished.stderr or finished.stdout or "").strip()
        )


# ---------------------------------------------------------------------------
# Step 2: the thirty mentors
# ---------------------------------------------------------------------------
def run_quietly(call: Any, what: str) -> str:
    """
    Run one script's ``main`` without letting it print.

    Both scripts called here end by printing their accounts' password, which
    is exactly right when a person runs them and wrong inside a build that
    somebody will paste the output of. The captured text is shown only if the
    script failed, where it is the error message.
    """
    captured = io.StringIO()
    with contextlib.redirect_stdout(captured):
        code = call()
    output = captured.getvalue()
    if code != 0:
        raise PrepareError(f"{what} failed (exit {code}):\n{output.strip()}")
    return output


def seed_mentors() -> None:
    """The thirty demonstration mentors, with their month-by-month activity."""
    run_quietly(lambda: seed_demo_mentors.main([]), "the mentor seed")


# ---------------------------------------------------------------------------
# Step 3: the administrator
# ---------------------------------------------------------------------------
def seed_administrator() -> str:
    """
    Create the administrator, or reset the password of an existing one.

    ``scripts/seed_admin.py`` already does both; what it will not do is
    choose a password, and with ``ADMIN_PASSWORD`` unset it generates a
    different one on every run, which on a rebuilt demonstration database
    means an administrator nobody can sign in as. So the variable is set here
    when the operator has not set it, to the value the README documents.
    """
    os.environ[seed_admin.EMAIL_VARIABLE] = ADMIN_EMAIL
    os.environ.setdefault(seed_admin.PASSWORD_VARIABLE, DEFAULT_ADMIN_PASSWORD)
    run_quietly(lambda: seed_admin.main([]), "the administrator seed")
    return ADMIN_EMAIL


# ---------------------------------------------------------------------------
# Step 4: one mentor with a record of price reviews
# ---------------------------------------------------------------------------
def pricing_service() -> PricingService:
    """The models the API serves, loaded from the same build output."""
    try:
        return load_pricing_service()
    except AssetsUnavailableError as error:
        raise PrepareError(
            f"the models could not be loaded, so no price can be worked out: "
            f"{error}. Run: python scripts/prepare_app_assets.py"
        ) from None


def advise(
    pricing: PricingService,
    service: Service,
    history: dict[str, Any],
    *,
    max_mentees: int,
    skills: list[str],
) -> tuple[Any, dict[str, Any]]:
    """
    What the full model says about one set of answers, and the row it read.

    The same two calls the API makes, in the same order: the mapping layer
    turns answers into model columns, and the prediction service scores them.
    Nothing here adjusts the answer it gets back.
    """
    service_inputs = mapping.to_model_inputs(
        field=service.field,
        max_mentees=max_mentees,
        min_commitment=service.min_commitment,
        skills=skills,
        profile_verified=bool(service.profile_verified),
        services_count=1,
    )
    advice = pricing.predict(service_inputs, history)
    return advice, {**service_inputs, **history}


def settled_price(advice: Any, action: str) -> int | None:
    """What the mentor charges after answering one piece of advice."""
    if action == "accepted":
        return int(advice.recommended_price)
    if action == "modified":
        return int(advice.price_low)
    return None


def build_price_reviews(session: Session, pricing: PricingService) -> dict[str, Any]:
    """
    Give one demonstration mentor a record of several price reviews.

    **Why her rows are rewritten rather than added to.** The row a mentor's
    page reports as their latest advice is the newest one, and the earlier
    reviews added here are older than the one the seed wrote. Inserting them
    afterwards would make an eleven-month-old review the newest row in the
    table, and her page would open on the wrong price. So her recommendations
    are written again in order, oldest first, ending with the one she is
    looking at now.

    **What is kept exactly.** Her latest advice is recomputed from her service
    as it stands, which reproduces the figures the seed stored, and those
    figures are what the row keeps. Her service, her answers, her track record
    and the price she charges are not touched at all. She still charges 334
    against advice of 535, still below her range.

    **One documented approximation.** Each earlier row is priced on the track
    record she has now, because the platform keeps one current record per
    mentor and no history of what it held last March. What varies between the
    rows is her answers, which is what the record of a mentor reviewing their
    price would actually vary.
    """
    mentor = session.scalar(select(Mentor).where(Mentor.email == DEMO_MENTOR_EMAIL))
    if mentor is None:
        raise PrepareError(
            f"{DEMO_MENTOR_EMAIL} is not in the database, so there is no "
            f"record to build. The mentor seed names the thirty it creates."
        )
    if not mentor.services:
        raise PrepareError(f"{DEMO_MENTOR_EMAIL} has no service to price.")

    service = mentor.services[0]
    history = complete_history(session, mentor.id)
    if history is None:
        raise PrepareError(
            f"{DEMO_MENTOR_EMAIL} has no complete track record, so the full "
            f"model cannot price her and these rows would all be core-model "
            f"prices with a low-confidence note."
        )

    skills = list(service.skills or [])
    now = datetime.now(UTC)

    # Everything she had before, gone: the seeded recommendation, its
    # decision, and any pending row the replayed traffic asked for. The
    # decisions go with the recommendations through the cascade.
    for record in list(service.recommendations):
        session.delete(record)
    session.flush()

    written = []
    for review in EARLIER_REVIEWS:
        chosen = skills[: review.skills]
        advice, snapshot = advise(
            pricing,
            service,
            history,
            max_mentees=review.max_mentees,
            skills=chosen,
        )
        asked_at = now - timedelta(days=review.days_ago)
        record = PricingRecommendation(
            service_id=service.id,
            model_used=advice.model_used,
            recommended_price=advice.recommended_price,
            price_low=advice.price_low,
            price_high=advice.price_high,
            low_confidence=advice.low_confidence,
            inputs_snapshot=snapshot,
            model_version=advice.model_version,
            status=review.action,
            generated_at=asked_at,
        )
        session.add(record)
        session.flush()
        session.add(
            PricingDecision(
                recommendation_id=record.id,
                action=review.action,
                final_price=settled_price(advice, review.action),
                decided_at=asked_at + timedelta(days=review.answered_after_days),
            )
        )
        written.append(
            {
                "when": asked_at.date().isoformat(),
                "group": review.max_mentees,
                "skills": len(chosen),
                "advised": advice.recommended_price,
                "action": review.action,
                "settled": settled_price(advice, review.action),
            }
        )

    # The one she is looking at now: her service exactly as it stands, which
    # is the row the seed wrote, answered as the seed answered it.
    advice, snapshot = advise(
        pricing,
        service,
        history,
        max_mentees=service.max_mentees,
        skills=skills,
    )
    asked_at = now - timedelta(days=LATEST_DAYS_AGO)
    latest = PricingRecommendation(
        service_id=service.id,
        model_used=advice.model_used,
        recommended_price=advice.recommended_price,
        price_low=advice.price_low,
        price_high=advice.price_high,
        low_confidence=advice.low_confidence,
        inputs_snapshot=snapshot,
        model_version=advice.model_version,
        status="rejected",
        generated_at=asked_at,
    )
    session.add(latest)
    session.flush()
    session.add(
        PricingDecision(
            recommendation_id=latest.id,
            action="rejected",
            # She declined the advice and said what she charges instead, which
            # is the price on her service.
            final_price=service.current_price,
            decided_at=asked_at + timedelta(days=LATEST_ANSWERED_AFTER_DAYS),
        )
    )
    written.append(
        {
            "when": asked_at.date().isoformat(),
            "group": service.max_mentees,
            "skills": len(skills),
            "advised": advice.recommended_price,
            "action": "rejected",
            "settled": service.current_price,
        }
    )

    oldest = now - timedelta(
        days=EARLIER_REVIEWS[0].days_ago + ACCOUNT_DAYS_BEFORE_FIRST_REVIEW
    )
    mentor.created_at = oldest
    session.commit()

    return {
        "email": mentor.email,
        "name": mentor.full_name,
        "charges": service.current_price,
        "advised": advice.recommended_price,
        "range": (advice.price_low, advice.price_high),
        "reviews": written,
        "months": len(
            session.scalars(
                select(MentorActivity.month).where(
                    MentorActivity.mentor_id == mentor.id
                )
            ).all()
        ),
    }


# ---------------------------------------------------------------------------
# Step 5: real traffic through the running API
# ---------------------------------------------------------------------------
def health(timeout: float = 2.0) -> dict[str, Any] | None:
    """What ``/health`` says, or None if nothing is answering."""
    try:
        with urllib.request.urlopen(f"{API_URL}/health", timeout=timeout) as answer:
            loaded = json.loads(answer.read())
    except (urllib.error.URLError, OSError, json.JSONDecodeError, TimeoutError):
        return None
    return loaded if isinstance(loaded, dict) else None


def refuse_a_busy_port() -> None:
    """
    Stop if something is already answering on the port.

    A second server cannot bind it, so the traffic would go to whatever is
    already there, which may be the API running against the working database.
    Filling the wrong database's request log is not a mistake worth making
    quietly.
    """
    if health() is not None:
        raise PrepareError(
            f"something is already answering on {API_URL}. Stop it first: the "
            f"traffic in this step has to reach the server running against "
            f"{DEMO_DATABASE_FILE}, and a second one cannot take the port."
        )


def start_api() -> tuple[subprocess.Popen[bytes], Path]:
    """Start the API against the demonstration database, with its own log."""
    log_path = Path(tempfile.mkdtemp(prefix="demo-api-")) / "uvicorn.log"
    handle = log_path.open("wb")
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "src.mentor.app:app",
            "--host",
            API_HOST,
            "--port",
            str(API_PORT),
            "--log-level",
            "warning",
        ],
        cwd=PROJECT_ROOT,
        env=child_environment(),
        stdout=handle,
        stderr=subprocess.STDOUT,
    )
    return process, log_path


def wait_for_models(process: subprocess.Popen[bytes], log_path: Path) -> None:
    """
    Wait until the API is serving both models and the comparables table.

    Both are checked rather than the status code alone: a server that answers
    without its models cannot price anything, and the traffic would be three
    minutes of 503s.
    """
    deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise PrepareError(
                f"the API stopped while starting up (exit {process.returncode}). "
                f"Its output is in {log_path}."
            )
        answer = health()
        if answer and answer.get("models_loaded") and answer.get("comparables_loaded"):
            return
        time.sleep(STARTUP_POLL_SECONDS)
    raise PrepareError(
        f"the API did not report its models ready within "
        f"{STARTUP_TIMEOUT_SECONDS}s. Its output is in {log_path}."
    )


def replay(count: int) -> str:
    """
    Call the API until the dashboard has something in it.

    The existing replay script, unchanged, as a child process: it writes
    nothing to the database, and every row it produces is written by the API
    itself with the duration the call really took.
    """
    finished = subprocess.run(
        [
            sys.executable,
            "scripts/replay_demo_traffic.py",
            "--count",
            str(count),
            "--rate",
            str(TRAFFIC_RATE),
            "--api",
            API_URL,
        ],
        cwd=PROJECT_ROOT,
        env=child_environment(),
        capture_output=True,
        text=True,
    )
    if finished.returncode != 0:
        raise PrepareError(
            "the traffic replay failed:\n"
            + (finished.stderr or finished.stdout or "").strip()
        )
    return finished.stdout


def stop_api(process: subprocess.Popen[bytes]) -> None:
    """Let the last log rows land, then stop the server."""
    time.sleep(LOG_SETTLE_SECONDS)
    process.terminate()
    try:
        process.wait(timeout=20)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=20)


def generate_traffic(count: int) -> str:
    """Start the API, send the calls, stop it again."""
    refuse_a_busy_port()
    process, log_path = start_api()
    try:
        wait_for_models(process, log_path)
        return replay(count)
    finally:
        stop_api(process)


def traffic_summary(output: str) -> str:
    """
    The replay's own summary, without the line per call.

    Its summary is the honest one: measured from the caller's side, so a
    little longer than the dashboard's figures, and it says so itself.
    """
    marker = "Sent "
    lines = output.splitlines()
    for index, line in enumerate(lines):
        if line.startswith(marker):
            return "\n".join(lines[index:]).strip()
    return output.strip()


# ---------------------------------------------------------------------------
# What was built
# ---------------------------------------------------------------------------
def counts(session: Session) -> dict[str, int]:
    """One count per table the demonstration is read from."""
    return {
        "mentors": int(
            session.scalar(
                select(func.count())
                .select_from(Mentor)
                .where(Mentor.is_admin.is_(False))
            )
            or 0
        ),
        "services": int(session.scalar(select(func.count()).select_from(Service)) or 0),
        "recommendations": int(
            session.scalar(select(func.count()).select_from(PricingRecommendation)) or 0
        ),
        "decisions": int(
            session.scalar(select(func.count()).select_from(PricingDecision)) or 0
        ),
        "request log rows": int(
            session.scalar(select(func.count()).select_from(RequestLog)) or 0
        ),
        "activity months": int(
            session.scalar(select(func.count()).select_from(MentorActivity)) or 0
        ),
    }


def describe(
    totals: dict[str, int],
    admin_email: str,
    mentor: dict[str, Any],
    traffic: str | None,
) -> str:
    """The summary printed at the end of a run. No passwords in it."""
    lines = ["", "The demonstration database is ready.", ""]
    for name, total in totals.items():
        lines.append(f"  {name:<20} {total:>6,d}")

    lines.append("")
    lines.append(f"  administrator   {admin_email}")
    lines.append(f"  demo mentor     {mentor['email']}")
    lines.append("")
    lines.append("  Passwords are in the README, under Run the defence demo.")
    lines.append("")
    lines.append(
        f"{mentor['name']} charges {mentor['charges']:,} against advice of "
        f"{mentor['advised']:,} ({mentor['range'][0]:,} to "
        f"{mentor['range'][1]:,}), so she is below her range."
    )
    lines.append(
        f"Her record: {len(mentor['reviews'])} price reviews, and "
        f"{mentor['months']} months of activity."
    )
    lines.append("")
    header = (
        f"  {'Asked':<12}{'Group':>6}{'Skills':>7}{'Advised':>9}"
        f"{'Answer':>10}{'Settled':>9}"
    )
    lines.append(header)
    lines.append("  " + "-" * (len(header) - 2))
    for review in mentor["reviews"]:
        settled = review["settled"]
        lines.append(
            f"  {review['when']:<12}{review['group']:>6}{review['skills']:>7}"
            f"{review['advised']:>9,d}{review['action']:>10}"
            f"{(f'{settled:,d}' if settled is not None else 'none'):>9}"
        )
    lines.append("")
    lines.append("  Prices in AUD, per session, every one of them from the model.")

    if traffic:
        lines.append("")
        lines.append(traffic)
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Build the demonstration database from empty: schema, thirty "
            "mentors, one of them with a record of price reviews, an "
            "administrator, and a dashboard with real traffic in it."
        )
    )
    parser.add_argument(
        "--count",
        type=int,
        default=DEFAULT_TRAFFIC_CALLS,
        help=f"how many calls to replay (default {DEFAULT_TRAFFIC_CALLS})",
    )
    parser.add_argument(
        "--skip-traffic",
        action="store_true",
        help=(
            "build everything except the traffic, which is the slow part. The "
            "operations dashboard is then empty"
        ),
    )
    arguments = parser.parse_args(argv)
    if arguments.count < 1:
        print("FAILED: --count has to be at least 1.", file=sys.stderr)
        return 1

    engine = None
    try:
        print(f"Building {DEMO_DATABASE_FILE} from empty.")
        removed = delete_database()
        if removed:
            print(f"  removed {', '.join(removed)}")

        print("  running the migrations")
        run_migrations()

        print("  seeding thirty mentors and their activity (about a minute)")
        seed_mentors()

        print("  setting up the administrator")
        admin_email = seed_administrator()

        traffic = None
        if arguments.skip_traffic:
            print("  skipping the traffic, so the operations dashboard is empty")
        else:
            print(
                f"  replaying {arguments.count} calls through the API at "
                f"{TRAFFIC_RATE} a minute (about "
                f"{arguments.count / TRAFFIC_RATE:.0f} minutes)"
            )
            traffic = traffic_summary(generate_traffic(arguments.count))

        # After the traffic, on purpose. The replay asks for a fresh price for
        # every seeded mentor, including hers, and a pending row arriving
        # after her record was written would become the advice her page opens
        # on. Written last, her answered review is her latest.
        print("  writing the demonstration mentor's record of price reviews")
        pricing = pricing_service()
        engine = create_db_engine()
        with Session(engine, expire_on_commit=False) as session:
            mentor = build_price_reviews(session, pricing)
            totals = counts(session)

        print(describe(totals, admin_email, mentor, traffic))
    except PrepareError as error:
        print(f"FAILED: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped. The database is half built: run this again.", file=sys.stderr)
        return 130
    finally:
        if engine is not None:
            engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
