#!/usr/bin/env bash
# FILAMENTHUB_DEPLOY_PROTOCOL=2
# Production deployment worker for FilamentHub.
#
# Run directly on the production host, or through deploy-server.ps1. The
# worker is interactive by default. --yes is intended only for the local owner
# console, which performs its own exact-SHA confirmation and CI check first.

set -Eeuo pipefail

readonly RED='\033[0;31m'
readonly GREEN='\033[0;32m'
readonly YELLOW='\033[1;33m'
readonly BLUE='\033[0;34m'
readonly NC='\033[0m'

if [[ -n "${PROJECT_DIR:-}" ]]; then
    PROJECT_DIR="$(cd "$PROJECT_DIR" && pwd)"
else
    PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
fi
SITE_HOST="${SITE_HOST:-filamenthub.ru}"
PUBLIC_HEALTH_HOSTS="${PUBLIC_HEALTH_HOSTS:-filamenthub.ru filamenthub.club}"
CERTBOT_LIVE_DIR="${CERTBOT_LIVE_DIR:-$PROJECT_DIR/certbot/conf/live}"
REQUIRED_CERTIFICATE_HOSTS="${REQUIRED_CERTIFICATE_HOSTS:-filamenthub.ru filamenthub.club}"
PREVIOUS_IMAGE_TAG="previous"
# CI builds both images from every commit on main and publishes them here as
# <registry>/filamenthub-<service>:sha-<commit>. The server runs exactly what
# CI built and checked; building here is the fallback (--build-on-server).
IMAGE_REGISTRY="${IMAGE_REGISTRY:-ghcr.io/welizard}"
BUILD_ON_SERVER=false
DEPLOY_STATE_FILE="${DEPLOY_STATE_FILE:-$PROJECT_DIR/.last-deploy-state}"
BACKUP_DIR="${BACKUP_DIR:-$PROJECT_DIR/backups}"
BACKUP_KEY="${BACKUP_PUBLIC_KEY:-$PROJECT_DIR/backup-key.pub.asc}"
REVISION="origin/main"
ASSUME_YES=false
DRY_RUN=false
REBUILD_ALL=false
ACTION="deploy"
LATEST_BACKUP=""
PREVIOUS_REVISION=""
TARGET_REVISION=""
BUILD_CACHE_RETENTION_OVERRIDE=""

info() { printf "%b\n" "${BLUE}$*${NC}"; }
success() { printf "%b\n" "${GREEN}$*${NC}"; }
warn() { printf "%b\n" "${YELLOW}$*${NC}"; }
fail() { printf "%b\n" "${RED}$*${NC}" >&2; exit 1; }

usage() {
    cat <<'EOF'
Usage:
  bash scripts/deploy.sh [--revision <commit>] [--yes] [--dry-run] [--build-on-server] [--rebuild-all]
  bash scripts/deploy.sh --rollback [--yes]
  bash scripts/deploy.sh --status
  bash scripts/deploy.sh --backup-only
  bash scripts/deploy.sh --prune-build-cache [--build-cache-retention <duration>] [--yes]

Options:
  --revision <ref>  Commit to deploy. It must be a fast-forward commit already
                    present on origin/main. Default: origin/main.
  --yes             Skip the server-side confirmation. Use only after an
                    owner-side preflight and exact-SHA confirmation.
  --dry-run         Fetch and validate the target and download its images
                    without changing the running site.
  --build-on-server Build the images here instead of using the ones CI
                    published, e.g. while the registry is unreachable. Only
                    images built from other code are rebuilt.
  --rebuild-all     Build both images here even if their code is unchanged.
                    Implies --build-on-server.
  --rollback        Put the images kept before the last release back in service.
                    Requires the kept backend's Alembic head to match the database.
  --status          Show container, migration and public health status.
  --backup-only     Create and verify an encrypted database backup, then exit.
  --prune-build-cache
                    Remove Docker build cache older than BUILD_CACHE_RETENTION
                    (default: 336h). Application images are not pruned.
  --build-cache-retention <duration>
                    Override build-cache retention for this cleanup. The value
                    must be a positive Docker duration such as 168h or 336h.
  --help            Show this help.
EOF
}

require_command() {
    command -v "$1" >/dev/null 2>&1 || fail "Required command is missing: $1"
}

