"""Run with: python -m unittest discover -s scripts/tests -v.

Walk the actual tree (including untracked projects), not Git's file index.
Generated dependency stores and build outputs are pruned before traversal.
"""
import os
from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[2]
PRUNED = {
    ".git", "node_modules", "vendor", ".venv", "venv", "target", "dist",
    "build", ".next", ".cache", "__pycache__", "generated-artifacts",
}
MANIFESTS = {
    "package.json", "package-lock.json", "npm-shrinkwrap.json",
    "pnpm-workspace.yaml", "pnpm-lock.yaml", "yarn.lock", "bun.lock",
    "pyproject.toml", "poetry.lock", "uv.lock", "Pipfile", "Pipfile.lock",
    "setup.py", "setup.cfg", "Gemfile", "Gemfile.lock", "go.mod", "go.sum",
    "Cargo.toml", "Cargo.lock", "pom.xml", "composer.json", "composer.lock",
}
VULNERABLE = {
    "pillow": ["11.0.0"],
    "python-multipart": ["0.0.12"],
    "transformers": ["4.53.3"],
    "sentencepiece": ["0.2.0"],
    "python-jose": ["3.3.0"],
    "torch": ["2.7.1", "2.8.0"],
    "protobuf": ["5.28.3"],
    "js-yaml": ["4.2.0"],
    "fast-uri": ["3.1.3"],
    "esbuild": ["0.27.3"],
}


def manifests(root=ROOT):
    for directory, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in PRUNED]
        for name in files:
            if (
                name in MANIFESTS
                or name.startswith(("requirements", "build.gradle", "Dockerfile"))
                or name.endswith((".csproj", ".fsproj"))
            ):
                yield Path(directory) / name


def pins(path):
    """Read exact requirement, npm JSON, and pnpm lock/catalog pins."""
    text = path.read_text()
    found = []
    for package, versions in VULNERABLE.items():
        for version in versions:
            pattern = (
                rf'(?im)(?<![\w-])["\']?{re.escape(package)}["\']?'
                rf'(?:==|@|:\s*["\']?)'
                rf'{re.escape(version)}(?:\+[a-z0-9]+)?(?![\w.+-])'
            )
            if re.search(pattern, text):
                found.append(f"{package}@{version}")
    return found


class SecurityDependencyTests(unittest.TestCase):
    def test_worker_uses_stable_python_and_excludes_qwen_demo_dependencies(self):
        dockerfile = (ROOT / "services/worker/Dockerfile").read_text()
        self.assertRegex(dockerfile, r"uv python install 3\.11\.\d+ --no-bin")
        self.assertIn('sys.version_info.releaselevel == "final"', dockerfile)
        self.assertIn("get_int_max_str_digits", dockerfile)
        self.assertNotRegex(dockerfile, r"(?m)^\s+python3\.11(?:-dev|-venv)?\s+\\")
        start = dockerfile.index("RUN pip install --no-cache-dir --no-deps qwen-tts")
        end = dockerfile.index("COPY scripts/patch_tts_compat.py", start)
        self.assertNotRegex(dockerfile[start:end], r"\bgradio\b")

    def test_lipsync_runtime_does_not_downgrade_protobuf_for_unused_mediapipe(self):
        dockerfile = (ROOT / "services/worker/Dockerfile").read_text()
        start = dockerfile.index("RUN python3.11 -m venv /opt/latentsync-venv")
        end = dockerfile.index("# The V3 language packs", start)
        runtime = dockerfile[start:end]
        self.assertNotIn("mediapipe==", runtime)
        self.assertIn("protobuf==5.29.6", runtime)
        self.assertIn("diffusers==0.38.0", runtime)
        self.assertIn("import scripts.inference", runtime)
        self.assertIn("pip uninstall -y onnxruntime", runtime)

    def test_no_reported_vulnerable_pin_in_any_manifest(self):
        failures = [(str(p.relative_to(ROOT)), pins(p)) for p in manifests() if pins(p)]
        self.assertEqual(failures, [], f"Vulnerable pins remain: {failures}")

    def test_worker_direct_pins_match_compiled_lock(self):
        source = ROOT / "services/worker/requirements.in"
        lock = ROOT / "services/worker/requirements.txt"
        def read(path):
            return {
                name.lower().replace("_", "-").replace(".", "-"): version
                for name, version in re.findall(
                    r"(?m)^([\w.-]+)==([^\s;]+)", path.read_text()
                )
            }
        direct, resolved = read(source), read(lock)
        self.assertTrue(direct)
        for name, version in direct.items():
            with self.subTest(package=name):
                self.assertEqual(resolved.get(name), version)

    def test_no_jose_imports_remain_after_removing_unused_package(self):
        for path in (ROOT / "services/api").rglob("*.py"):
            with self.subTest(path=path):
                self.assertIsNone(
                    re.search(r"(?m)^\s*(?:from jose\b|import jose\b)", path.read_text())
                )


if __name__ == "__main__":
    unittest.main()
