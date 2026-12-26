"""What every jailed subprocess's environment carries whatever it declares: where uv may put a
MANAGED PYTHON (a default), and Playwright's browser collection switched off (forced)."""

from pathlib import Path

import pytest
import yaml

from rsched.execution import childenv, shellrun, utils_run
from rsched.sandbox import sandbox
from rsched.utils import library

UTIL = (
    "# /// script\n# dependencies = []\n# ///\n"
    '"""plainish — fixture util declaring nothing.\n\n'
    "usage:\n  gu plainish list [--json]\n"
    "calls: (none)\nsecrets: (none)\ntags: t\nnet: none\nfs: none\n"
    '"""\nprint("ok")\n'
)


def test_the_managed_python_root_is_under_the_writable_cache():
    """`.cache` is the one jail-RW toolchain root the daemon user owns. The XDG default
    (`.local/share/uv/python`) is the unwritable one R3631 died on."""
    home = Path("/home/someone")
    assert childenv.uv_python_dir(home) == "/home/someone/.cache/uv/python"
    assert ".local/share" not in childenv.uv_python_dir(home)


def test_a_value_already_set_wins():
    """A DEFAULT, never an override: the operator or a test may put the toolchain elsewhere."""
    kept = childenv.with_uv_default({"UV_PYTHON_INSTALL_DIR": "/opt/pythons"})
    assert kept["UV_PYTHON_INSTALL_DIR"] == "/opt/pythons"
    # an EMPTY value is not a choice — it would leave uv on its unwritable default
    filled = childenv.with_uv_default({"UV_PYTHON_INSTALL_DIR": "", "HOME": "/home/someone"})
    assert filled["UV_PYTHON_INSTALL_DIR"] == "/home/someone/.cache/uv/python"


def test_the_default_follows_the_env_s_own_home():
    """A jailed child's HOME is the one its policy gave it; the toolchain root must land inside
    THAT home, not the daemon's."""
    out = childenv.with_uv_default({"HOME": "/home/jailed", "PATH": "/usr/bin"})
    assert out["UV_PYTHON_INSTALL_DIR"] == "/home/jailed/.cache/uv/python"
    assert out["PATH"] == "/usr/bin"          # nothing else is touched


def test_every_util_subprocess_inherits_it(tmp_path, monkeypatch):
    """The seam, not the helper: `childenv.util_env` composes every util's environment."""
    library.ensure_library(tmp_path)
    library.write_util_file(tmp_path, "plainish", UTIL)
    monkeypatch.setattr("rsched.secrets.store.load_secrets", dict)
    env = childenv.util_env(tmp_path, "plainish", args=["list"])
    assert env["UV_PYTHON_INSTALL_DIR"].endswith("/.cache/uv/python")


def test_the_scripts_venv_build_uses_the_same_default():
    """The per-routine scripts venv is the OTHER uv call site — `uv venv` / `uv pip install` in
    `scriptenv.ensure_env`, which starts from this process's environment rather than a scoped
    one. Both runners must agree, or a script gets a toolchain a util does not."""
    source = Path("src/rsched/execution/scriptenv.py").read_text()
    assert "childenv.build_environ()" in source
    assert "env=dict(os.environ)" not in source
    assert childenv.build_environ()["UV_PYTHON_INSTALL_DIR"].endswith("/.cache/uv/python")


def test_with_gc_off_forces_the_switch_over_a_callers_value() -> None:
    """A caller's own `0` loses: inside a jail the collection's verdict is always wrong."""
    env = childenv.with_browser_gc_off({"PATH": "/bin", childenv.BROWSER_GC_SWITCH: "0"})
    assert env == {"PATH": "/bin", childenv.BROWSER_GC_SWITCH: "1"}


def test_scoped_env_carries_the_switch(monkeypatch) -> None:
    """The one env builder behind util, script, shell and gate calls hands the switch on."""
    monkeypatch.delenv(childenv.BROWSER_GC_SWITCH, raising=False)
    monkeypatch.setattr("rsched.secrets.store.load_secrets", dict)
    assert childenv.scoped_env(set())[childenv.BROWSER_GC_SWITCH] == "1"


#: Everything the daemon's or a sidecar's environment is given as a credential or bearer: what
#: `src/` reads from it, what the compose files pass, what the model gateway and backup take.
DAEMON_CREDENTIALS = (
    "RSCHED_ADMIN_TOKEN", "RSCHED_API_TOKEN", "BROWSER_CDP_TOKEN", "DESKTOP_VM_TOKEN",
    "DESKTOP_OPERATOR_TOKEN", "OTARI_API_KEY", "CLIPROXY_MANAGEMENT_KEY", "DISCORD_BOT_TOKEN",
    "RSCHED_MIRROR_SSH_KEY", "GH_TOKEN", "GITHUB_TOKEN", "GITHUB_PAT", "GOOGLE_CLIENT_SECRET",
    "VAPID_PRIVATE_KEY", "OPENROUTER_VISION_KEY", "SMTP_PASSWORD", "PGPASSWORD", "MYSQL_PWD",
    "SESSION_COOKIE", "GOOGLE_APPLICATION_CREDENTIALS", "TELEGRAM_API_HASH", "REGISTRY_AUTH",
    "some_token")


