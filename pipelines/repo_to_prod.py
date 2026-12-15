"""The main `repo → production` pipeline definition.

This is the "config", not the engine. Want a different flow? Compose a
different list of Stages.
"""

from __future__ import annotations

from pipeline import Pipeline
from strategies.build import BuildStage
from strategies.clone import CloneStage
from strategies.deploy import DeployStage
from strategies.detect import DetectStage
from strategies.push import PushStage
from strategies.verify import VerifyStage


def build_repo_to_prod() -> Pipeline:
    return Pipeline(
        name="repo_to_prod",
        description="Git repo → running service (clone → detect → build → push → deploy → verify)",
        stages=[
            CloneStage(),
            DetectStage(),
            BuildStage(),
            PushStage(),
            DeployStage(),
            VerifyStage(),
        ],
    )
