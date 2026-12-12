"""Tests for kubeguard install command (mocked subprocess)."""

import os
from unittest.mock import MagicMock, patch, call

import pytest
from typer.testing import CliRunner

from kubeguard_cli.main import app

runner = CliRunner()


def _mock_run_ok():
    m = MagicMock()
    m.returncode = 0
    m.stdout = ""
    m.stderr = ""
    return m


def _mock_run_fail(stderr="error"):
    m = MagicMock()
    m.returncode = 1
    m.stdout = ""
    m.stderr = stderr
    return m


class TestInstallPreflightChecks:
    def test_fails_when_kubectl_missing(self):
        with patch("kubeguard_cli.utils.kubectl.kubectl_exists", return_value=False):
            result = runner.invoke(app, ["install"])
        assert result.exit_code != 0

    def test_fails_when_helm_missing(self):
        with (
            patch("kubeguard_cli.utils.kubectl.kubectl_exists", return_value=True),
            patch("kubeguard_cli.utils.helm.helm_exists", return_value=False),
        ):
            result = runner.invoke(app, ["install"])
        assert result.exit_code != 0

    def test_fails_when_cluster_unreachable(self):
        with (
            patch("kubeguard_cli.utils.kubectl.kubectl_exists", return_value=True),
            patch("kubeguard_cli.utils.helm.helm_exists", return_value=True),
            patch("kubeguard_cli.utils.kubectl.cluster_reachable", return_value=False),
        ):
            result = runner.invoke(app, ["install"])
        assert result.exit_code != 0

    def test_fails_when_chart_path_missing(self, tmp_path):
        with (
            patch("kubeguard_cli.utils.kubectl.kubectl_exists", return_value=True),
            patch("kubeguard_cli.utils.helm.helm_exists", return_value=True),
            patch("kubeguard_cli.utils.kubectl.cluster_reachable", return_value=True),
        ):
            result = runner.invoke(app, ["install", "--chart-path", "/nonexistent/path"])
        assert result.exit_code != 0

    def test_warns_if_already_installed(self, tmp_path):
        (tmp_path / "Chart.yaml").write_text("name: kubeguard")
        with (
            patch("kubeguard_cli.utils.kubectl.kubectl_exists", return_value=True),
            patch("kubeguard_cli.utils.helm.helm_exists", return_value=True),
            patch("kubeguard_cli.utils.kubectl.cluster_reachable", return_value=True),
            patch("kubeguard_cli.utils.helm.helm_release_exists", return_value=True),
        ):
            result = runner.invoke(app, ["install", "--chart-path", str(tmp_path)])
        assert result.exit_code == 0
        assert "already installed" in result.output.lower()


class TestInstallSetValues:
    def test_passes_interval_to_helm(self, tmp_path):
        (tmp_path / "Chart.yaml").write_text("name: kubeguard")
        captured_set_values = {}

        def fake_install(release, chart_path, namespace, create_namespace, set_values, context):
            captured_set_values.update(set_values or {})
            m = MagicMock()
            m.returncode = 0
            m.stderr = ""
            return m

        with (
            patch("kubeguard_cli.utils.kubectl.kubectl_exists", return_value=True),
            patch("kubeguard_cli.utils.helm.helm_exists", return_value=True),
            patch("kubeguard_cli.utils.kubectl.cluster_reachable", return_value=True),
            patch("kubeguard_cli.utils.helm.helm_release_exists", return_value=False),
            patch("kubeguard_cli.utils.helm.helm_install", side_effect=fake_install),
            patch("kubeguard_cli.utils.kubectl.wait_for_deployment", return_value=False),
            patch("kubeguard_cli.utils.portforward.PortForwardContext.__enter__", side_effect=RuntimeError("skip")),
            patch("kubeguard_cli.utils.portforward.PortForwardContext.__exit__", return_value=False),
        ):
            runner.invoke(app, ["install", "--chart-path", str(tmp_path), "--interval", "45"])

        assert captured_set_values.get("monitoring.intervalSeconds") == "45"

    def test_passes_namespaces_to_helm(self, tmp_path):
        (tmp_path / "Chart.yaml").write_text("name: kubeguard")
        captured_set_values = {}

        def fake_install(release, chart_path, namespace, create_namespace, set_values, context):
            captured_set_values.update(set_values or {})
            m = MagicMock()
            m.returncode = 0
            m.stderr = ""
            return m

        with (
            patch("kubeguard_cli.utils.kubectl.kubectl_exists", return_value=True),
            patch("kubeguard_cli.utils.helm.helm_exists", return_value=True),
            patch("kubeguard_cli.utils.kubectl.cluster_reachable", return_value=True),
            patch("kubeguard_cli.utils.helm.helm_release_exists", return_value=False),
            patch("kubeguard_cli.utils.helm.helm_install", side_effect=fake_install),
            patch("kubeguard_cli.utils.kubectl.wait_for_deployment", return_value=False),
            patch("kubeguard_cli.utils.portforward.PortForwardContext.__enter__", side_effect=RuntimeError("skip")),
            patch("kubeguard_cli.utils.portforward.PortForwardContext.__exit__", return_value=False),
        ):
            runner.invoke(app, ["install", "--chart-path", str(tmp_path), "--namespaces", "demo,test"])

        assert captured_set_values.get("monitoring.namespaces") == "demo,test"


