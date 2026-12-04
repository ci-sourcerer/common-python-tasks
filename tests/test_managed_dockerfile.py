import os
import subprocess
import uuid

import pytest

from common_python_tasks.utils import load_data_file, render_template_text

pytestmark = pytest.mark.skipif(
    os.environ.get("CPT_DOCKER_INTEGRATION") != "1",
    reason="Set CPT_DOCKER_INTEGRATION=1 to build the managed Dockerfile",
)


@pytest.fixture
def locked_project(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "locked-app"\nversion = "0.0.0"\n'
        'requires-python = ">=3.11"\ndependencies = ["idna>=3.7", "local-dependency"]\n'
        '[project.scripts]\nlocked-app = "locked_app:main"\n'
        '[dependency-groups]\ndev = ["iniconfig==2.1.0"]\n'
        'debug = ["packaging==25.0"]\n'
        '[tool.uv]\nconstraint-dependencies = ["idna==3.7"]\n'
        '[tool.uv.sources]\nlocal-dependency = { path = "vendor/local-dependency" }\n'
        '[build-system]\nrequires = ["setuptools"]\n'
        'build-backend = "setuptools.build_meta"\n'
        '[tool.setuptools]\npackages = ["locked_app"]\n',
        encoding="utf-8",
    )
    (tmp_path / "vendor" / "local-dependency" / "local_dependency").mkdir(parents=True)
    (tmp_path / "vendor" / "local-dependency" / "pyproject.toml").write_text(
        '[project]\nname = "local-dependency"\nversion = "1.0.0"\n'
        'requires-python = ">=3.11"\n'
        '[build-system]\nrequires = ["setuptools"]\n'
        'build-backend = "setuptools.build_meta"\n',
        encoding="utf-8",
    )
    (
        tmp_path / "vendor" / "local-dependency" / "local_dependency" / "__init__.py"
    ).touch()
    (tmp_path / "locked_app").mkdir()
    (tmp_path / "locked_app" / "__init__.py").write_text(
        """\
from importlib.metadata import version
from importlib.util import find_spec
from pathlib import Path
from shutil import which
import os
import sys

def main():
    assert os.getuid() == 1000
    assert version('idna') == '3.7'
    assert version('local-dependency') == '1.0.0'
    assert find_spec('local_dependency').origin.startswith('/opt/venv/')
    assert find_spec('iniconfig') is None
    assert find_spec('pip') is None
    assert all(which(tool) is None for tool in ('uv', 'uvx', 'pip', 'pip3'))
    assert (find_spec('packaging') is not None) == (sys.argv[1] == 'debug')
    assert Path('/tmp/build/locked_app').is_dir() == (sys.argv[1] == 'debug')
    if sys.argv[1] == 'debug':
        assert version('packaging') == '25.0'
""",
        encoding="utf-8",
    )
    (tmp_path / "Dockerfile").write_text(
        render_template_text(
            load_data_file("Dockerfile.j2")[1],
            {"HAS_DEBUG_DEPS": True, "ENTRYPOINT_COMMAND": "locked-app"},
        ),
        encoding="utf-8",
    )
    subprocess.run(["uv", "lock"], cwd=tmp_path, shell=False, check=True, timeout=120)
    return tmp_path


def _build_image(context, image, target="runtime", variant="slim"):
    uv_version = subprocess.run(
        ["uv", "--version"],
        shell=False,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    ).stdout.split()[1]
    return subprocess.run(
        [
            "docker",
            "build",
            "--target",
            target,
            "--build-arg",
            "PYTHON_VERSION=3.13",
            "--build-arg",
            f"PYTHON_VARIANT={variant}",
            "--build-arg",
            f"UV_VERSION={uv_version}",
            "--build-arg",
            "PACKAGE_NAME=locked_app",
            "--tag",
            image,
            str(context),
        ],
        shell=False,
        check=False,
        capture_output=True,
        text=True,
        timeout=360,
    )


@pytest.fixture
def image_tag():
    tag = f"cpt-locked-test:{uuid.uuid4().hex}"
    yield tag
    subprocess.run(
        ["docker", "image", "rm", tag],
        shell=False,
        check=False,
        capture_output=True,
        timeout=30,
    )


@pytest.mark.parametrize("target", ["runtime", "debug"])
@pytest.mark.parametrize("variant", ["slim", "alpine"])
def test_managed_image_installs_from_lockfile(
    locked_project, image_tag, target, variant
):
    build = _build_image(locked_project, image_tag, target, variant)
    assert build.returncode == 0, build.stdout + build.stderr

    run = subprocess.run(
        ["docker", "run", "--rm", image_tag, target],
        shell=False,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert run.returncode == 0, run.stdout + run.stderr


@pytest.mark.parametrize(
    ("lock_state", "error_message"),
    [("missing", "Unable to find lockfile"), ("stale", "needs to be updated")],
)
def test_managed_image_rejects_invalid_lockfile(
    locked_project, image_tag, lock_state, error_message
):
    if lock_state == "missing":
        (locked_project / "uv.lock").unlink()
    else:
        metadata = locked_project / "pyproject.toml"
        metadata.write_text(
            metadata.read_text(encoding="utf-8").replace("idna==3.7", "idna==3.8"),
            encoding="utf-8",
        )

    build = _build_image(locked_project, image_tag)
    assert build.returncode != 0
    assert error_message in build.stderr, build.stdout + build.stderr