check_required_certificates() {
    local host cert_path key_path covered_name host_failed
    local failed=false

    require_command openssl

    info "Checking TLS certificates required by the frontend configuration..."
    for host in $REQUIRED_CERTIFICATE_HOSTS; do
        [[ "$host" =~ ^[a-z0-9.-]+$ ]] \
            || fail "Invalid host in REQUIRED_CERTIFICATE_HOSTS: $host"

        cert_path="$CERTBOT_LIVE_DIR/$host/fullchain.pem"
        key_path="$CERTBOT_LIVE_DIR/$host/privkey.pem"

        if [[ ! -s "$cert_path" || ! -s "$key_path" ]]; then
            warn "  $host: missing fullchain.pem or privkey.pem in $CERTBOT_LIVE_DIR/$host"
            failed=true
            continue
        fi

        # nginx serves www.<host> from this same lineage and only redirects it
        # afterwards, so a certificate without the www name fails the handshake
        # before the visitor ever reaches the redirect.
        host_failed=false
        for covered_name in "$host" "www.$host"; do
            if ! openssl x509 -in "$cert_path" -noout -checkhost "$covered_name" >/dev/null 2>&1; then
                warn "  $host: certificate does not cover $covered_name"
                host_failed=true
            fi
        done

        if [[ "$host_failed" == true ]]; then
            failed=true
            continue
        fi

        if ! openssl x509 -in "$cert_path" -noout -checkend 86400 >/dev/null 2>&1; then
            warn "  $host: certificate is expired or expires within 24 hours"
            failed=true
            continue
        fi

        success "  $host: certificate and private key are present; hostnames and validity are acceptable"
    done

    [[ "$failed" == false ]] \
        || fail "Required TLS certificates are not ready. No backup, build, migration or service switch was started."
}

container_state() {
    docker inspect --format='{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$1" 2>/dev/null || printf 'not_found'
}

check_alembic_head() {
    local current_output head_output current_versions head_versions
    local current_count head_count current_version head_version

    current_output="$(docker exec filamenthub_backend_prod alembic current 2>&1)" || {
        warn "  database: alembic current failed ($current_output)"
        return 1
    }
    head_output="$(docker exec filamenthub_backend_prod alembic heads 2>&1)" || {
        warn "  database: alembic heads failed ($head_output)"
        return 1
    }
    current_versions="$(printf '%s\n' "$current_output" | awk '/^[[:alnum:]_]+([[:space:]]+\(head\))?$/ { print $1 }')"
    head_versions="$(printf '%s\n' "$head_output" | awk '/^[[:alnum:]_]+[[:space:]]+\(head\)$/ { print $1 }')"
    current_count="$(printf '%s\n' "$current_versions" | grep -c . || true)"
    head_count="$(printf '%s\n' "$head_versions" | grep -c . || true)"
    current_version="$(printf '%s\n' "$current_versions" | head -n 1)"
    head_version="$(printf '%s\n' "$head_versions" | head -n 1)"

    if [[ "$current_count" == "1" \
        && "$head_count" == "1" \
        && "$current_version" == "$head_version" ]]; then
        success "  database: Alembic head ($current_version)"
        return 0
    fi

    warn "  database: expected exactly one matching current/head; current=${current_versions:-unknown}, heads=${head_versions:-unknown}"
    return 1
}

check_semantic_health() {
    local payload

    payload="$(docker exec filamenthub_backend_prod python -c '
import json
import sys
import urllib.request

with urllib.request.urlopen("http://127.0.0.1:8000/health", timeout=10) as response:
    data = json.load(response)

issues = []
if data.get("status") != "ok":
    issues.append("status is not ok")
auth_region = data.get("auth_region") or {}
if auth_region.get("ready") is not True:
    issues.append("auth_region is not ready")
mail_storage = data.get("inbound_mail_storage") or {}
if mail_storage.get("ready") is not True:
    issues.append("inbound_mail_storage is not ready")
if mail_storage.get("over_quota") is True:
    issues.append("inbound_mail_storage is over quota")

print(json.dumps(data, ensure_ascii=True, separators=(",", ":")))
if issues:
    print("; ".join(issues), file=sys.stderr)
    raise SystemExit(1)
' 2>&1)" || {
        warn "  semantic health: failed ($payload)"
        return 1
    }

    success "  semantic health: auth region and inbound mail ready"
}

