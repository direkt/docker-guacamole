"""Checks on the files in this repository. These need no image."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parent.parent
README = (ROOT / "README.md").read_text()
SCRIPTS = sorted([*ROOT.glob("root/etc/cont-init.d/*"), *ROOT.glob("root/etc/services.d/*/*")])

pytestmark = pytest.mark.static


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: str(p.relative_to(ROOT / "root/etc")))
def test_startup_script_is_valid(script):
    assert script.read_text().startswith("#!/usr/bin/with-contenv sh\n")
    subprocess.run(["sh", "-n", script], check=True)
    if not shutil.which("shellcheck"):
        pytest.skip("shellcheck is not installed")
    # SC2010: file names in the extensions folder are known to be simple
    result = subprocess.run(["shellcheck", "-s", "sh", "-S", "warning", "-e", "SC2010", script],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stdout


def test_compose_example_in_readme_is_current():
    example = re.search(r"Copy \[docker-compose.yaml\].*?```yml\n(.*?)```", README, re.S).group(1)
    assert yaml.safe_load(example) == yaml.safe_load((ROOT / "docker-compose.yaml").read_text())


def test_extensions_in_readme_match_dockerfile():
    documented = set(re.findall(r"^\* ([a-z-]+) - \[", README, re.M))
    dockerfile = (ROOT / "Dockerfile").read_text()
    # The loops that copy into extensions-available
    copied = re.findall(r"for i in ([a-z -]+); do \\\n\s+cp ", dockerfile)
    bundled = {name for names in copied for name in names.split()}
    bundled = {f"auth-sso-{n}" if n in ("cas", "openid", "saml") else n for n in bundled} | {"vault-ksm"}
    assert documented == bundled


def test_build_and_runtime_images_use_the_same_ubuntu_release():
    base = re.findall(r"^FROM buildpack-deps:(\w+)-", (ROOT / "Dockerfile.base").read_text(), re.M)
    runtime = re.findall(r"^FROM tomcat:\S+-(\w+)$", (ROOT / "Dockerfile").read_text(), re.M)
    assert base and base == runtime


@pytest.mark.parametrize("folder", ["patches", "patches/guacamole-server"])
def test_patches_are_numbered_without_gaps(folder):
    numbers = [int(p.name[:4]) for p in sorted((ROOT / folder).glob("*.patch"))]
    assert numbers == list(range(1, len(numbers) + 1))
