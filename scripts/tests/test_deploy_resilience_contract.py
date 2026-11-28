import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


class DeployResilienceContractTest(unittest.TestCase):
    def test_production_images_are_built_sequentially(self) -> None:
        worker = (ROOT / "scripts/deploy.sh").read_text(encoding="utf-8")

        backend = 'build_service_if_needed backend "$planned_builds"'
        frontend = 'build_service_if_needed frontend "$planned_builds"'
        self.assertIn(backend, worker)
        self.assertIn(frontend, worker)
        self.assertLess(worker.index(backend), worker.index(frontend))
        self.assertIn('docker compose build "$service"', worker)
        self.assertNotIn("docker compose build backend frontend", worker)

    def test_deploy_runner_keeps_a_durable_reattachable_job(self) -> None:
        runner = (ROOT / "scripts/run-deploy-job.sh").read_text(encoding="utf-8")

        self.assertIn("nohup", runner)
        self.assertIn("FH_DEPLOY_JOB_STATUS_V1", runner)
        self.assertIn(
            "${XDG_STATE_HOME:-$HOME/.local/state}/filamenthub/deploys",
            runner,
        )
        self.assertIn("trap cleanup_start_lock RETURN EXIT", runner)

    def test_deploy_cleanup_keeps_current_and_previous_images(self) -> None:
        worker = (ROOT / "scripts/deploy.sh").read_text(encoding="utf-8")

        self.assertIn("docker builder prune -af --filter", worker)
        self.assertIn("docker image prune -f", worker)
        self.assertNotIn("docker system prune", worker)
        self.assertNotIn("docker image prune -a", worker)
        self.assertNotIn("docker volume prune", worker)

        deploy = worker.split("deploy() {", maxsplit=1)[1].split(
            "while (( $# > 0 ))", maxsplit=1
        )[0]
        verification = deploy.index("if ! verify_release; then")
        cleanup = deploy.index("prune_superseded_docker_artifacts")
        success = deploy.index("Deployment completed and verified")
        self.assertLess(verification, cleanup)
        self.assertLess(cleanup, success)

    @unittest.skipUnless(shutil.which("git"), "needs git")
    def test_only_images_built_from_other_code_are_rebuilt(self) -> None:
        bash = _git_bash()
        if bash is None:
            self.skipTest("needs Git Bash")
        worker = (ROOT / "scripts/deploy.sh").read_text(encoding="utf-8")
        functions = "\n".join(
            _shell_function(worker, name)
            for name in ("image_revision", "service_needs_build", "services_to_build")
        )
        # The worker reads each image's build revision through docker; the stub
        # answers from BACKEND_IMAGE / FRONTEND_IMAGE.
        docker_stub = (
            'docker() { case "${@: -1}" in '
            'filamenthub-backend:latest) printf %s "$BACKEND_IMAGE" ;; '
            'filamenthub-frontend:latest) printf %s "$FRONTEND_IMAGE" ;; esac; }'
        )
        script = f"set -Eeuo pipefail\n{docker_stub}\n{functions}\nservices_to_build"

        with tempfile.TemporaryDirectory() as repo:
            def git(*args: str) -> str:
                return subprocess.run(
                    ["git", "-c", "user.name=t", "-c", "user.email=t@t",
                     "-c", "commit.gpgsign=false", *args],
                    cwd=repo, check=True, capture_output=True, text=True,
                ).stdout.strip()

            def commit(*paths: str) -> str:
                for path in paths:
                    file = Path(repo, path)
                    file.parent.mkdir(parents=True, exist_ok=True)
                    file.write_text(file.read_text() + "x" if file.exists() else "x")
                git("add", "-A")
                git("commit", "-q", "-m", "change")
                return git("rev-parse", "HEAD")

            def planned(target: str, backend: str, frontend: str, rebuild_all: str = "false") -> list[str]:
                env = {
                    "TARGET_REVISION": target, "REBUILD_ALL": rebuild_all,
                    "BACKEND_IMAGE": backend, "FRONTEND_IMAGE": frontend,
                }
                result = subprocess.run(
                    [bash, "-c", script], cwd=repo, check=True, capture_output=True, text=True,
                    env={**os.environ, **env},
                )
                return result.stdout.split()

            git("init", "-q")
            base = commit("backend/app/main.py", "frontend/src/App.tsx", "docker-compose.yml")
            tests_only = commit(
                "backend/tests/x_test.py", "frontend/src/tests/x.test.ts",
                "frontend/src/App.test.tsx", "backend/README.md",
            )
            self.assertEqual(planned(tests_only, base, base), [])
            backend = commit("backend/app/main.py")
            self.assertEqual(planned(backend, base, base), ["backend"])
            frontend = commit("frontend/src/App.tsx")
            self.assertEqual(planned(frontend, backend, backend), ["frontend"])
            # After a rollback the frontend image is older than HEAD: still rebuilt.
            self.assertEqual(planned(frontend, frontend, base), ["frontend"])
            self.assertEqual(planned(frontend, frontend, frontend), [])
            self.assertEqual(planned(frontend, "unknown", ""), ["backend", "frontend"])
            self.assertEqual(planned(frontend, frontend, frontend, "true"), ["backend", "frontend"])
            compose = commit("docker-compose.yml")
            self.assertEqual(planned(compose, frontend, frontend), ["backend", "frontend"])
            # Thousands of paths: an early-exiting reader must not hide the change.
            bulk = commit(*(f"backend/app/m{i}.py" for i in range(3000)))
            self.assertEqual(planned(bulk, compose, compose), ["backend"])

    def test_backend_dockerignore_excludes_secrets_tests_and_host_mounts(self) -> None:
        raw_lines = (ROOT / "backend/.dockerignore").read_text(encoding="utf-8").splitlines()
        patterns = {
            line.strip()
            for line in raw_lines
            if line.strip() and not line.lstrip().startswith("#")
        }
        for required in (
            "**/.env",
            "**/.env.*",
            ".git/",
            ".venv/",
            "tests/",
            "logs/",
            "uploads/",
            "distributions/",
            "wiki_content/",
            "inbound_mail/",
            "backups/",
            "data/catalog_sources/orca/bundle.zip",
        ):
            self.assertIn(required, patterns)
        # Runtime code, migrations, and source-lock.json must remain unignored.
        for must_keep in ("app/", "alembic/", "data/", "data/catalog_sources/", "legal_content/"):
            self.assertNotIn(must_keep, patterns)
            self.assertNotIn(must_keep.rstrip("/"), patterns)

    def test_rollback_uses_live_schema_even_when_the_state_file_is_stale(self) -> None:
        bash = _git_bash()
        if bash is None:
            self.skipTest("needs Git Bash")
        worker = (ROOT / "scripts/deploy.sh").read_text(encoding="utf-8")
        functions = "\n".join(
            _shell_function(worker, name)
            for name in ("record_deploy_state", "rollback_release")
        )
        prelude = """
set -Eeuo pipefail
RED=''; GREEN=''; YELLOW=''; BLUE=''; NC=''
PREVIOUS_IMAGE_TAG="previous"
ASSUME_YES=true
info() { printf 'INFO:%s\\n' "$*"; }
success() { printf 'OK:%s\\n' "$*"; }
warn() { printf 'WARN:%s\\n' "$*" >&2; }
fail() { printf 'FAIL:%s\\n' "$*" >&2; exit 1; }
docker() {
    printf 'DOCKER:%s\\n' "$*" >> "$DOCKER_LOG"
    case "$*" in
        *filamenthub-backend:previous) echo sha256:retained-backend ;;
        *filamenthub-frontend:previous) echo sha256:retained-frontend ;;
    esac
}
database_revision() { printf '%s\\n' "$LIVE_REVISION"; }
backend_image_head() { printf '%s\\n' "$RETAINED_HEAD"; }
git() { printf 'deadbeef'; }
verify_release() { return 0; }
"""
        with tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp, ".last-deploy-state")
            docker_log = Path(tmp, "docker.log")
            docker_log.write_text("", encoding="utf-8")
            env = {
                **os.environ,
                "DEPLOY_STATE_FILE": str(state_file).replace("\\", "/"),
                "BACKUP_DIR": str(Path(tmp, "backups")).replace("\\", "/"),
                "DOCKER_LOG": str(docker_log).replace("\\", "/"),
                "PREVIOUS_REVISION": "1111111",
                "TARGET_REVISION": "2222222",
                "LATEST_BACKUP": "/srv/backups/backup_20261127.sql.gz.gpg",
            }
            for state, live, retained in (
                ("", "new", "old"),
                ("record_deploy_state false", "new", "old"),
                ("record_deploy_state false", "", "old"),
                ("record_deploy_state false", "old\nother", "old"),
                ("record_deploy_state false", "old", "old\nother"),
            ):
                with self.subTest(state=state, live=live, retained=retained):
                    blocked = subprocess.run(
                        [bash, "-c", f"{prelude}\n{functions}\n{state}\nrollback_release"],
                        capture_output=True,
                        text=True,
                        env={**env, "LIVE_REVISION": live, "RETAINED_HEAD": retained},
                    )
                    self.assertNotEqual(blocked.returncode, 0, blocked.stdout + blocked.stderr)
                    logged = docker_log.read_text(encoding="utf-8")
                    self.assertNotIn("DOCKER:tag ", logged)
                    self.assertNotIn("DOCKER:compose up ", logged)

            allowed = subprocess.run(
                [bash, "-c", f"{prelude}\n{functions}\nrecord_deploy_state true\nrollback_release"],
                capture_output=True,
                text=True,
                env={**env, "LIVE_REVISION": "old", "RETAINED_HEAD": "old"},
            )
            self.assertEqual(allowed.returncode, 0, allowed.stdout + allowed.stderr)
            logged = docker_log.read_text(encoding="utf-8")
            self.assertIn("DOCKER:tag sha256:retained-backend filamenthub-backend:latest", logged)
            self.assertIn("DOCKER:tag sha256:retained-frontend filamenthub-frontend:latest", logged)
            self.assertIn("DOCKER:compose up -d --no-build --remove-orphans", logged)

    def test_deploy_stops_backend_before_the_status_type_change(self) -> None:
        bash = _git_bash()
        if bash is None:
            self.skipTest("needs Git Bash")
        worker = (ROOT / "scripts/deploy.sh").read_text(encoding="utf-8")
        functions = "\n".join(_shell_function(worker, name) for name in ("parse_alembic_head", "deploy"))
        prelude = """
set -Eeuo pipefail
DRY_RUN=false
LATEST_BACKUP=/mock/backup
PREVIOUS_REVISION=previous
TARGET_REVISION=target
info() { :; }
warn() { :; }
success() { :; }
fail() { echo "$*" >&2; exit 1; }
resolve_target() { :; }
check_required_certificates() { :; }
confirm_deploy() { :; }
create_backup() { :; }
git() { :; }
tag_release_images() { :; }
services_to_build() { :; }
build_service_if_needed() { :; }
verify_release() { :; }
prune_superseded_docker_artifacts() { :; }
record_deploy_state() { :; }
database_revision() { cat "$MOCK_REVISION"; }
docker() {
    case "$*" in
        *"backend heads") echo "printer_request_status_check (head)" ;;
        *"backend history -r "*)
            echo "preset_version_filament -> printer_request_status_varchar, Status type change"
            echo "printer_request_status_varchar -> printer_request_status_check (head), Status check"
            ;;
        "compose stop backend") echo STOP ;;
        *"backend upgrade head")
            echo UPGRADE
            [[ "$FAIL_UPGRADE" == false ]] || return 42
            echo "printer_request_status_check" > "$MOCK_REVISION"
            ;;
        "compose up -d --no-build --remove-orphans") echo START ;;
    esac
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            revision = Path(tmp, "revision")
            for before, failed, expected in (
                ("preset_version_filament", False, ["STOP", "UPGRADE", "START"]),
                ("printer_request_status_varchar", False, ["UPGRADE", "START"]),
                ("printer_request_status_check", False, ["UPGRADE", "START"]),
                ("preset_version_filament", True, ["STOP", "UPGRADE"]),
            ):
                with self.subTest(before=before, failed=failed):
                    revision.write_text(before, encoding="utf-8")
                    result = subprocess.run(
                        [bash, "-c", f"{prelude}\n{functions}\ndeploy"],
                        capture_output=True,
                        text=True,
                        env={
                            **os.environ,
                            "MOCK_REVISION": str(revision).replace("\\", "/"),
                            "FAIL_UPGRADE": str(failed).lower(),
                        },
                    )
                    events = [line for line in result.stdout.splitlines() if line in {"STOP", "UPGRADE", "START"}]
                    self.assertEqual(events, expected, result.stdout + result.stderr)
                    self.assertEqual(result.returncode != 0, failed, result.stderr)

    def test_saved_image_head_inspection_rejects_multiple_heads_with_branch_labels(self) -> None:
        bash = _git_bash()
        if bash is None:
            self.skipTest("needs Git Bash")
        worker = (ROOT / "scripts/deploy.sh").read_text(encoding="utf-8")
        functions = "\n".join(
            _shell_function(worker, name) for name in ("parse_alembic_head", "backend_image_head")
        )
        prelude = """