wait_for_semantic_health() {
    local attempts="${1:-24}"
    local attempt

    for (( attempt=1; attempt<=attempts; attempt++ )); do
        if check_semantic_health; then
            return 0
        fi
        sleep 5
    done
    return 1
}

show_status() {
    local failed=false
    local state

    info "FilamentHub production status"
    docker compose ps || failed=true

    for container in \
        filamenthub_postgres_prod \
        filamenthub_redis_prod \
        filamenthub_backend_prod \
        filamenthub_frontend_prod; do
        state="$(container_state "$container")"
        if [[ "$state" == "healthy" || "$state" == "running" ]]; then
            success "  $container: $state"
        else
            warn "  $container: $state"
            failed=true
        fi
    done

    if docker ps --format '{{.Names}}' | grep -qx filamenthub_backend_prod; then
        check_alembic_head || failed=true
        check_semantic_health || failed=true
    fi

    if curl -kfsS --max-time 10 -H "Host: $SITE_HOST" https://127.0.0.1/health >/dev/null; then
        success "  public backend health: OK"
    else
        warn "  public backend health: failed"
        failed=true
    fi

    if curl -kfsS --max-time 10 -H "Host: $SITE_HOST" https://127.0.0.1/ >/dev/null; then
        success "  public SPA: OK"
    else
        warn "  public SPA: failed"
        failed=true
    fi

    if curl -fsS --max-time 15 "https://$SITE_HOST/health" >/dev/null; then
        success "  external DNS/TLS health: OK"
    else
        warn "  external DNS/TLS health: failed"
        failed=true
    fi

    [[ "$failed" == false ]]
}

prune_build_cache() {
    local retention="${BUILD_CACHE_RETENTION_OVERRIDE:-${BUILD_CACHE_RETENTION:-336h}}"
    local answer

    require_command docker
    [[ "$retention" =~ ^[1-9][0-9]*[hms]$ ]] \
        || fail "BUILD_CACHE_RETENTION must look like 336h, 30m or 60s."

    if [[ "$ASSUME_YES" != true ]]; then
        printf 'Type PRUNE to remove Docker build cache older than %s: ' "$retention"
        read -r answer
        [[ "$answer" == "PRUNE" ]] || fail "Build-cache cleanup cancelled."
    fi

    info "Docker disk usage before cleanup:"
    docker system df
    docker builder prune -af --filter "until=$retention"
    info "Docker disk usage after cleanup:"
    docker system df
    df -h "$PROJECT_DIR"
}

prune_superseded_docker_artifacts() {
    local retention="${BUILD_CACHE_RETENTION:-336h}"

    info "Removing superseded deployment images and expired build cache..."
    forget_registry_image_names
    if ! docker image prune -f; then
        warn "Could not remove dangling deployment images; production remains healthy."
    fi

    if [[ ! "$retention" =~ ^[1-9][0-9]*[hms]$ ]]; then
        warn "BUILD_CACHE_RETENTION is invalid; expired build cache was not removed."
    elif ! docker builder prune -af --filter "until=$retention"; then
        warn "Could not remove build cache older than $retention; production remains healthy."
    fi

    docker system df || warn "Could not report Docker disk usage after cleanup."
}

