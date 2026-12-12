"""Run the EVE Sentry intel server as a standalone process."""

import argparse
import logging
import signal
import threading
from pathlib import Path
from typing import Any

from app.server.bot_integrations import BotIntegrations
from app.server.feishu_bot_plugin import FeishuBotPlugin
from app.server.http_server import IntelHTTPServer
from app.server.intel_store import IntelStore
from app.server.map_config import MapConfigStore
from app.server.qq_bot_plugin import QQBotPlugin
from app.server.qq_bot_runtime import QQBotRuntimeConfig
from app.server.seat_token_vault import EncryptedSettingVault


def build_arg_parser() -> argparse.ArgumentParser:
    """Return the standalone intel server argument parser."""
    parser = argparse.ArgumentParser(description="Run the intel server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", default=8765, type=int)
    parser.add_argument("--data", default="intel_reports.json")
    parser.add_argument(
        "--report-retention-days",
        type=int,
        default=0,
        help="delete reports older than this many days on startup; 0 disables",
    )
    parser.add_argument(
        "--inactive-intel-retention-days",
        type=int,
        default=30,
        help=(
            "delete inactive PostgreSQL intel rows older than this many days; "
            "0 disables"
        ),
    )
    parser.add_argument(
        "--storage",
        choices=["json", "postgres"],
        default="postgres",
    )
    parser.add_argument("--postgres-dsn", default="")
    parser.add_argument(
        "--edition",
        choices=["seat", "standalone"],
        default=None,
        help="select SeAT or locally issued client keys; omit for existing auth settings",
    )
    parser.add_argument(
        "--hot-report-limit",
        type=int,
        default=5000,
        help="maximum recent reports held in memory by PostgreSQL storage",
    )
    parser.add_argument(
        "--auth-mode",
        choices=["off", "setup", "enforce"],
        default="off",
    )
    parser.add_argument("--auth-bootstrap-admin", default="")
    parser.add_argument("--auth-bootstrap-password-file", default="")
    parser.add_argument(
        "--seat-integration-token",
        default="",
        help="Bearer token for the optional SeAT key-management integration",
    )
    parser.add_argument(
        "--seat-auth-mode",
        choices=["off", "enforce"],
        default="off",
        help="Authenticate and scope SeAT-issued keys independently of general auth",
    )
    parser.add_argument(
        "--allow-alert-consumption",
        action="store_true",
        help="enable the Seat pre-authorized alert consumption protocol",
    )
    parser.add_argument("--config", default="intel_config.json")
    parser.add_argument("--map-config", default="intel_map.json")
    parser.add_argument(
        "--map-source",
        choices=["builtin", "manual", "esi", "sde"],
        default=None,
    )
    parser.add_argument("--map-region", action="append", type=int, default=None)
    parser.add_argument("--map-system", action="append", type=int, default=None)
    parser.add_argument("--map-sde-path", default=None)
    parser.add_argument("--map-refresh-on-start", action="store_true")
    parser.add_argument("--enable-esi", action="store_true")
    parser.add_argument("--esi-cache", default="esi_cache.json")
    parser.add_argument("--esi-client-id", default="")
    parser.add_argument(
        "--esi-redirect-uri",
        default="http://127.0.0.1:8766/callback",
    )
    parser.add_argument("--esi-token-file", default="esi_tokens.json")
    parser.add_argument(
        "--esi-token-storage",
        choices=["auto", "secure", "plain"],
        default="auto",
        help="ESI token storage protection mode",
    )
    parser.add_argument(
        "--esi-standings-ttl",
        type=float,
        default=600.0,
        help="authenticated ESI standings cache TTL in seconds (300-900)",
    )
    parser.add_argument(
        "--esi-login",
        action="store_true",
        help="complete local EVE SSO authorization before starting the server",
    )
    parser.add_argument(
        "--esi-login-only",
        action="store_true",
        help="complete local EVE SSO authorization, save tokens, and exit",
    )
    parser.add_argument("--esi-login-timeout", type=float, default=300.0)
    parser.add_argument("--esi-no-browser", action="store_true")
    parser.add_argument("--esi-scope", action="append", default=[], dest="esi_scopes")
    parser.add_argument(
        "--enable-qq-bot",
        action="store_true",
        help="run the QQ bot inside this warning-server process",
    )
    parser.add_argument(
        "--qq-bot-source",
        default="",
        help="path to the embedded bot source tree (defaults to repository bot/src)",
    )
    parser.add_argument(
        "--esi-backend",
        choices=["local", "remote"],
        default="local",
        help="public ESI backend; remote uses the private ESI Gateway",
    )
    parser.add_argument("--esi-gateway-url", default="")
    parser.add_argument("--esi-gateway-token", default="")
    parser.add_argument("--esi-remote-timeout", type=float, default=8.0)
    parser.add_argument(
        "--esi-no-local-fallback",
        action="store_true",
        help="do not fall back to direct public ESI when the Gateway fails",
    )
    parser.add_argument(
        "--enable-killboard",
        action="store_true",
        help=argparse.SUPPRESS,  # Retired; accepted for old deployment scripts.
    )
    parser.add_argument(
        "--disable-killboard",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    parser.add_argument("--zkill-cache", default="zkill_cache.json", help=argparse.SUPPRESS)
    return parser


def main(argv: list[str] | None = None) -> int:
    from app.esi.relay_probe import monitor_relay
    from app.server.esi_gateway_settings import EsiGatewaySettings

    parser = build_arg_parser()
    args = parser.parse_args(argv)
    gateway_settings = EsiGatewaySettings(args)
    gateway_settings.load(args)
    _validate_args(parser, args)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    if args.esi_login or args.esi_login_only:
        _run_esi_login(args)
        if args.esi_login_only:
            return 0

    resolver = None
    esi_session = None
    esi_login = None
    esi_cache = None
    enable_esi = _should_enable_esi(args)
    if enable_esi:
        from app.esi.cache import EsiCache
        esi_cache = EsiCache(args.esi_cache)

    if enable_esi:
        from app.esi.resolver import EsiResolver
        resolver_client = _build_public_esi_client(args)
        gateway_settings.bind(resolver_client)

        resolver = EsiResolver(client=resolver_client, cache=esi_cache)
        if args.esi_client_id:
            esi_session = _build_esi_session(args, cache=esi_cache)
            esi_login = _build_esi_login(args)

    enricher = None
    if resolver is not None or esi_session is not None:
        from app.intel.enrichment import ThreatEnricher

        enricher = ThreatEnricher(
            resolver=resolver,
            esi_session=esi_session,
        )

    from app.intel.config import IntelConfigStore

    config_store = IntelConfigStore(args.config)
    map_config_store = MapConfigStore(args.map_config)
    from app.server.map_settings import restore_monitoring_config

    saved_monitoring = restore_monitoring_config(map_config_store)
    map_overrides: dict[str, Any] = {}
    if args.map_source is not None and not saved_monitoring:
        map_overrides["source"] = args.map_source
    if args.map_region is not None and not saved_monitoring:
        map_overrides["region_ids"] = args.map_region
    if args.map_system is not None and not saved_monitoring:
        map_overrides["system_ids"] = args.map_system
    if args.map_sde_path is not None:
        map_overrides["sde_path"] = args.map_sde_path
    if map_overrides:
        map_config_store.update(map_overrides)
    scorer = config_store.build_scorer()
    systems, links = map_config_store.build_map(
        resolver=resolver,
        refresh_if_needed=args.map_refresh_on_start,
    )

    store = _build_store(
        args,
        systems=systems,
        links=links,
        resolver=resolver,
        scorer=scorer,
        enricher=enricher,
    )
    auth_service = _build_auth_service(args, store, resolver)
    store._esi_gateway_settings = gateway_settings
    server_options = {
        "host": args.host,
        "port": args.port,
        "config_store": config_store,
        "esi_config": _build_esi_config(args),
        "map_config_store": map_config_store,
    }
    if esi_session is not None:
        server_options["esi_session"] = esi_session
    if esi_login is not None:
        server_options["esi_login"] = esi_login
    if args.seat_integration_token:
        server_options["seat_integration_token"] = args.seat_integration_token
    if args.allow_alert_consumption:
        server_options["allow_alert_consumption"] = True
    if auth_service is not None:
        server_options["auth_service"] = auth_service
    server = IntelHTTPServer(store, **server_options)
    started = False
    bot_integrations = None
    try:
        from app.esi.personnel_setup import configure_personnel
        from app.server.personnel_settings import PersonnelSettings
        personnel_settings = PersonnelSettings(store, args, resolver, auth_service)
        configure_personnel(store, args, resolver, configuration=personnel_settings.startup_values())
        store._personnel_settings = personnel_settings
        bot_source = str(args.qq_bot_source or "").strip() or Path(__file__).resolve().parents[2] / "bot" / "src"
        bot_config = QQBotRuntimeConfig.from_environment(bot_source, events_url="")
        key_path = Path(args.config).with_suffix(".bot-plugins.key")
        qq_vault = feishu_vault = None
        if auth_service is not None:
            qq_vault = EncryptedSettingVault(auth_service.repository, key_path, "bot_plugin.qq")
            feishu_vault = EncryptedSettingVault(auth_service.repository, key_path, "bot_plugin.feishu")
        bot_integrations = BotIntegrations(
            QQBotPlugin(server, bot_config, args.enable_qq_bot, qq_vault),
            FeishuBotPlugin(server, feishu_vault),
        )
        store._bot_integrations = bot_integrations
        server.start()
        started = True
        bot_integrations.start()
        print(f"Intel map: {server.url}")
        with monitor_relay(getattr(resolver, "client", None)):
            _wait_for_shutdown()
    finally:
        try:
            if bot_integrations is not None:
                bot_integrations.stop()
        finally:
            try:
                if started:
                    server.stop()
            finally:
                close_auth = getattr(auth_service, "close", None)
                if callable(close_auth):
                    close_auth()
                close_store = getattr(store, "close", None)
                if callable(close_store):
                    close_store()
    return 0


def _wait_for_shutdown() -> None:
    """Wait for SIGINT or SIGTERM while restoring the caller's handlers."""
    shutdown_requested = threading.Event()

    def request_shutdown(signum, _frame) -> None:
        logger = logging.getLogger(__name__)
        logger.info("Shutdown requested by signal %s", signum)
        shutdown_requested.set()

    previous_handlers = {
        signum: signal.getsignal(signum)
        for signum in (signal.SIGINT, signal.SIGTERM)
    }
    try:
        for signum in previous_handlers:
            signal.signal(signum, request_shutdown)
        shutdown_requested.wait()
    finally:
        for signum, previous in previous_handlers.items():
            signal.signal(signum, previous)


def _build_store(
    args: argparse.Namespace,
    systems: dict[str, Any] | None = None,
    links: list[tuple[str, str]] | None = None,
    resolver: Any | None = None,
    scorer: Any | None = None,
    enricher: Any | None = None,
) -> IntelStore:
    if args.storage == "postgres":
        from app.server.postgres_store import PostgreSQLIntelStore

        store = PostgreSQLIntelStore(
            args.postgres_dsn,
            import_json_path=args.data,
            systems=systems,
            links=links,
            resolver=resolver,
            scorer=scorer,
            enricher=enricher,
            allow_unmapped_systems=False,
            hot_report_limit=args.hot_report_limit,
        )
    else:
        store = IntelStore(
            args.data,
            systems=systems,
            links=links,
            resolver=resolver,
            scorer=scorer,
            enricher=enricher,
            allow_unmapped_systems=False,
        )

    report_retention_days = int(
        getattr(args, "report_retention_days", 0) or 0
    )
    inactive_intel_retention_days = int(
        getattr(args, "inactive_intel_retention_days", 30) or 0
    )
    try:
        if args.storage == "postgres" and inactive_intel_retention_days > 0:
            removed = store.prune_inactive_active_intel_older_than(
                inactive_intel_retention_days
            )
            logging.getLogger(__name__).info(
                "Pruned %s inactive intel rows older than %s days",
                removed,
                inactive_intel_retention_days,
            )
        if report_retention_days > 0:
            removed = store.prune_reports_older_than(report_retention_days)
            logging.getLogger(__name__).info(
                "Pruned %s reports older than %s days",
                removed,
                report_retention_days,
            )
    except Exception:
        try:
            store.close()
        except Exception:
            logging.getLogger(__name__).exception(
                "Failed to close store after startup pruning failed"
            )
        raise
    return store


def _validate_args(
    parser: argparse.ArgumentParser,
    args: argparse.Namespace,
) -> None:
    if args.storage == "postgres" and not str(args.postgres_dsn or "").strip():
        parser.error("--postgres-dsn is required when using PostgreSQL storage")
    if args.report_retention_days < 0:
        parser.error("--report-retention-days must not be negative")
    if args.inactive_intel_retention_days < 0:
        parser.error("--inactive-intel-retention-days must not be negative")
    if args.hot_report_limit <= 0:
        parser.error("--hot-report-limit must be positive")
    if args.esi_standings_ttl < 300 or args.esi_standings_ttl > 900:
        parser.error("--esi-standings-ttl must be between 300 and 900 seconds")
    if args.esi_login_timeout <= 0:
        parser.error("--esi-login-timeout must be positive")
    if args.esi_login or args.esi_login_only:
        if not args.esi_client_id:
            parser.error("--esi-client-id is required for EVE SSO login")
        if not args.esi_token_file:
            parser.error("--esi-token-file is required for EVE SSO login")
    if args.edition == "standalone" and (
        args.seat_auth_mode != "off"
        or args.allow_alert_consumption
    ):
        parser.error("--edition=standalone cannot be combined with SeAT integration")
    if args.edition is not None:
        if args.auth_mode == "setup":
            parser.error("--edition requires enforced authentication; use the bootstrap admin options")
        args.auth_mode = "enforce"
    if args.edition == "seat":
        args.seat_auth_mode = "enforce"
    if args.auth_mode != "off" and args.storage == "json":
        parser.error("authentication requires PostgreSQL storage")
    if args.auth_bootstrap_admin and not args.auth_bootstrap_password_file:
        parser.error(
            "--auth-bootstrap-password-file is required with --auth-bootstrap-admin"
        )
    if args.seat_integration_token and (
        len(args.seat_integration_token.strip()) < 32
        or not args.seat_integration_token.isascii()
        or any(character.isspace() for character in args.seat_integration_token)
    ):
        parser.error("--seat-integration-token must be at least 32 ASCII characters without whitespace")
    if args.seat_auth_mode == "enforce" and args.edition != "seat" and not args.seat_integration_token:
        parser.error("--seat-integration-token is required when --seat-auth-mode=enforce")
    if args.allow_alert_consumption:
        if args.storage != "postgres":
            parser.error("--allow-alert-consumption requires --storage=postgres")
        if not args.seat_integration_token:
            parser.error("--allow-alert-consumption requires --seat-integration-token")
        if args.seat_auth_mode != "enforce":
            parser.error("--allow-alert-consumption requires --seat-auth-mode=enforce")
    if args.esi_backend == "remote":
        if not str(args.esi_gateway_url or "").strip():
            parser.error("--esi-gateway-url is required with --esi-backend remote")
        if len(str(args.esi_gateway_token or "").strip()) < 32:
            parser.error("--esi-gateway-token must be at least 32 characters")
        if args.esi_remote_timeout <= 0:
            parser.error("--esi-remote-timeout must be positive")


def _should_enable_esi(args: argparse.Namespace) -> bool:
    return bool(args.enable_esi)


def _build_auth_service(
    args: argparse.Namespace,
    store: IntelStore,
    resolver: Any | None,
) -> Any | None:
    if args.auth_mode == "off" and args.seat_auth_mode == "off":
        return None
    connect = getattr(store, "_connect", None)
    if not callable(connect):
        raise RuntimeError("authentication requires a SQL-backed store")
    from app.server.auth import AuthService
    from app.server.auth_store import AuthRepository
    from app.server.seat_token_vault import SeatTokenVault, SecretCipher

    repository = AuthRepository(connect)
    service = AuthService(
        repository,
        resolver,
        enforce_requests=args.auth_mode == "enforce",
        seat_auth_mode=args.seat_auth_mode,
        local_client_keys_enabled=args.edition == "standalone",
        seat_token_vault=SeatTokenVault(repository, Path(args.config).with_suffix(".seat-token.key")),
        device_key_cipher=SecretCipher(Path(args.config).with_suffix(".device-keys.key")),
    )
    username = str(args.auth_bootstrap_admin or "").strip()
    if username:
        password_path = Path(args.auth_bootstrap_password_file)
        try:
            password = password_path.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise RuntimeError(
                f"could not read bootstrap admin password file: {password_path}"
            ) from exc
        service.ensure_bootstrap_admin(username, password)
    if service.repository.count_users() == 0:
        raise RuntimeError(
            "authentication has no users; configure --auth-bootstrap-admin and "
            "--auth-bootstrap-password-file for the first start"
        )
    return service


def _build_esi_config(args: argparse.Namespace) -> dict[str, Any]:
    token_file = str(getattr(args, "esi_token_file", "") or "").strip()
    token_path = Path(token_file) if token_file else None
    return {
        "backend": str(getattr(args, "esi_backend", "local") or "local"),
        "gateway_url": str(getattr(args, "esi_gateway_url", "") or "").strip(),
        "local_fallback": not bool(getattr(args, "esi_no_local_fallback", False)),
        "client_id_configured": bool(str(getattr(args, "esi_client_id", "") or "").strip()),
        "redirect_uri": str(getattr(args, "esi_redirect_uri", "") or "").strip(),
        "token_file": token_file,
        "token_file_present": bool(token_path and token_path.exists()),
        "token_storage": str(getattr(args, "esi_token_storage", "") or "").strip(),
        "scopes": list(getattr(args, "esi_scopes", []) or []),
        "authenticated_esi_enabled": bool(str(getattr(args, "esi_client_id", "") or "").strip()),
    }


def _build_esi_sso_client(args: argparse.Namespace) -> Any:
    from app.esi.sso import DEFAULT_SCOPES, EveSsoClient

    return EveSsoClient(
        client_id=args.esi_client_id,
        redirect_uri=args.esi_redirect_uri,
        scopes=args.esi_scopes or list(DEFAULT_SCOPES),
    )


def _build_esi_session(args: argparse.Namespace, cache: Any | None = None) -> Any:
    from app.esi.session import EsiAuthenticatedSession
    from app.esi.sso import build_token_store
    from app.esi.client import EsiClient

    # Private contact endpoints carry the authenticated bearer token directly
    # to ESI.  The public resolver may use the Gateway, but the Gateway must
    # never receive or cache this token.
    return EsiAuthenticatedSession(
        sso_client=_build_esi_sso_client(args),
        esi_client=EsiClient(),
        token_store=build_token_store(
            args.esi_token_file,
            storage=args.esi_token_storage,
        ),
        cache=cache,
        standing_ttl_seconds=float(getattr(args, "esi_standings_ttl", 600.0)),
    )


def _build_esi_login(args: argparse.Namespace) -> Any:
    from app.esi.sso import EsiLoginManager, build_token_store

    return EsiLoginManager(
        client=_build_esi_sso_client(args),
        token_store=build_token_store(
            args.esi_token_file,
            storage=args.esi_token_storage,
        ),
        timeout_seconds=args.esi_login_timeout,
    )


def _run_esi_login(args: argparse.Namespace) -> Any:
    from app.esi.sso import build_token_store, run_local_sso_login

    token_store = build_token_store(
        args.esi_token_file,
        storage=args.esi_token_storage,
    )
    tokens = run_local_sso_login(
        _build_esi_sso_client(args),
        token_store,
        timeout_seconds=args.esi_login_timeout,
        open_browser=not args.esi_no_browser,
        announce_url=lambda url: print(f"Open this URL to authorize:\n{url}"),
    )
    character = tokens.character_id or "unknown"
    storage = "secure" if token_store.is_secure else "plain"
    print(
        f"Saved ESI token for character {character} to {token_store.path} "
        f"({storage} storage)"
    )
    return tokens


def _build_public_esi_client(args: argparse.Namespace) -> Any:
    """Build the explicit transport, or retain the legacy public JSON gateway."""
    from app.esi.transport import configured_client

    transport = configured_client(args)
    if transport is not None:
        return transport
    if str(getattr(args, "esi_backend", "local") or "local") != "remote":
        from app.esi.client import EsiClient

        return EsiClient()
    from app.esi.client import EsiClient
    from app.esi.remote import RemoteEsiClient

    fallback = None if getattr(args, "esi_no_local_fallback", False) else EsiClient()
    return RemoteEsiClient(
        args.esi_gateway_url,
        args.esi_gateway_token,
        timeout=args.esi_remote_timeout,
        fallback=fallback,
    )


if __name__ == "__main__":
    raise SystemExit(main())
