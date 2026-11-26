"""The opt-in worker deployment and the read-only Claude skill collector."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from automation_support import batch_of, drive, make_service, sandbox_config_path, tick
from apm.automation.enums import ApprovalType

__all__ = ["make_service", "sandbox_config_path"]

ROOT = Path(__file__).resolve().parents[1]
OVERLAY = yaml.safe_load((ROOT / "docker-compose.worker.yml").read_text())
WORKER = OVERLAY["services"]["worker"]
SKILL = ROOT / ".claude" / "skills" / "apm-log-analyst"


def test_the_worker_runs_the_same_image_hardened_and_serves_nothing():
    assert WORKER["image"] == "arcos-package-manager:latest"
    assert WORKER["command"][:3] == ["apm", "automation", "worker"]
    assert "ports" not in WORKER
    assert WORKER["read_only"] is True and WORKER["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in WORKER["security_opt"]
    assert not WORKER.get("privileged")
    assert not any("docker.sock" in v for v in WORKER["volumes"])


def test_the_worker_reads_config_read_only_and_shares_state_with_the_api():
    assert "./config:/app/config:ro" in WORKER["volumes"]
    assert "apm-state:/var/lib/apm-state" in WORKER["volumes"]
    assert "apm-state:/var/lib/apm-state" in OVERLAY["services"]["app"]["volumes"]
    assert WORKER["environment"]["APM_AUTOMATION_DB"] == \
        OVERLAY["services"]["app"]["environment"]["APM_AUTOMATION_DB"]


def test_worker_secrets_come_only_from_the_environment_file():
    assert WORKER["env_file"] == [".env"]
    text = (ROOT / "docker-compose.worker.yml").read_text()
    for name in ("APM_JENKINS_API_TOKEN=", "APM_SLACK_WEBHOOK_URL=", "APM_SMTP_PASSWORD="):
        assert name not in text
    ssh = [v for v in WORKER["volumes"] if ".ssh" in v]
    assert ssh and all(v.endswith(":ro") for v in ssh)


def test_the_skill_is_read_only_by_declaration():
    text = (SKILL / "SKILL.md").read_text()
    front = yaml.safe_load(text.split("---")[1])
    assert front["name"] == "apm-log-analyst"
    tools = front["allowed-tools"]
    assert "Write" not in tools and "Edit" not in tools
    assert "Bash(python3 .claude/skills/apm-log-analyst/collect.py:*)" in tools
    assert "Never declare success" in text and "Confirmed facts" in text


def test_the_collector_reads_a_real_run_and_cannot_write(make_service, tmp_path):
    service = make_service()
    worker = tick(service)
    drive(service, worker, lambda: batch_of(service, "st7")["status"] == "FAILED",
          [ApprovalType.UPDATE_SELECTION, ApprovalType.CHERRY_PICK])
    db = service.store.path
    batch = batch_of(service, "st7")
    out = subprocess.run([sys.executable, str(SKILL / "collect.py"), "--db", str(db),
                          "--batch", str(batch["id"])], capture_output=True, text=True, check=True)
    evidence = json.loads(out.stdout)
    assert evidence["batch"]["status"] == "FAILED"
    assert evidence["builds"][0]["failure_category"] == "COMPILE_ERROR"
    assert any("error:" in line for line in evidence["builds"][0]["diagnosis_evidence"])
    summary = json.loads(subprocess.run(
        [sys.executable, str(SKILL / "collect.py"), "--db", str(db), "--summary"],
        capture_output=True, text=True, check=True).stdout)
    assert summary["batches"]

    sys.path.insert(0, str(SKILL))
    try:
        import collect  # noqa: WPS433 - the skill's own module
    finally:
        sys.path.remove(str(SKILL))
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        collect.Db(db).db.execute("DELETE FROM batches")