class TestOCIInstallation:
    def test_oci_chart_retrieval_failure(self, tmp_path, monkeypatch):
        # Change CWD to an empty directory outside repository checkout
        monkeypatch.chdir(tmp_path)
        show_mock = MagicMock()
        show_mock.returncode = 1
        show_mock.stderr = "Error: not found"

        with (
            patch("kubeguard_cli.utils.kubectl.kubectl_exists", return_value=True),
            patch("kubeguard_cli.utils.helm.helm_exists", return_value=True),
            patch("kubeguard_cli.utils.kubectl.cluster_reachable", return_value=True),
            patch("kubeguard_cli.utils.kubectl.get_current_context", return_value="kind-test"),
            patch("kubeguard_cli.utils.helm.helm_show_chart", return_value=show_mock),
        ):
            result = runner.invoke(app, ["install"])

        assert result.exit_code != 0
        assert "Could not retrieve Helm chart from OCI reference" in result.output

    def test_oci_chart_resolution_and_install_success(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        show_mock = _mock_run_ok()
        tmpl_mock = _mock_run_ok()
        install_called = {}

        def fake_install(release, chart_path, namespace, create_namespace, set_values, context, **kwargs):
            install_called["chart_path"] = chart_path
            install_called["version"] = kwargs.get("version")
            return _mock_run_ok()

        with (
            patch("kubeguard_cli.utils.kubectl.kubectl_exists", return_value=True),
            patch("kubeguard_cli.utils.helm.helm_exists", return_value=True),
            patch("kubeguard_cli.utils.kubectl.cluster_reachable", return_value=True),
            patch("kubeguard_cli.utils.kubectl.get_current_context", return_value="prod-cluster"),
            patch("kubeguard_cli.utils.helm.helm_release_exists", return_value=False),
            patch("kubeguard_cli.utils.helm.helm_show_chart", return_value=show_mock),
            patch("kubeguard_cli.utils.helm.helm_template", return_value=tmpl_mock),
            patch("kubeguard_cli.utils.helm.helm_install", side_effect=fake_install),
            patch("kubeguard_cli.utils.kubectl.wait_for_deployment", return_value=True),
            patch("kubeguard_cli.utils.portforward.PortForwardContext.__enter__", side_effect=RuntimeError("skip")),
            patch("kubeguard_cli.utils.portforward.PortForwardContext.__exit__", return_value=False),
        ):
            result = runner.invoke(app, ["install"])

        assert result.exit_code == 0
        assert install_called["chart_path"] == "oci://ghcr.io/saravanakumar2602/charts/kubeguard"
        assert install_called["version"] == "0.3.0"
        assert "Target Context:" in result.output
        assert "prod-cluster" in result.output

    def test_explicit_chart_ref_and_version(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        show_mock = _mock_run_ok()
        tmpl_mock = _mock_run_ok()
        install_called = {}

        def fake_install(release, chart_path, namespace, create_namespace, set_values, context, **kwargs):
            install_called["chart_path"] = chart_path
            install_called["version"] = kwargs.get("version")
            return _mock_run_ok()

        with (
            patch("kubeguard_cli.utils.kubectl.kubectl_exists", return_value=True),
            patch("kubeguard_cli.utils.helm.helm_exists", return_value=True),
            patch("kubeguard_cli.utils.kubectl.cluster_reachable", return_value=True),
            patch("kubeguard_cli.utils.helm.helm_release_exists", return_value=False),
            patch("kubeguard_cli.utils.helm.helm_show_chart", return_value=show_mock),
            patch("kubeguard_cli.utils.helm.helm_template", return_value=tmpl_mock),
            patch("kubeguard_cli.utils.helm.helm_install", side_effect=fake_install),
            patch("kubeguard_cli.utils.kubectl.wait_for_deployment", return_value=True),
            patch("kubeguard_cli.utils.portforward.PortForwardContext.__enter__", side_effect=RuntimeError("skip")),
            patch("kubeguard_cli.utils.portforward.PortForwardContext.__exit__", return_value=False),
        ):
            result = runner.invoke(app, [
                "install",
                "--chart-ref", "oci://ghcr.io/custom/charts/kubeguard",
                "--chart-version", "0.2.0",
            ])

        assert result.exit_code == 0
        assert install_called["chart_path"] == "oci://ghcr.io/custom/charts/kubeguard"
        assert install_called["version"] == "0.2.0"


class TestInstallDryRun:
    def test_dry_run_skips_actual_installation(self, tmp_path):
        (tmp_path / "Chart.yaml").write_text("name: kubeguard")
        install_called = False

        def fake_install(*args, **kwargs):
            nonlocal install_called
            install_called = True
            return _mock_run_ok()

        with (
            patch("kubeguard_cli.utils.kubectl.kubectl_exists", return_value=True),
            patch("kubeguard_cli.utils.helm.helm_exists", return_value=True),
            patch("kubeguard_cli.utils.kubectl.cluster_reachable", return_value=True),
            patch("kubeguard_cli.utils.helm.helm_release_exists", return_value=False),
            patch("kubeguard_cli.utils.helm.helm_template", return_value=_mock_run_ok()),
            patch("kubeguard_cli.utils.helm.helm_install", side_effect=fake_install),
        ):
            result = runner.invoke(app, ["install", "--chart-path", str(tmp_path), "--dry-run"])

        assert result.exit_code == 0
        assert install_called is False
        assert "Dry-run: Pre-flight checks" in result.output


def test_install_with_enable_digest_and_gemini_key(tmp_path):
    """`kubeguard install --enable-digest --gemini-api-key ...` creates secret and sets Helm values."""
    (tmp_path / "Chart.yaml").write_text("name: kubeguard\nversion: 0.1.7\n")
    (tmp_path / "templates").mkdir()

    captured_set_values = {}
    captured_secret = {}

    def fake_secret(name, namespace, literals, context=None):
        captured_secret["name"] = name
        captured_secret["namespace"] = namespace
        captured_secret["literals"] = literals
        return _mock_run_ok()

    def fake_install(**kwargs):
        captured_set_values.update(kwargs.get("set_values") or {})
        return _mock_run_ok()

    with (
        patch("kubeguard_cli.commands.install.kubectl.kubectl_exists", return_value=True),
        patch("kubeguard_cli.commands.install.helm.helm_exists", return_value=True),
        patch("kubeguard_cli.commands.install.kubectl.cluster_reachable", return_value=True),
        patch("kubeguard_cli.commands.install.kubectl.get_current_context", return_value="kind-test"),
        patch("kubeguard_cli.commands.install.helm.helm_release_exists", return_value=False),
        patch("kubeguard_cli.commands.install.helm.helm_template", return_value=_mock_run_ok()),
        patch("kubeguard_cli.commands.install.kubectl.create_or_update_secret", side_effect=fake_secret),
        patch("kubeguard_cli.commands.install.helm.helm_install", side_effect=fake_install),
        patch("kubeguard_cli.commands.install.kubectl.wait_for_deployment", return_value=True),
    ):
        result = runner.invoke(
            app,
            [
                "install",
                "--chart-path",
                str(tmp_path),
                "--enable-digest",
                "--gemini-api-key",
                "test-gemini-key",
                "--digest-interval-hours",
                "8",
            ],
        )

    assert result.exit_code == 0
    assert captured_secret["name"] == "kubeguard-gemini"
    assert captured_secret["literals"] == {"gemini-api-key": "test-gemini-key"}
    assert captured_set_values["digest.enabled"] == "true"
    assert captured_set_values["digest.existingSecret"] == "kubeguard-gemini"
    assert captured_set_values["digest.intervalHours"] == "8.0"

