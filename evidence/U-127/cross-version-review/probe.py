"""Run with two trusted source exports. Every installation and AU is temporary."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile


def install(release, config, source, label, root):
    files = {p.relative_to(source).as_posix(): p.read_bytes()
             for p in (source / "ai_union").rglob("*.py")}
    files["scripts/release_package.py"] = (source / "scripts/release_package.py").read_bytes()
    # Same toolchain stand-ins as the release unit tests. Exercise both real AU readers.
    files["requirements-harness.lock"] = b""
    manifest = dict(schema_version=1, release_id=label, source_state="controlled",
                    git_baseline="0" * 40, core_schemas={"auth": 2, "catalog": 1},
                    core_au_schemas=list(range(1, 8)), core_work_execution="sealed-utf8-v1",
                    toolchain={"bun": "Python " + sys.version.split()[0]},
                    files={k: dict(size=len(v), sha256=release.digest(v)) for k, v in files.items()})
    archive = root / (label + ".zip")
    with zipfile.ZipFile(archive, "w") as z:
        for path, data in files.items():
            z.writestr(path, data)
        z.writestr("manifest.json", release.encoded(manifest))
    release.install(archive, config)


# Let every preflight subprocess finish. Stop immediately before starting a service.
ENTRY = """
import sys
sys.path.insert(0, '.')
from scripts import release_package as release
def before_spawn(event, args):
    if event == 'subprocess.Popen' and '--root' in args[1]:
        print('reached-console-spawn')
        raise SystemExit(0)
sys.addaudithook(before_spawn)
raise SystemExit(release.main(sys.argv[1:]))
"""


def exercise(first, second, size, root):
    from tests.test_business_materials import BusinessMaterialsTests
    from scripts import release_package as release

    case = BusinessMaterialsTests()
    try:
        case.setUp()
        db = (case.database(), case.root / "console.sqlite3")
        case.stop()
        private = root / "private"
        private.mkdir()
        config_file = private / "modeld.json"
        for role in ("admin", "worker"):
            path = private / role
            path.write_text(role * 8, encoding="ascii")
            path.chmod(0o600)
        config_file.write_text(json.dumps(dict(origin="http://127.0.0.1:1", state_directory="state",
                                               admin_token_file="admin", worker_token_file="worker")))
        config_file.chmod(0o600)
        host = root / "host.json"
        host.write_text(json.dumps(dict(installation_root=str(root / "code"), console_state=str(case.root),
                                       modeld_config=str(config_file), python=sys.executable,
                                       bun=sys.executable, console_port=8766)))
        config = release.read_config(host)
        pointer = config["installation_root"] / "current.json"
        for label, source in (("first", first), ("second", second)):
            install(release, config, source, label, root)

        def hashes():
            return [hashlib.sha256(p.read_bytes()).hexdigest() for p in db]

        original = hashes()
        errors = []

        def check(caller, action, target, expected):
            before = pointer.read_bytes() if pointer.exists() else None
            args = [action, target, "--config", str(host)]
            if action != "run":
                args.append("--services-stopped")
            proc = subprocess.run([sys.executable, "-I", "-B", "-c", ENTRY, *args],
                                  cwd=caller, capture_output=True, text=True, timeout=45)
            case.assertIn(proc.returncode, (0, 1))
            ok = proc.returncode == 0
            if ok and action == "run":
                case.assertIn("reached-console-spawn", proc.stdout)
            if not ok or action == "run":
                case.assertEqual(pointer.read_bytes(), before)
            else:
                case.assertEqual(release.selected(config).name, target)
            case.assertEqual(hashes(), original)
            if not ok and expected:
                case.assertIn("Core catalog compatibility cannot be verified", proc.stderr)
            elif not ok:
                case.assertIn("Candidate rejected persisted AU", proc.stderr)
            row = [size, caller.name, action, target, "pass" if ok else "reject",
                   "expected" if ok == expected else "UNEXPECTED"]
            print(json.dumps(row), flush=True)
            if ok != expected:
                errors.append(row)

        # Simulate returning to a host with a stale first-batch selection.
        check(first, "activate", "first", True)
        case.start()
        status, result, _ = case.material(content="x" * size, name="example.md")
        case.assertEqual(status, 200)
        case.assertEqual(result["receipt"]["status"], "succeeded")
        case.assertEqual(result["receipt"]["material"]["bytes"], size)
        case.assertFalse(case.provider.posts)
        case.stop()
        original = hashes()
        check(second, "run", "console", size <= 65536)
        check(first, "activate", "second", True)
        check(second, "activate", "second", True)
        check(second, "rollback", "first", size <= 65536)
        check(second, "activate", "second", True)
        check(second, "run", "console", True)
        check(first, "run", "console", True)
        check(first, "rollback", "first", size <= 65536)
        return errors
    finally:
        case.doCleanups()


if __name__ == "__main__":
    early, late = (Path(x).resolve() for x in sys.argv[1:])
    sys.path.insert(0, str(late))
    failures = []
    for count in (65536, 65537):
        with tempfile.TemporaryDirectory() as folder:
            failures.extend(exercise(early, late, count, Path(folder).resolve()))
    print(f"{len(failures)} unexpected decisions; AU, catalog and rejected pointers preserved")
    sys.exit(int(bool(failures)))