create_backup() {
    local timestamp final_file partial_file previous_umask

    require_command docker
    require_command gzip
    require_command gpg

    [[ "$(docker inspect --format='{{.State.Running}}' filamenthub_postgres_prod 2>/dev/null || true)" == "true" ]] \
        || fail "Production PostgreSQL is not running; deployment without a backup is forbidden."
    [[ -s "$BACKUP_KEY" ]] || fail "Backup public key is missing or empty: $BACKUP_KEY"

    mkdir -p "$BACKUP_DIR"
    [[ -d "$BACKUP_DIR" && -w "$BACKUP_DIR" ]] \
        || fail "Backup directory is not writable: $BACKUP_DIR"
    chmod 700 "$BACKUP_DIR" 2>/dev/null || true
    # Private files for the backup only: the release that follows checks out
    # sources and builds images, which other users have to be able to read.
    previous_umask="$(umask)"
    umask 077

    timestamp="$(date -u +%Y%m%d_%H%M%S)"
    final_file="$BACKUP_DIR/backup_${timestamp}.sql.gz.gpg"
    partial_file="$final_file.partial"
    rm -f -- "$partial_file"

    info "Creating encrypted database backup..."
    if docker exec filamenthub_postgres_prod sh -c \
        'exec pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' \
        | gzip -c \
        | gpg --batch --yes --quiet --trust-model always \
            --recipient-file "$BACKUP_KEY" \
            --output "$partial_file" --encrypt; then
        [[ -s "$partial_file" ]] || {
            rm -f -- "$partial_file"
            fail "Backup pipeline completed without producing a non-empty encrypted file."
        }
        mv -- "$partial_file" "$final_file"
    else
        rm -f -- "$partial_file"
        fail "Encrypted database backup failed. Deployment has not started."
    fi

    # --list-only validates the packet structure without trying to decrypt it;
    # the production host intentionally does not have the private backup key.
    gpg --batch --quiet --list-only --list-packets "$final_file" >/dev/null 2>&1 \
        || fail "The new backup is not a valid OpenPGP file: $final_file"
    umask "$previous_umask"
    LATEST_BACKUP="$final_file"
    success "Backup verified: $LATEST_BACKUP"
}

resolve_target() {
    local branch dirty

    require_command git
    require_command docker
    require_command curl

    cd "$PROJECT_DIR"
    [[ -f docker-compose.yml ]] || fail "docker-compose.yml was not found in $PROJECT_DIR"

    # These paths are production runtime storage. Excluding them explicitly is
    # required for the first rollout of this worker, before the new .gitignore
    # itself has reached the production checkout.
    dirty="$(git status --porcelain --untracked-files=normal -- . \
        ':(exclude)inbound-mail' \
        ':(exclude)inbound-mail/**' \
        ':(exclude)backend/distributions/plugins' \
        ':(exclude)backend/distributions/plugins/**' \
        ':(exclude)media' \
        ':(exclude)media/**')"
    [[ -z "$dirty" ]] || {
        printf '%s\n' "$dirty" >&2
        fail "Production worktree is not clean. Resolve it manually; deployment never discards files."
    }

    branch="$(git branch --show-current)"
    [[ "$branch" == "main" ]] || fail "Production worktree must be on main, found: ${branch:-detached HEAD}"

    info "Fetching origin/main without submodules..."
    git fetch --no-recurse-submodules origin main

    PREVIOUS_REVISION="$(git rev-parse HEAD)"
    TARGET_REVISION="$(git rev-parse --verify "${REVISION}^{commit}" 2>/dev/null)" \
        || fail "Could not resolve deployment revision: $REVISION"

    git merge-base --is-ancestor "$PREVIOUS_REVISION" "$TARGET_REVISION" \
        || fail "Target is not a fast-forward from the currently deployed revision."
    git merge-base --is-ancestor "$TARGET_REVISION" origin/main \
        || fail "Target revision is not part of origin/main."

    printf 'Current: %s\nTarget : %s\n' "$PREVIOUS_REVISION" "$TARGET_REVISION"
    if [[ "$PREVIOUS_REVISION" == "$TARGET_REVISION" ]]; then
        warn "The requested revision is already checked out."
    else
        git log --oneline --no-decorate "$PREVIOUS_REVISION..$TARGET_REVISION" | sed 's/^/  /'
    fi
    if [[ "$BUILD_ON_SERVER" == true ]]; then
        printf 'Images : built on this server\nRebuild: %s\n' \
            "$(services_to_build | paste -sd ' ' - | sed 's/^$/nothing/')"
    else
        printf 'Images : %s/filamenthub-{backend,frontend}:sha-%s, built by CI\n' \
            "$IMAGE_REGISTRY" "$TARGET_REVISION"
    fi
}

release_image_ref() {
    printf '%s/filamenthub-%s:sha-%s' "$IMAGE_REGISTRY" "$1" "$TARGET_REVISION"
}

