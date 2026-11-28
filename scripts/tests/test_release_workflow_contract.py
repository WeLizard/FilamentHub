import json
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def test_filamenthub_build_leaves_a_draft_for_owner_validation() -> None:
    workflow = (ROOT / ".github/workflows/release-filamenthub.yml").read_text(
        encoding="utf-8"
    )

    assert "--draft" in workflow
    assert "--draft=false" not in workflow
    assert "gh workflow run publish-orcacloud.yml" not in workflow
    assert "sha256sum --check SHA256SUMS" in workflow
    assert 'filamenthub/RELEASE_NOTES.md' in workflow


def test_octoprint_build_leaves_the_exact_candidate_as_a_draft() -> None:
    workflow = (ROOT / ".github/workflows/release-octoprint.yml").read_text(
        encoding="utf-8"
    )

    assert "octoprint-plugin/build_package.py" in workflow
    assert "sha256sum --check SHA256SUMS" in workflow
    assert "--draft" in workflow
    assert "--draft=false" not in workflow


def test_legacy_bundle_release_cannot_publish() -> None:
    workflow = (ROOT / ".github/workflows/release-plugins.yml").read_text(
        encoding="utf-8"
    )

    assert "push:" not in workflow
    assert "permissions: {}" in workflow
    assert "Mixed plugins-v* releases are disabled" in workflow
    assert "actions/checkout" not in workflow
    assert "gh release" not in workflow


def test_orcacloud_publish_uses_only_the_release_oidc_event() -> None:
    workflow = (ROOT / ".github/workflows/publish-orcacloud.yml").read_text(
        encoding="utf-8"
    )

    assert "types: [published]" in workflow
    assert "workflow_dispatch:" not in workflow
    assert "id-token: write" in workflow
    assert "github.event.release.tag_name" in workflow
    assert '--form-string "metadata=$metadata"' in workflow
    assert '-F "metadata=$metadata"' not in workflow
    assert '--pattern "SHA256SUMS"' in workflow
    assert "GitHub wheel does not match SHA256SUMS" in workflow
    assert "Runtime plugin version does not match the GitHub release" in workflow
    assert "Wheel metadata version does not match the GitHub release" in workflow
    # A moderation hold is an accepted upload; failing it invites a duplicate.
    assert """jq -e '.status == "held_for_review"' response.json""" in workflow
    # Keep a machine-readable status in the run log.
    assert """echo '{"status":"held_for_review"}'""" in workflow
    # The log is public and OrcaCloud's response carries the author's check results.
    assert "cat response.json" not in workflow
    assert (
        "/api/v1/plugin-publish/plugins/34c1321c-7d46-4c5a-a8e9-f6c78fa9898e/releases"
        in workflow
    )
    # OrcaCloud keeps 4000 bytes of a changelog: whole lines and a link, not a cut word.
    assert "Full changelog: https://github.com/%s/releases/tag/%s" in workflow
    # The listing text comes from the repository at the released tag; OrcaCloud
    # refuses the whole release when it is outside 100-10000 characters.
    assert "DESCRIPTION_FILE: orca-plugin/description.md" in workflow
    assert "contents/$DESCRIPTION_FILE?ref=$RELEASE_TAG" in workflow
    assert '"description_path": os.environ["DESCRIPTION_FILE"]' in workflow
    assert "if not 100 <= len(description) <= 10000:" in workflow
    assert workflow.rstrip().endswith("exit 1")


def test_plugin_requirements_never_exceed_what_the_site_code_provides() -> None:
    config = (ROOT / "backend/app/core/config.py").read_text(encoding="utf-8")
    match = re.search(r"(?m)^PLUGIN_API_LEVEL\s*=\s*(\d+)\s*$", config)
    assert match, "Backend must declare a numeric PLUGIN_API_LEVEL"
    site_level = int(match.group(1))
    requirements = json.loads(
        (ROOT / "scripts/plugin-required-api-level.json").read_text(encoding="utf-8")
    )

    assert set(requirements) == {"orcaslicer", "octoprint"}
    for plugin, level in requirements.items():
        assert type(level) is int and 1 <= level <= site_level, plugin
