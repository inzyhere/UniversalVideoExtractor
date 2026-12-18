"""Render/Gunicorn entry point for the Mobster Neon API."""
from __future__ import annotations

import json
import logging
import re
import os

import psycopg

from mobster.auth_service import PasswordAuthService
from mobster.db_pool import DatabaseConnector
from mobster.firebase_identity import FirebaseIdentityVerifier, resolve_mobster_account_id
from mobster.http_api import create_feed_app
from mobster.terabox import configure_terabox
from mobster.passkey_config import assetlinks_payload, configured_passkey_service
from mobster.migrations import apply_migrations, migration_status
from mobster.optional_storage import optional_upload_storage
from mobster.media_delivery import NeonMediaDeliveryAdapter
from mobster.security_headers import wrap_start_response
from mobster.rate_limit import DatabaseRateLimitMiddleware
from mobster.search_gateway import SearchGateway
from mobster.video_maintenance_trigger import PATH as MAINTENANCE_PATH, VideoMaintenanceTrigger
from mobster.feed_repository import PostgresFeedRepository


def _required_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


DATABASE_URL = _required_env("DATABASE_URL")
CURSOR_SECRET_HEX = _required_env("MOBSTER_CURSOR_SECRET_HEX")
try:
    CURSOR_SECRET = bytes.fromhex(CURSOR_SECRET_HEX)
except ValueError as exc:
    raise RuntimeError("MOBSTER_CURSOR_SECRET_HEX must be hexadecimal") from exc
if len(CURSOR_SECRET) < 32:
    raise RuntimeError("MOBSTER_CURSOR_SECRET_HEX must decode to at least 32 random bytes")


if os.environ.get("MOBSTER_APPLY_MIGRATIONS", "false").strip().lower() == "true":
    migration_database_url = _required_env("MOBSTER_MIGRATION_DATABASE_URL")
    with psycopg.connect(migration_database_url, connect_timeout=15) as migration_connection:
        applied_versions = apply_migrations(migration_connection)
    print(f"Mobster database migrations complete; newly applied versions: {applied_versions}", flush=True)


# Lazy and opt-in: no PostgreSQL pool threads or sockets before worker fork.
# Keep direct connections as the rollout fallback until the actual DSN is tested.
_pool_enabled = os.environ.get("MOBSTER_DB_POOL_ENABLED", "false").strip().lower() == "true"
connect_database = DatabaseConnector(
    DATABASE_URL, psycopg.connect, enabled=_pool_enabled,
    max_size=int(os.environ.get("MOBSTER_DB_POOL_MAX_SIZE", "6")) if _pool_enabled else 6,
)


# Mobster-owned sessions are checked first. Firebase ID tokens remain a
# compatibility path while the Android client migrates to Mobster sessions.
password_auth = PasswordAuthService()
legacy_project = os.environ.get("FIREBASE_PROJECT_ID", "").strip()
firebase_identity = FirebaseIdentityVerifier(legacy_project) if legacy_project else None
# Independent compatibility switches. Preserve existing deployments by default;
# after migration, ordinary Firebase bearer access can be disabled while
# existing-account transfer remains explicitly available.
legacy_bearer_enabled = os.environ.get("MOBSTER_LEGACY_BEARER_ENABLED", "true").strip().lower() == "true"
legacy_migration_enabled = os.environ.get("MOBSTER_LEGACY_MIGRATION_ENABLED", "true").strip().lower() == "true"


def authenticate_bearer(token: str):
    connection = connect_database()
    try:
        account_id = password_auth.authenticate_access_token(connection, token)
        if account_id:
            connection.commit()
            return account_id
        connection.rollback()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()

    if not firebase_identity or not legacy_bearer_enabled:
        return None
    firebase_uid, display_name = firebase_identity.verify(token)
    connection = connect_database()
    try:
        account_id = resolve_mobster_account_id(connection, firebase_uid, display_name)
        with connection.cursor() as cursor:
            cursor.execute("SELECT migrated_at FROM mobster_firebase_identity WHERE account_id = %s", (account_id,))
            if cursor.fetchone()[0] is not None:
                return None
        connection.commit()
        return account_id
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def verify_migration(connection, token):
    if not firebase_identity or not legacy_migration_enabled:
        raise PermissionError("legacy account verification unavailable")
    try:
        uid, display_name = firebase_identity.verify(token, require_recent=True)
        return resolve_mobster_account_id(connection, uid, display_name)
    except ValueError as exc:
        raise PermissionError("verify your existing account again") from exc


try:
    passkey_auth = configured_passkey_service(os.environ)
except (ValueError, RuntimeError) as exc:
    logging.getLogger(__name__).error("Passkey configuration is invalid: %s", exc)
    passkey_auth = None
upload_storage = optional_upload_storage()
api = create_feed_app(
    connection_factory=connect_database,
    cursor_secret=CURSOR_SECRET,
    authenticate_bearer=authenticate_bearer,
    upload_storage=upload_storage,
    media_delivery=NeonMediaDeliveryAdapter(upload_storage) if upload_storage else None,
    auth_service=password_auth,
    passkey_service=passkey_auth,
    verify_migration=verify_migration,
)


configure_terabox(api)