# VITE_* values are compiled into the site, so CI builds it with the values the
# server's .env holds (GitHub repository variables) and records them in a label.
# Same format on both sides: NAME=value pairs sorted by name, joined with ";".
frontend_build_args() {
    docker compose config --format json frontend | python3 -c '
import json, sys
args = json.load(sys.stdin)["services"]["frontend"]["build"].get("args") or {}
print(";".join(name + "=" + (args[name] or "") for name in sorted(args)))
'
}

image_label() {
    docker image inspect --format "{{ index .Config.Labels \"$2\" }}" "$1"
}

# Downloads and checks the images CI published for TARGET_REVISION while the
# current containers keep serving. Nothing in service changes here. Returns
# non-zero with the reason when they cannot be used; deploy then builds here.
fetch_release_images() {
    local service ref revision expected built

    info "Downloading the images CI built and checked for this commit..."
    for service in backend frontend; do
        ref="$(release_image_ref "$service")"
        if ! docker pull --quiet "$ref" >/dev/null; then
            warn "  Could not download $ref (not published yet, or the package is not public and this server is not logged in to ghcr.io)."
            return 1
        fi
        revision="$(image_label "$ref" org.filamenthub.revision)"
        if [[ "$revision" != "$TARGET_REVISION" ]]; then
            warn "  $ref was built from ${revision:-an unknown revision}, not $TARGET_REVISION."
            return 1
        fi
        success "  $service: $ref"
    done

    if ! expected="$(frontend_build_args)"; then
        warn "  Could not read the site build settings from docker-compose.yml and .env."
        return 1
    fi
    built="$(image_label "$(release_image_ref frontend)" org.filamenthub.frontend-build-args)"
    if [[ "$built" != "$expected" ]]; then
        warn "  site built by CI with: ${built:-no recorded settings}"
        warn "  this server's .env has: $expected"
        warn "  The site image was built with other VITE_* settings than this server uses (GitHub repository variables of the same names)."
        return 1
    fi
    success "  site build settings match this server's .env"
}

use_release_image() {
    info "Putting the $1 image CI built from this commit in place of the current one (containers switch later)..."
    docker tag "$(release_image_ref "$1")" "filamenthub-$1:latest"
}

# The registry names are only a way in; the release lives on as :latest and
# :previous. Dropping them lets the cleanup below remove superseded images.
forget_registry_image_names() {
    local refs ref

    refs="$(docker image ls --format '{{.Repository}}:{{.Tag}}' \
        --filter "reference=$IMAGE_REGISTRY/filamenthub-*")" || refs=""
    for ref in $refs; do
        docker image rm "$ref" >/dev/null || warn "Could not drop the image name $ref; production remains healthy."
    done
}

image_revision() {
    docker image inspect --format '{{ index .Config.Labels "org.filamenthub.revision" }}' \
        "filamenthub-$1:latest" 2>/dev/null || true
}

# Whether the image of a service must be rebuilt for TARGET_REVISION. The base is
# the revision the running image was built from, not HEAD: after a rollback or a
# failed build HEAD is ahead of the image, and diffing from it would skip a
# needed rebuild. Tests and Markdown never reach a running image.
service_needs_build() {
    local service="$1" base changed exclude

    base="$(image_revision "$service")"
    if [[ ! "$base" =~ ^[0-9a-f]{40}$ ]] || ! git cat-file -e "${base}^{commit}" 2>/dev/null; then
        return 0
    fi
    changed="$(git diff --name-only --no-renames "$base" "$TARGET_REVISION")"
    # docker-compose.yml carries build arguments and labels.
    grep -qx 'docker-compose.yml' <<<"$changed" && return 0
    case "$service" in
        backend) exclude='^backend/tests/|\.md$' ;;
        frontend) exclude='^frontend/src/tests/|\.test\.tsx?$|\.md$' ;;
    esac
    # No -q: under pipefail an early exit would SIGPIPE the producer and read as "unchanged".
    grep -E "^${service}/" <<<"$changed" | grep -vE "$exclude" >/dev/null
}

services_to_build() {
    local service

    for service in backend frontend; do
        if [[ "$REBUILD_ALL" == true ]] || service_needs_build "$service"; then
            printf '%s\n' "$service"
        fi
    done
    return 0
}

