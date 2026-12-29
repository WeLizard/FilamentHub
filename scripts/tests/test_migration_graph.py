from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import chdir
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory


# The pre-commit hook pipes this file into the dev container, which mounts only
# backend/ (as /app) and has no __file__ for a script read from stdin.
BACKEND = (
    Path(os.environ["FH_BACKEND_DIR"])
    if os.environ.get("FH_BACKEND_DIR")
    else Path(__file__).resolve().parents[2] / "backend"
)


class MigrationGraphTest(unittest.TestCase):
    def test_graph_has_exactly_one_resolvable_head(self) -> None:
        # Discovery shares its interpreter with other tests. Only the standalone
        # invocation may discard inherited variables and import application code.
        if __name__ != "__main__":
            subprocess.run([sys.executable, str(Path(__file__).resolve())], check=True)
            return

        config = Config(str(BACKEND / "alembic.ini"))
        config.set_main_option("script_location", str(BACKEND / "alembic"))
        script = ScriptDirectory.from_config(config)

        heads = script.get_heads()
        self.assertEqual(
            len(heads), 1, f"expected exactly one head, found {heads}"
        )

        revisions = list(script.walk_revisions())
        revision_ids = {revision.revision for revision in revisions}
        missing: list[tuple[str, str]] = []
        for revision in revisions:
            dependencies = revision.down_revision or ()
            if isinstance(dependencies, str):
                dependencies = (dependencies,)
            for dependency in dependencies:
                if dependency not in revision_ids:
                    missing.append((revision.revision, dependency))

        self.assertEqual(
            missing, [], f"missing Alembic dependencies: {missing}"
        )


if __name__ == "__main__":
    # Both the CI command and the stdin hook run in a dedicated interpreter.
    # Keep local credentials and backend/.env out of migration imports.
    sys.path.insert(0, str(BACKEND))
    with tempfile.TemporaryDirectory() as temp_dir, chdir(temp_dir):
        os.environ.clear()
        os.environ["SECRET_KEY"] = "ci-secret-key"
        unittest.main()
