"""Detect repo language / framework / build strategy.

Strategy:
  1. Rule-based fast path: look for marker files.
       requirements.txt / pyproject.toml  -> python
       package.json                       -> nodejs
       go.mod                             -> go
       pom.xml / build.gradle             -> java
       Cargo.toml                         -> rust
  2. Framework detection by scanning the marker file contents.
       fastapi / flask / django / express / gin / spring-boot ...
  3. Build strategy:
       Dockerfile exists       -> existing_dockerfile
       lang detected, no DF    -> llm_generated_dockerfile (placeholder for now)
       neither                 -> unknown (raise NeedHumanError upstream)
  4. Deploy strategy:
       k8s/ folder OR *.yaml at root with kind:Deployment -> kubernetes (mock)
       else                                               -> docker_local

This is fully rule-based today. The Detect *stage* (not this module) is where
an LLM can be invoked to second-guess the rules or to read README for hints.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from pipeline.context import RepoMeta


_LANG_MARKERS: list[tuple[str, str]] = [
    ("requirements.txt", "python"),
    ("pyproject.toml", "python"),
    ("Pipfile", "python"),
    ("package.json", "nodejs"),
    ("go.mod", "go"),
    ("pom.xml", "java"),
    ("build.gradle", "java"),
    ("build.gradle.kts", "java"),
    ("Cargo.toml", "rust"),
    ("composer.json", "php"),
    ("Gemfile", "ruby"),
]


# (language, marker_filename, pattern) -> framework name
_FRAMEWORK_PATTERNS: list[tuple[str, str, re.Pattern[str], str]] = [
    ("python", "requirements.txt", re.compile(r"^fastapi\b", re.MULTILINE | re.IGNORECASE), "fastapi"),
    ("python", "pyproject.toml",   re.compile(r"fastapi",   re.IGNORECASE),                  "fastapi"),
    ("python", "requirements.txt", re.compile(r"^flask\b",  re.MULTILINE | re.IGNORECASE),   "flask"),
    ("python", "requirements.txt", re.compile(r"^django\b", re.MULTILINE | re.IGNORECASE),   "django"),
    ("nodejs", "package.json",     re.compile(r'"express"', re.IGNORECASE),                  "express"),
    ("nodejs", "package.json",     re.compile(r'"next"',    re.IGNORECASE),                  "nextjs"),
    ("nodejs", "package.json",     re.compile(r'"fastify"', re.IGNORECASE),                  "fastify"),
    ("go",     "go.mod",           re.compile(r"gin-gonic/gin"),                             "gin"),
    ("java",   "pom.xml",          re.compile(r"spring-boot", re.IGNORECASE),                "spring-boot"),
]


# (framework, port_or_path) hints. Used when we can't read the code.
_FRAMEWORK_DEFAULTS: dict[str, tuple[int, str]] = {
    "fastapi":     (8000, "/healthz"),
    "flask":       (5000, "/health"),
    "django":      (8000, "/"),
    "express":     (3000, "/"),
    "nextjs":      (3000, "/"),
    "fastify":     (3000, "/"),
    "gin":         (8080, "/"),
    "spring-boot": (8080, "/actuator/health"),
}


@dataclass
class _DetectInputs:
    repo: Path


def _detect_language(repo: Path) -> tuple[str, list[str]]:
    found: list[str] = []
    lang = "unknown"
    for marker, candidate_lang in _LANG_MARKERS:
        if (repo / marker).exists():
            found.append(marker)
            if lang == "unknown":
                lang = candidate_lang
    return lang, found


def _detect_framework(repo: Path, lang: str) -> str | None:
    for L, marker, pattern, fw in _FRAMEWORK_PATTERNS:
        if L != lang:
            continue
        p = repo / marker
        if not p.exists():
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if pattern.search(text):
            return fw
    return None


def _has_k8s_manifests(repo: Path) -> bool:
    k8s_dir = repo / "k8s"
    if k8s_dir.is_dir():
        for f in k8s_dir.iterdir():
            if f.suffix in {".yaml", ".yml"}:
                return True
    # Top-level: any *.yaml that contains "kind: Deployment"?
    for f in repo.glob("*.y*ml"):
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if re.search(r"^kind\s*:\s*Deployment", text, re.MULTILINE):
            return True
    return False


def detect_repo(repo_path: str) -> RepoMeta:
    """Pure-rule detection. Returns a RepoMeta with rationale."""
    repo = Path(repo_path)
    if not repo.exists():
        raise FileNotFoundError(f"Repo path does not exist: {repo_path}")

    lang, package_files = _detect_language(repo)
    framework = _detect_framework(repo, lang) if lang != "unknown" else None
    has_dockerfile = (repo / "Dockerfile").exists()
    has_k8s = _has_k8s_manifests(repo)

    # Build strategy
    if has_dockerfile:
        build_strategy = "existing_dockerfile"
    elif lang != "unknown":
        build_strategy = "llm_generated_dockerfile"
    else:
        build_strategy = "unknown"

    # Deploy strategy
    deploy_strategy = "kubernetes" if has_k8s else "docker_local"

    # Defaults
    port, health = (None, None)
    if framework and framework in _FRAMEWORK_DEFAULTS:
        port, health = _FRAMEWORK_DEFAULTS[framework]

    rationale_bits = [
        f"language={lang}",
        f"framework={framework or 'unknown'}",
        f"dockerfile={'yes' if has_dockerfile else 'no'}",
        f"k8s_manifests={'yes' if has_k8s else 'no'}",
        f"build_strategy={build_strategy}",
        f"deploy_strategy={deploy_strategy}",
    ]

    return RepoMeta(
        language=lang,
        framework=framework,
        has_dockerfile=has_dockerfile,
        has_k8s_manifests=has_k8s,
        package_files=package_files,
        suggested_port=port,
        suggested_health_path=health,
        build_strategy=build_strategy,
        deploy_strategy=deploy_strategy,
        rationale="; ".join(rationale_bits),
    )