build_service_if_needed() {
    local service="$1" planned="$2"

    if grep -qx "$service" <<<"$planned"; then
        info "Building the $service image while the current containers keep serving traffic..."
        FH_BUILD_REVISION="$TARGET_REVISION" COMPOSE_BAKE=false docker compose build "$service"
    else
        info "The $service image was already built from this code; keeping it."
    fi
}

confirm_deploy() {
    local answer short
    [[ "$ASSUME_YES" == true ]] && return 0
    short="${TARGET_REVISION:0:8}"
    printf 'Type DEPLOY %s to continue: ' "$short"
    read -r answer
    [[ "$answer" == "DEPLOY $short" ]] || fail "Deployment cancelled."
}

tag_release_images() {
    local service container image

    info "Keeping the running images so a failed release can be undone..."
    for service in backend frontend; do
        container="filamenthub_${service}_prod"
        image="$(docker inspect --format '{{.Image}}' "$container" 2>/dev/null || true)"
        if [[ -z "$image" ]]; then
            warn "  $container is not running; nothing kept for $service"
            continue
        fi
        if docker tag "$image" "filamenthub-${service}:${PREVIOUS_IMAGE_TAG}"; then
            success "  $service kept as filamenthub-${service}:${PREVIOUS_IMAGE_TAG}"
        else
            warn "  could not keep the running $service image"
        fi
    done
}

database_revision() {
    docker exec filamenthub_postgres_prod sh -c \
        'exec psql -XAt -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT min(version_num) FROM alembic_version HAVING count(*) = 1"'
}

parse_alembic_head() {
    awk '
        NF { lines++; if ($1 ~ /^[[:alnum:]_]+$/ && $NF == "(head)") revision = $1 }
        END { if (lines != 1 || revision == "") exit 1; print revision }
    '
}

backend_image_head() {
    # Some historical revisions import app settings while Alembic reads the graph.
    docker run --rm --pull=never --network none \
        --env SECRET_KEY=offline-alembic-head-inspection --entrypoint alembic "$1" heads \
        | parse_alembic_head
}

record_deploy_state() {
    printf 'previous_revision=%s\ntarget_revision=%s\nmigrations_applied=%s\nbackup_file=%s\n' \
        "$PREVIOUS_REVISION" "$TARGET_REVISION" "$1" "$LATEST_BACKUP" > "$DEPLOY_STATE_FILE"
}

wait_for_container() {
    local container="$1"
    local attempts="${2:-24}"
    local state=""
    local attempt

    for (( attempt=1; attempt<=attempts; attempt++ )); do
        state="$(container_state "$container")"
        if [[ "$state" == "healthy" || "$state" == "running" ]]; then
            success "  $container: $state"
            return 0
        fi
        sleep 5
    done

    warn "  $container did not become ready (last state: $state)"
    return 1
}

verify_release() {
    local container public_host
    local failed=false

    info "Waiting for production services..."
    for container in \
        filamenthub_postgres_prod \
        filamenthub_redis_prod \
        filamenthub_backend_prod \
        filamenthub_frontend_prod; do
        wait_for_container "$container" || failed=true
    done

    wait_for_semantic_health || failed=true

    check_alembic_head || failed=true

    if ! curl -kfsS --max-time 10 -H "Host: $SITE_HOST" https://127.0.0.1/health >/dev/null; then
        warn "Public backend health check failed."
        failed=true
    else
        success "Public backend health check passed."
    fi
    if ! curl -kfsS --max-time 10 -H "Host: $SITE_HOST" https://127.0.0.1/ >/dev/null; then
        warn "Public SPA check failed."
        failed=true
    else
        success "Public SPA check passed."
    fi
    if ! curl -kfsS --max-time 10 -H "Host: $SITE_HOST" https://127.0.0.1/logo.svg >/dev/null; then
        warn "Public static asset check failed."
        failed=true
    else
        success "Public static asset check passed."
    fi
    for public_host in $PUBLIC_HEALTH_HOSTS; do
        if [[ ! "$public_host" =~ ^[a-z0-9.-]+$ ]]; then
            warn "Invalid host in PUBLIC_HEALTH_HOSTS: $public_host"
            failed=true
            continue
        fi
        if ! curl -fsS --max-time 15 "https://$public_host/health" >/dev/null; then
            warn "External HTTPS health check failed for $public_host (DNS/TLS/public route)."
            failed=true
        else
            success "External HTTPS health check passed for $public_host."
        fi
    done

    [[ "$failed" == false ]]
}