class PrefixAndHealthMiddleware:
    """Expose the versioned API and dependency readiness endpoints."""

    def __init__(self, application, maintenance=None):
        self.application = application
        self.maintenance = maintenance

    def __call__(self, environ, start_response):
        start_response = wrap_start_response(start_response)
        path = environ.get("PATH_INFO", "")
        if path == MAINTENANCE_PATH and self.maintenance is not None:
            return self.maintenance(environ, start_response)
        if path == "/.well-known/assetlinks.json":
            try:
                payload = assetlinks_payload(os.environ) if passkey_auth is not None else None
            except ValueError:
                payload = None
            if payload is None:
                start_response("404 Not Found", [("Content-Length", "0")])
                return [b""]
            body = json.dumps(payload).encode()
            start_response("200 OK", [("Content-Type", "application/json"), ("Content-Length", str(len(body)))])
            return [body]
        share = re.fullmatch(r"/post/([a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12})", path)
        if share and environ.get("REQUEST_METHOD") == "GET":
            # The landing page contains no personal data or delivery grants.
            body = (f'<!doctype html><meta name="viewport" content="width=device-width">'
                    f'<title>Mobster</title><main><h1>Mobster</h1>'
                    f'<a href="mobster://post/{share.group(1)}">Open post in Mobster</a>'
                    f'<p>Sign in to view this post.</p></main>').encode()
            start_response("200 OK", [("Content-Type", "text/html; charset=utf-8"),
                                     ("Content-Security-Policy", "default-src 'none'"),
                                     ("Content-Length", str(len(body)))])
            return [body]
        if path == "/health":
            body = b'{"status":"ok"}'
            start_response("200 OK", [
                ("Content-Type", "application/json; charset=utf-8"),
                ("Content-Length", str(len(body))),
                ("Cache-Control", "no-store"),
            ])
            return [body]
        if path == "/ready":
            schema_ready = False
            database_ready = False
            try:
                with connect_database() as connection:
                    with connection.cursor() as cursor:
                        cursor.execute("SET TRANSACTION READ ONLY")
                        cursor.execute("SELECT 1")
                        database_ready = cursor.fetchone() == (1,)
                    schema_ready = migration_status(connection)["ready"]
            except Exception:
                database_ready = False
            storage_ready = False
            if upload_storage is not None:
                try:
                    upload_storage.client.head_bucket(Bucket=upload_storage.bucket)
                    storage_ready = True
                except Exception:
                    storage_ready = False
            passkeys_ready = passkey_auth is not None
            ready = database_ready and schema_ready and storage_ready and passkeys_ready
            body = json.dumps({
                "status": "ready" if ready else "not_ready",
                "dependencies": {
                    "database": database_ready,
                    "schema": schema_ready,
                    "passkeyConfiguration": passkeys_ready,
                    "objectStorage": storage_ready,
                },
            }, separators=(",", ":")).encode("utf-8")
            start_response("200 OK" if ready else "503 Service Unavailable", [
                ("Content-Type", "application/json; charset=utf-8"),
                ("Content-Length", str(len(body))),
                ("Cache-Control", "no-store"),
            ])
            return [body]

        if path == "/v1":
            environ = environ.copy()
            environ["PATH_INFO"] = "/"
        elif path.startswith("/v1/"):
            environ = environ.copy()
            environ["PATH_INFO"] = path[3:]
        else:
            body = b'{"error":"not_found"}'
            start_response("404 Not Found", [
                ("Content-Type", "application/json; charset=utf-8"),
                ("Content-Length", str(len(body))),
                ("Cache-Control", "no-store"),
            ])
            return [body]
        return self.application(environ, start_response)


def load_search_profile(account_id):
    with connect_database() as db:
        with db.cursor() as cur:
            cur.execute("SET TRANSACTION READ ONLY")
            cur.execute("SET LOCAL statement_timeout='1500ms'")
        profile,catalogue=PostgresFeedRepository(db,CURSOR_SECRET).provider_ranking_profile(account_id)
        from mobster.video_search_history import read_history
        history=read_history(db,account_id)
        profile["searched_queries"]=history["queries"]
        return profile,catalogue


from mobster.video_semantic_search import configured as configured_semantic_search

from mobster.video_demand import Discovery

semantic_search = configured_semantic_search()
discovery = Discovery(connect_database, CURSOR_SECRET, public_index=True, semantic=semantic_search)
search_api = SearchGateway(api, discovery=discovery, semantic=semantic_search, authenticate_bearer=authenticate_bearer,
                           profile_loader=load_search_profile, enabled=os.environ.get("MOBSTER_SEARCH_GATEWAY_ENABLED", "false").strip().lower() == "true",
                           index_connection_factory=connect_database, cursor_secret=CURSOR_SECRET,
                           public_index=True, live_wait=True,
                           vector_enabled=os.environ.get("MOBSTER_VIDEO_VECTOR_SEARCH_ENABLED","false").strip().lower()=="true",
                           rust_enabled=os.environ.get("MOBSTER_RUST_VIDEO_SEARCH_ENABLED","false").strip().lower()=="true")
maintenance = VideoMaintenanceTrigger(discovery.schedule_maintenance,
                                      os.getenv("MOBSTER_VIDEO_MAINTENANCE_TOKEN_HEX"),
                                      enabled=search_api.enabled)
app = PrefixAndHealthMiddleware(DatabaseRateLimitMiddleware(search_api, connect_database, CURSOR_SECRET),
                                maintenance=maintenance)
