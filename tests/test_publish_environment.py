import os
import shutil
from unittest.mock import MagicMock, patch

import pytest

from common_python_tasks import packaging_tasks, project, release_tasks, utils


@pytest.fixture(autouse=True)
def _publish_environment(monkeypatch):
    for name in (
        "COMMON_PYTHON_TASKS_PUBLISH_REPOSITORY",
        "COMMON_PYTHON_TASKS_PUBLISH_URL",
        "UV_PUBLISH_INDEX",
        "UV_PUBLISH_URL",
    ):
        monkeypatch.delenv(name, raising=False)
    with patch("common_python_tasks.project.read_pyproject_toml", return_value={}):
        yield


@pytest.mark.parametrize("prefix", ["COMMON_PYTHON_TASKS", "UV"])
def test_conflicting_winning_environment_fails(monkeypatch, prefix, caplog):
    repository_var = (
        "COMMON_PYTHON_TASKS_PUBLISH_REPOSITORY"
        if prefix == "COMMON_PYTHON_TASKS"
        else "UV_PUBLISH_INDEX"
    )
    monkeypatch.setenv(repository_var, "internal")
    monkeypatch.setenv(f"{prefix}_PUBLISH_URL", "https://example.invalid/legacy/")
    with pytest.raises(SystemExit):
        project.get_publish_command()
    assert repository_var in caplog.text
    assert f"{prefix}_PUBLISH_URL" in caplog.text


@pytest.mark.parametrize("target", ["index", "url"])
def test_explicit_target_ignores_conflicting_environment(monkeypatch, target):
    monkeypatch.setenv("UV_PUBLISH_INDEX", "other")
    monkeypatch.setenv("UV_PUBLISH_URL", "https://other.invalid/")
    assert project.get_publish_command(
        **(
            {"repository": "internal"}
            if target == "index"
            else {"repository_url": "https://example.invalid/"}
        )
    ) == [
        "uv",
        "publish",
        *(
            ["--index", "internal"]
            if target == "index"
            else ["--publish-url", "https://example.invalid/"]
        ),
    ]


def test_package_url_overrides_uv_index_and_conflicts(monkeypatch):
    monkeypatch.setenv("COMMON_PYTHON_TASKS_PUBLISH_URL", " https://example.invalid/ ")
    monkeypatch.setenv("UV_PUBLISH_INDEX", "other")
    monkeypatch.setenv("UV_PUBLISH_URL", "https://other.invalid/")
    assert project.get_publish_command() == [
        "uv",
        "publish",
        "--publish-url",
        "https://example.invalid/",
    ]


def test_uv_url_overrides_config(monkeypatch):
    monkeypatch.setenv("UV_PUBLISH_URL", "https://example.invalid/")
    with patch(
        "common_python_tasks.project._resolve_uv_publish_repository_from_config"
    ) as config:
        assert project.get_publish_command() == [
            "uv",
            "publish",
            "--publish-url",
            "https://example.invalid/",
        ]
    config.assert_not_called()


def test_blank_targets_and_dependency_index_are_ignored(monkeypatch):
    monkeypatch.setenv("UV_PUBLISH_INDEX", " ")
    monkeypatch.setenv("UV_PUBLISH_URL", "")
    monkeypatch.setenv("UV_DEFAULT_INDEX", "https://example.invalid/simple")
    assert project.get_publish_command() == ["uv", "publish"]


def test_unset_env_applies_after_overrides_without_mutating_parent(monkeypatch):
    monkeypatch.setenv("UV_PUBLISH_INDEX", "parent")
    monkeypatch.setenv("UV_PUBLISH_TOKEN", "secret")
    monkeypatch.setenv("UV_PUBLISH_CHECK_URL", "https://example.invalid/simple")
    with patch(
        "common_python_tasks.utils.subprocess.run", return_value=MagicMock(returncode=0)
    ) as run:
        utils.run_command(
            ["uv", "publish"],
            env={"UV_PUBLISH_INDEX": "override", "OTHER": "value"},
            unset_env=("UV_PUBLISH_INDEX", "UV_PUBLISH_URL"),
        )
    assert "UV_PUBLISH_INDEX" not in run.call_args.kwargs["env"]
    assert run.call_args.kwargs["env"]["UV_PUBLISH_TOKEN"] == "secret"
    assert (
        run.call_args.kwargs["env"]["UV_PUBLISH_CHECK_URL"]
        == "https://example.invalid/simple"
    )
    assert run.call_args.kwargs["env"]["OTHER"] == "value"
    assert os.environ["UV_PUBLISH_INDEX"] == "parent"


@pytest.mark.parametrize(
    "task",
    [
        packaging_tasks.publish_package,
        release_tasks.release,
        release_tasks.release_without_containers,
    ],
)
@pytest.mark.parametrize("dry_run", [False, True])
def test_invalid_target_fails_before_work(monkeypatch, task, dry_run):
    monkeypatch.setenv("UV_PUBLISH_INDEX", "internal")
    monkeypatch.setenv("UV_PUBLISH_URL", "https://example.invalid/")
    with (
        patch("common_python_tasks.utils.run_command") as run,
        patch("common_python_tasks.packaging_tasks.build_package") as build,
        patch("common_python_tasks.development_tasks.clean") as clean,
        patch("common_python_tasks.git.ensure_on_default_branch") as branch,
        pytest.raises(SystemExit),
    ):
        task(
            **({"dry_run": dry_run} if task != packaging_tasks.publish_package else {})
        )
    run.assert_not_called()
    build.assert_not_called()
    clean.assert_not_called()
    branch.assert_not_called()


@pytest.mark.skipif(shutil.which("uv") is None, reason="uv is unavailable")
@pytest.mark.parametrize("target", ["index", "url"])
def test_real_uv_publish_has_no_inherited_target_conflict(
    monkeypatch, tmp_path, target
):
    monkeypatch.setenv("UV_PUBLISH_INDEX", "inherited")
    monkeypatch.setenv("UV_PUBLISH_URL", "https://inherited.invalid/")
    (tmp_path / "uv.toml").write_text(
        '[[index]]\nname = "internal"\nurl = "https://example.invalid/simple"\npublish-url = "https://example.invalid/legacy/"\n'
    )
    result = utils.run_command(
        [
            *project.get_publish_command(
                **(
                    {"repository": "internal"}
                    if target == "index"
                    else {"repository_url": "https://example.invalid/legacy/"}
                )
            ),
            "--dry-run",
            "--offline",
            "--config-file",
            tmp_path / "uv.toml",
            str(tmp_path / "dist" / "*"),
        ],
        capture_output=True,
        acceptable_returncodes={0, 1, 2},
        unset_env=("UV_PUBLISH_INDEX", "UV_PUBLISH_URL"),
    )
    assert "cannot be used with" not in result.stderr
    assert "Unable to publish files in offline mode" in result.stderr