rollback_release() {
    local backend_image frontend_image current head recorded_backup recorded_prev

    backend_image="$(docker image inspect --format '{{.Id}}' "filamenthub-backend:${PREVIOUS_IMAGE_TAG}")" \
        && [[ -n "$backend_image" ]] || fail "No kept backend image. Deploy a fixed revision instead."
    frontend_image="$(docker image inspect --format '{{.Id}}' "filamenthub-frontend:${PREVIOUS_IMAGE_TAG}")" \
        && [[ -n "$frontend_image" ]] || fail "No kept frontend image. Deploy a fixed revision instead."

    current="$(database_revision)" && [[ "$current" =~ ^[[:alnum:]_]+$ ]] \
        || fail "Rollback aborted: could not read exactly one database revision."
    head="$(backend_image_head "$backend_image")" && [[ "$head" =~ ^[[:alnum:]_]+$ ]] \
        || fail "Rollback aborted: could not read exactly one Alembic head from the kept backend."
    if [[ "$current" != "$head" ]]; then
        warn "Database revision $current differs from the kept backend head $head."
        if [[ -r "$DEPLOY_STATE_FILE" ]]; then
            recorded_prev="$(sed -n '/^previous_revision=/{s/^previous_revision=//;p;q;}' "$DEPLOY_STATE_FILE")"
            recorded_backup="$(sed -n '/^backup_file=/{s/^backup_file=//;p;q;}' "$DEPLOY_STATE_FILE")"
            [[ -n "$recorded_prev" ]] && warn "Recorded previous code revision: $recorded_prev"
            [[ -n "$recorded_backup" ]] && warn "Recorded pre-deploy backup: $recorded_backup"
        fi
        warn "Deploy a forward fix, or verify a matching encrypted backup and restore schema and code together."
        warn "Encrypted backups directory: $BACKUP_DIR"
        fail "Rollback aborted to prevent a backend crash-loop."
    fi

    info "Putting the kept images back in service..."
    docker tag "$backend_image" filamenthub-backend:latest
    docker tag "$frontend_image" filamenthub-frontend:latest
    COMPOSE_BAKE=false docker compose up -d --no-build --remove-orphans

    if ! verify_release; then
        printf '\n' >&2
        fail "The restored release did not pass verification either. Inspect: docker compose logs --tail=200 backend frontend"
    fi

    printf '\n'
    success "The images from before the last release are serving again."
    warn "The worktree still points at $(git rev-parse --short HEAD); deploy a fixed revision to line them up."
    docker compose ps
}