@pytest.fixture
def daemon_env(monkeypatch):
    """A daemon started with every one of those set, and a secrets store that knows none."""
    monkeypatch.setattr("rsched.secrets.store.load_secrets", dict)
    for name in (*DAEMON_CREDENTIALS, *childenv.STRIP_VARS):
        monkeypatch.setenv(name, "daemon-only-credential")


def _carried(env: dict[str, str]) -> set[str]:
    return {name for name, value in env.items() if value == "daemon-only-credential"}


@pytest.mark.usefixtures("daemon_env")
def test_no_credential_of_the_daemons_own_reaches_a_child_that_declares_none():
    """The store cannot name what was only ever set in the environment, so the NAME decides."""
    assert _carried(childenv.scoped_env(set())) == set()


@pytest.mark.usefixtures("daemon_env")
def test_a_dependency_install_holds_no_credential():
    """A package's build runs its author's code with the network open."""
    assert _carried(childenv.build_environ()) == set()


@pytest.mark.usefixtures("daemon_env")
def test_the_util_prewarm_installs_with_that_same_environment(tmp_path, monkeypatch):
    seen: dict[str, str] = {}
    monkeypatch.setattr(utils_run.process, "run_jailed",
                        lambda _cmd, *, env, **_kw: seen.update(env))
    utils_run.prewarm_script_deps("main.py", sandbox.SandboxPolicy(mode="off"), tmp_path)
    assert seen["PATH"]
    assert _carried(seen) == set()


@pytest.mark.usefixtures("daemon_env")
def test_a_declared_credential_set_only_in_the_daemons_environment_still_arrives():
    """The console counts such a variable as set; a decline withholds it like any other."""
    assert _carried(childenv.scoped_env({"BROWSER_CDP_TOKEN"})) == {"BROWSER_CDP_TOKEN"}
    assert _carried(childenv.scoped_env({"BROWSER_CDP_TOKEN"},
                                        withhold={"BROWSER_CDP_TOKEN"})) == set()


@pytest.mark.usefixtures("daemon_env")
def test_a_declared_credential_of_the_daemons_own_is_redacted_from_the_output():
    """What the declaration put into the environment, the capture must not hand back."""
    env = childenv.scoped_env({"BROWSER_CDP_TOKEN"})
    assert childenv.injected_secrets(env) == {"BROWSER_CDP_TOKEN": "daemon-only-credential"}


@pytest.mark.usefixtures("daemon_env")
def test_no_declaration_obtains_the_admin_token(monkeypatch):
    """It lifts the gates a run is held to, so neither a declaration nor a stored copy passes."""
    monkeypatch.setattr("rsched.secrets.store.load_secrets",
                        lambda: {"RSCHED_ADMIN_TOKEN": "daemon-only-credential"})
    assert _carried(childenv.scoped_env({"RSCHED_ADMIN_TOKEN"})) == set()


@pytest.mark.usefixtures("daemon_env")
def test_a_shell_command_cannot_print_the_admin_token(tmp_path):
    """End to end, through the seam every jailed command crosses."""
    result = shellrun.run_shell("env", policy=sandbox.SandboxPolicy(mode="permissive"),
                                libraries_home=tmp_path, cwd=tmp_path)
    assert "PATH=" in result["stdout"]
    assert "daemon-only-credential" not in result["stdout"]


@pytest.mark.parametrize("name", ["PATH", "HOME", "PWD", "OLDPWD", "LANG", "HTTPS_PROXY",
                                  "SSL_CERT_FILE", "UV_CACHE_DIR", "TOKENIZERS_PARALLELISM",
                                  "XDG_RUNTIME_DIR", "RSCHED_CONFIG"])
def test_an_ordinary_variable_is_no_credential(name):
    assert not childenv.credential_name(name)


def test_every_credential_a_compose_service_is_given_is_named_as_one():
    """A sidecar's bearer an operator also exports to the daemon is withheld by the same rule."""
    services = yaml.safe_load(Path("docker-compose.yml").read_text(encoding="utf-8"))["services"]
    names = {n for spec in services.values() for n in spec.get("environment") or {}}
    assert {n for n in names if childenv.credential_name(n)} == {
        "BROWSER_CDP_TOKEN", "DESKTOP_VM_TOKEN", "DESKTOP_OPERATOR_TOKEN"}


def test_a_url_loses_its_password_unless_the_call_declares_the_variable(monkeypatch):
    """The name says nothing about it, and an undeclared proxy still names its host."""
    monkeypatch.setattr("rsched.secrets.store.load_secrets", dict)
    url = "http://me:hunter22@proxy:3128"
    monkeypatch.setenv("HTTPS_PROXY", url)
    monkeypatch.setenv("PLAIN_URL", "http://proxy:3128")
    env = childenv.scoped_env(set())
    assert env["HTTPS_PROXY"] == env["PLAIN_URL"] == "http://proxy:3128"
    assert childenv.build_environ()["HTTPS_PROXY"] == "http://proxy:3128"
    declared = childenv.scoped_env({"HTTPS_PROXY"})
    assert declared["HTTPS_PROXY"] == url
    assert childenv.injected_secrets(declared)["HTTPS_PROXY"] == url
    assert "PLAIN_URL" not in childenv.injected_secrets(declared)
    assert childenv.daemon_only({"HTTPS_PROXY", "PLAIN_URL"}) == {"HTTPS_PROXY": url}
    assert childenv.scoped_env({"HTTPS_PROXY"}, withhold={"HTTPS_PROXY"})[
        "HTTPS_PROXY"] == "http://proxy:3128"