set -Eeuo pipefail
docker() {
    [[ "$*" == *"--network none"* && "$*" == *"--env SECRET_KEY="* ]] || return 42
    printf '%s\\n' "$MOCK_HEADS"
}
"""
        for heads, expected in (
            ("old (head)", "old"),
            ("old (legacy) (head)", "old"),
            ("old (head)\nother (feature) (head)", None),
            ("", None),
        ):
            with self.subTest(heads=heads):
                result = subprocess.run(
                    [bash, "-c", f"{prelude}\n{functions}\nbackend_image_head sha256:retained-backend"],
                    capture_output=True,
                    text=True,
                    env={**os.environ, "MOCK_HEADS": heads},
                )
                if expected is None:
                    self.assertNotEqual(result.returncode, 0, result.stdout)
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout.strip(), expected)


def _shell_function(source: str, name: str) -> str:
    match = re.search(rf"^{name}\(\) \{{.*?^\}}$", source, re.S | re.M)
    assert match is not None, name
    return match.group(0)


def _git_bash() -> str | None:
    if sys.platform != "win32":
        return shutil.which("bash")
    # On Windows a bare "bash" is the WSL stub; Git Bash lives next to git.exe.
    git = shutil.which("git")
    if git is None:
        return None
    for root in Path(git).resolve().parents:
        candidate = root / "bin" / "bash.exe"
        if candidate.is_file() and "system32" not in str(candidate).lower():
            return str(candidate)
    return None


if __name__ == "__main__":
    unittest.main()