deploy() {
    local migration_heads target_head schema_before schema_after planned_builds pending_history

    resolve_target
    check_required_certificates
    # Before the backup and before anything is switched. When CI's images
    # cannot be used, the release is built here as it always was: the owner
    # only runs the console, so a registry problem must not stop a release.
    if [[ "$BUILD_ON_SERVER" != true ]] && ! fetch_release_images; then
        warn "Using CI's images is not possible for this release; building on this server instead."
        BUILD_ON_SERVER=true
        printf 'Rebuild: %s
' "$(services_to_build | paste -sd ' ' - | sed 's/^$/nothing/')"
    fi
    if [[ "$DRY_RUN" == true ]]; then
        success "Dry run complete. No backup, Git update, build, migration or restart was performed."
        return 0
    fi
    confirm_deploy

    create_backup

    info "Fast-forwarding the production worktree..."
    git merge --ff-only "$TARGET_REVISION"

    tag_release_images

    if [[ "$BUILD_ON_SERVER" == true ]]; then
        planned_builds="$(services_to_build)"
        # Sequential, backend first, to keep peak VDS memory bounded.
        build_service_if_needed backend "$planned_builds"
        build_service_if_needed frontend "$planned_builds"
    else
        use_release_image backend
        use_release_image frontend
    fi

    info "Checking the migration graph in the new backend image..."
    migration_heads="$(docker compose run --rm --no-deps --entrypoint alembic backend heads)"
    printf '%s\n' "$migration_heads" | sed 's/^/  /'
    target_head="$(parse_alembic_head <<<"$migration_heads")" \
        || fail "Expected exactly one Alembic head. The current app is still running."

    schema_before="$(database_revision)" && [[ "$schema_before" =~ ^[[:alnum:]_]+$ ]] \
        || fail "Expected exactly one revision in the production database. Services were not switched."
    if [[ "$schema_before" != "$target_head" ]]; then
        pending_history="$(docker compose run --rm --no-deps --entrypoint alembic \
            backend history -r "$schema_before:$target_head")" \
            || fail "Could not read the pending Alembic revisions. Services were not switched."
    else
        pending_history=""
    fi
    record_deploy_state pending
    # Changing the SELECT result type invalidates prepared queries in old API workers.
    if [[ "$schema_before" != printer_request_status_varchar ]] \
        && grep -Eq ' -> printer_request_status_varchar([[:space:]]|,)' <<<"$pending_history"; then
        warn "Stopping the backend before changing the printer request status column type."
        docker compose stop backend
    fi
    info "Applying migrations with the newly built image before switching the API..."
    docker compose run --rm --no-deps --entrypoint alembic backend upgrade head \
        || fail "Migration failed. Check the database revision before recovery. Pre-deploy backup: $LATEST_BACKUP"
    schema_after="$(database_revision)" && [[ "$schema_after" == "$target_head" ]] \
        || fail "Database revision does not match $target_head after upgrade. Pre-deploy backup: $LATEST_BACKUP"
    if [[ "$schema_before" == "$schema_after" ]]; then
        record_deploy_state false
    else
        record_deploy_state true
    fi

    info "Switching services to the new images..."
    COMPOSE_BAKE=false docker compose up -d --no-build --remove-orphans

    if ! verify_release; then
        printf '\n' >&2
        warn "Deployment verification failed. Automatic schema rollback is intentionally disabled."
        warn "Previous revision: $PREVIOUS_REVISION"
        warn "Pre-deploy backup: $LATEST_BACKUP"
        warn "Image rollback checks the actual schema before switching images: bash scripts/deploy.sh --rollback"
        warn "Inspect immediately: docker compose ps && docker compose logs --tail=200 backend frontend"
        exit 1
    fi

    prune_superseded_docker_artifacts

    printf '\n'
    success "Deployment completed and verified: $TARGET_REVISION"
    success "Pre-deploy backup: $LATEST_BACKUP"
    docker compose ps
}

while (( $# > 0 )); do
    case "$1" in
        --revision)
            [[ $# -ge 2 ]] || fail "--revision requires a value"
            REVISION="$2"
            shift 2
            ;;
        --yes)
            ASSUME_YES=true
            shift
            ;;
        --dry-run)
            DRY_RUN=true
            shift
            ;;
        --build-on-server)
            BUILD_ON_SERVER=true
            shift
            ;;
        --rebuild-all)
            REBUILD_ALL=true
            BUILD_ON_SERVER=true
            shift
            ;;
        --rollback)
            ACTION="rollback"
            shift
            ;;
        --status)
            ACTION="status"
            shift
            ;;
        --backup-only)
            ACTION="backup"
            shift
            ;;
        --prune-build-cache)
            ACTION="prune"
            shift
            ;;
        --build-cache-retention)
            [[ $# -ge 2 ]] || fail "--build-cache-retention requires a value"
            BUILD_CACHE_RETENTION_OVERRIDE="$2"
            shift 2
            ;;
        --help|-h)
            usage
            exit 0
            ;;
        *)
            fail "Unknown argument: $1"
            ;;
    esac
done

if [[ -n "$BUILD_CACHE_RETENTION_OVERRIDE" && "$ACTION" != "prune" ]]; then
    fail "--build-cache-retention can only be used with --prune-build-cache"
fi

cd "$PROJECT_DIR"
if [[ "$ACTION" == deploy || "$ACTION" == rollback ]]; then
    require_command flock
    exec 9<"$PROJECT_DIR"
    flock -n 9 || fail "Another deploy or rollback is active for this checkout."
fi
case "$ACTION" in
    deploy) deploy ;;
    rollback) rollback_release ;;
    status) show_status ;;
    backup) create_backup ;;
    prune) prune_build_cache ;;
    *) fail "Unknown action: $ACTION" ;;
esac
