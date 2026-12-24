"""V2.2 Checkpoint 5 — deployment contract tests (Phase F).

Docker itself is NOT available in this environment, so what is testable is
tested: the compose file's security/port/resource invariants, the image's
model-volume contract, and the scheduled-backup script the docs put in
cron. Everything requiring a live container is marked NOT_RUN in
docs/CLOUD_DEPLOYMENT.md §13 with reproduction steps for WorkBuddy.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
COMPOSE_PATH = REPO_ROOT / "infra" / "docker" / "docker-compose.yml"


@pytest.fixture(scope="module")
def compose() -> dict:
    return yaml.safe_load(COMPOSE_PATH.read_text(encoding="utf-8"))


class TestComposeContract:
    def test_every_published_port_binds_loopback_by_default(self, compose: dict) -> None:
        """No service may be LAN-reachable without an explicit BIND_ADDRESS."""
        for name, service in compose["services"].items():
            for entry in service.get("ports", []):
                assert str(entry).startswith("${BIND_ADDRESS:-127.0.0.1}"), (
                    f"{name} port {entry} must default to loopback"
                )

    def test_database_has_healthcheck_and_persistent_volume(self, compose: dict) -> None:
        pg = compose["services"]["postgres"]
        assert "healthcheck" in pg
        assert any(v.startswith("postgres-data:") for v in pg["volumes"])
        # pinned engine — an upstream `latest` must never replace the DB under us
        assert ":latest" not in pg["image"]

    def test_app_services_have_healthcheck_or_healthy_depends(self, compose: dict) -> None:
        api = compose["services"]["api"]
        assert "healthcheck" in api
        assert api["depends_on"]["postgres"]["condition"] == "service_healthy"

    def test_model_volume_mounted_with_env_for_api_and_worker(self, compose: dict) -> None:
        for name in ("api", "worker"):
            service = compose["services"][name]
            assert "model-data:/models" in service["volumes"], name
            assert service["environment"]["MODEL_DIR"] == "/models"
            assert service["environment"]["PIPER_VOICES_DIR"] == "/models/piper"
        assert "model-data" in compose["volumes"]

    def test_resource_limits_on_app_containers(self, compose: dict) -> None:
        for name in ("api", "worker", "web"):
            limits = (
                compose["services"][name]
                .get("deploy", {})
                .get("resources", {})
                .get("limits", {})
            )
            assert limits.get("memory"), f"{name} needs a memory ceiling"
            assert limits.get("cpus"), f"{name} needs a cpu ceiling"

    def test_gpu_and_cpu_ollama_profiles_are_exclusive_and_share_models(
        self, compose: dict
    ) -> None:
        gpu = compose["services"]["ollama"]
        cpu = compose["services"]["ollama-cpu"]
        # same host port => enabling both fails loudly instead of splitting stores
        assert gpu["ports"] == cpu["ports"]
        # same model volume => weights downloaded once, surviving rebuilds
        assert gpu["volumes"] == cpu["volumes"]
        assert "gpu" in gpu["profiles"] and "local" in cpu["profiles"]

    def test_migrations_never_run_automatically_at_boot(self, compose: dict) -> None:
        for name in ("api", "worker"):
            assert compose["services"][name]["environment"]["RUN_MIGRATIONS"] == "false"

    def test_internals_default_to_loopback(self) -> None:
        # postgres/valkey/api are internal services: the loopback default is
        # the control that keeps the DB/queue/API off the public internet.
        text = COMPOSE_PATH.read_text(encoding="utf-8")
        for internal in ("POSTGRES_PORT", "VALKEY_PORT", "API_PORT"):
            assert f"${{BIND_ADDRESS:-127.0.0.1}}:${{{internal}" in text


class TestDockerfileContract:
    def test_api_image_preowns_models_mountpoint(self) -> None:
        text = (REPO_ROOT / "infra" / "docker" / "Dockerfile.api").read_text(
            encoding="utf-8"
        )
        assert "mkdir -p /app/data/uploads /app/data/recordings /models" in text
        assert "chown -R app:app /app/data /models" in text
        # non-root runtime
        assert "USER app" in text

    def test_web_image_exists_for_the_dashboard(self) -> None:
        assert (REPO_ROOT / "infra" / "docker" / "Dockerfile.web").is_file()


class TestScheduledBackup:
    def test_prune_keeps_newest_and_touches_only_archives(self, tmp_path: Path) -> None:
        import time

        scripts = str(REPO_ROOT / "scripts")
        sys.path.insert(0, scripts)
        try:
            from scheduled_backup import prune
        finally:
            sys.path.remove(scripts)

        root = tmp_path / "backups"
        root.mkdir()
        created = []
        for i in range(5):
            p = root / f"aca-backup-2026120{i}T000000Z-cron.zip"
            p.write_bytes(b"PK\x03\x04")
            created.append(p)
            time.sleep(0.01)  # distinct mtimes
        keeper = root / "notes.txt"
        keeper.write_text("operator file — must survive")

        removed = prune(root, keep=2)

        remaining = sorted(p.name for p in root.glob("aca-backup-*.zip"))
        assert len(remaining) == 2
        assert keeper.exists(), "prune must only touch the archive pattern"
        assert len(removed) == 3
        # the two survivors are the NEWEST (last-created) archives
        assert remaining == sorted(p.name for p in created[-2:])

        with pytest.raises(ValueError):
            prune(root, keep=0)

    def test_script_main_creates_and_reports_json(
        self, client: object, capsys: pytest.CaptureFixture[str]
    ) -> None:
        # `client` runs the app lifespan, which creates the test database the
        # backup reads — without it there is no file to snapshot.
        scripts = str(REPO_ROOT / "scripts")
        sys.path.insert(0, scripts)
        try:
            from scheduled_backup import main
        finally:
            sys.path.remove(scripts)

        code = main(["--keep", "3", "--label", "contract-test"])
        assert code == 0
        out = capsys.readouterr().out.strip().splitlines()[-1]
        payload = json.loads(out)
        assert payload["ok"] is True
        assert payload["archive"].startswith("aca-backup-")
        assert payload["rows"] >= 1
        assert isinstance(payload["pruned"], list)

        # the archive really exists on disk (and gets cleaned up here)
        from app.services.backup import backups_root

        created = backups_root() / payload["archive"]
        assert created.is_file()
        created.unlink(missing_ok=True)
