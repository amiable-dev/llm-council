"""GHSA-mxj5-m23p-j8c8: standard credential filenames the denylist missed.

The compiled-in secret boundary (ADR-053 Q3a) matched one spelling of each
credential file. Whole families passed it and were sent to the model: the Yarn
Berry config, Google and Firebase key files under other spellings, arbitrary
`*.tfvars`, Terraform state, `*.env`, PuTTY keys, and more.

Each family has a denied case here, and each rule has an allowed control beside
it, because a file denied by mistake is a file the council silently stops
reviewing. `tests/test_verify_secret_denylist.py` holds the original table.
"""

import asyncio
import subprocess

import pytest

from llm_council.verification import file_ops, git_queries
from llm_council.verification.selection_policy import _is_secret_path

DENIED = [
    # package registries
    ".yarnrc.yml",
    "packages/app/.yarnrc.yml",
    ".config/containers/auth.json",
    ".m2/settings.xml",
    ".m2/settings-security.xml",
    "settings-security.xml",
    # Google / Firebase
    "application_default_credentials.json",
    "service_account.json",
    "serviceAccountKey.json",
    "service-account-key.json",
    "prod-serviceaccount.json",
    "firebase-adminsdk-abc12.json",
    "myproj-firebase-adminsdk-x1y2z-0123456789.json",
    "client_secret.json",
    "client_secret_1234-abc.apps.googleusercontent.com.json",
    "credentials.json",
    # Terraform
    "prod.tfvars",
    "env/staging.tfvars",
    "prod.tfvars.json",
    "terraform.tfstate",
    "terraform.tfstate.backup",
    "env/prod/terraform.tfstate",
    "terraform.rc",
    # env files by suffix
    "production.env",
    "docker/app.env",
    ".flaskenv",
    # keys
    "id_dsa",
    "id_dsa.pub",
    "deploy.ppk",
    "svc.keytab",
    "vault.kdbx",
    # tool credential stores
    ".my.cnf",
    ".mylogin.cnf",
    ".vault-token",
    ".config/gh/hosts.yml",
    "secrets.json",
    "secret.json",
    "wp-config.php",
    "local.settings.json",
]

ALLOWED = [
    # templates stay reviewable
    ".yarnrc.yml.example",
    "prod.tfvars.example",
    "production.env.sample",
    "secrets.json.template",
    "wp-config-sample.php",
    # `auth.json` is a common translation and fixture name, so it is not on
    # the list (maintainer decision); only the containers config tree is.
    "auth.json",
    "locales/en/auth.json",
    ".composer/auth.json",
    # the same words in ordinary source
    "auth.py",
    "auth.json.ts",
    "src/credentials.py",
    "secrets.py",
    "service_account.py",
    "docs/service-account.md",
    "client_secret_validator.go",
    # the directory-scoped rules do not reach outside their directory
    "settings.xml",
    "config/settings.xml",
    "inventory/hosts.yml",
    ".config/app/hosts.yml",
    # Terraform source is not variables or state
    "main.tf",
    "variables.tf",
    "tfvars.md",
    "terraform.tfstate.d/README.md",
    # near misses
    "environment.ts",
    "env.py",
    "dotenv.py",
    "my.cnf.md",
    "tokenizer.json",
    "package.json",
    "config.json",
]


@pytest.mark.parametrize(
    "path",
    [
        ".ssh/id_rsa.example",
        ".aws/credentials.sample",
        ".gnupg/secring.gpg.template",
        ".config/gcloud/adc.json.example",
        ".config/gh/hosts.yml.sample",
        ".kube/config.example",
    ],
)
def test_a_template_suffix_does_not_reopen_a_credential_directory(path):
    """`.env.example` is a template. A file INSIDE a credential store is not
    made safe by ending in `.example`; the directory rule wins."""
    assert _is_secret_path(path)


@pytest.mark.parametrize("path", DENIED)
def test_a_credential_file_is_denied(path):
    assert _is_secret_path(path), f"{path} would be sent to the model"


@pytest.mark.parametrize("path", DENIED)
def test_the_match_ignores_case(path):
    assert _is_secret_path(path.upper())


@pytest.mark.parametrize("path", ALLOWED)
def test_an_ordinary_file_is_still_reviewed(path):
    assert not _is_secret_path(path), f"{path} would silently stop being reviewed"


def _git(repo, *args):
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()


SENTINEL = "SENTINEL-mxj5-do-not-transmit"
IN_SNAPSHOT_DENIED = [
    ".yarnrc.yml",
    "application_default_credentials.json",
    "prod.tfvars",
    "serviceAccountKey.json",
    "production.env",
    "terraform.tfstate",
]


@pytest.fixture
def snapshot(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", ".")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    for name in IN_SNAPSHOT_DENIED:
        (repo / name).write_text(f"token = {SENTINEL}\n")
    (repo / "main.py").write_text("print('reviewed')\n")
    (repo / "prod.tfvars.example").write_text('region = "example"\n')
    _git(repo, "add", "-A", "-f")
    _git(repo, "commit", "-qm", "init")
    monkeypatch.setattr(git_queries, "_cached_git_root", str(repo))
    monkeypatch.chdir(repo)
    monkeypatch.setenv("LLM_COUNCIL_FILE_SELECTION", "content")
    return _git(repo, "rev-parse", "HEAD")


@pytest.mark.parametrize("origin", ["explicit", "discovered"])
def test_selection_omits_them_from_a_real_snapshot(snapshot, origin):
    """The proof the report gave, at the selection chokepoint: committed, text,
    named or discovered, and still not selected."""
    paths = [*IN_SNAPSHOT_DENIED, "main.py", "prod.tfvars.example"]
    selected, omitted = asyncio.run(file_ops.select_blobs(snapshot, [(p, origin) for p in paths]))
    assert sorted(b.path for b in selected) == ["main.py", "prod.tfvars.example"]
    denied = {o.path: o.reason for o in omitted}
    assert denied == {name: "denied_secret" for name in IN_SNAPSHOT_DENIED}
    assert SENTINEL not in repr(selected) + repr(omitted)
