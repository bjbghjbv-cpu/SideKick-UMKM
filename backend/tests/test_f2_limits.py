"""F2: truncated model output is its own provider error; a run has an overall deadline (mocked providers only)."""
import json

import httpx2 as httpx
import pytest

import sidekick.pipeline as pipeline
from conftest import register
from helpers_ai import SETTINGS
from sidekick.config import Settings
from sidekick.providers import DeepSeekProvider, LiveProvider, ProviderError
from sidekick.roles import ReactionInput
from test_analysis import COFFEE, base, live, net, product, sql, start  # noqa: F401  (fixtures)


def _ds(finish, text='{"persona_id": "x", "attitu'):
    def handler(req):
        return httpx.Response(200, json={"model": "m", "choices": [{"message": {"content": text}, "finish_reason": finish}]})
    return DeepSeekProvider(settings=Settings(live_flag=True, deepseek_key="k"), transport=httpx.MockTransport(handler))


def test_deepseek_truncation_is_a_distinct_provider_error():
    with pytest.raises(ProviderError) as e:
        _ds("length")._ask("reaction", {})
    assert "terpotong" in e.value.reason and "attitu" not in e.value.reason   # raw text only in the log


def test_deepseek_normal_stop_still_returns_text():
    assert _ds("stop", "{}")._ask("reaction", {})[0] == "{}"


def test_run_deadline_fails_cleanly_and_never_reports_complete(live, net, db, monkeypatch):
    monkeypatch.setattr(pipeline, "RUN_DEADLINE_S", 0)
    a = register(live)
    pid = product(live, a)
    rid = start(live, a, pid).json()["run_id"]
    r = live.get(f"/businesses/{a['bid']}/analysis-runs/{rid}", headers=a["h"]).json()
    assert r["status"] in ("gagal", "sebagian") and r["can_retry"]
    assert "batas waktu" in r["failure_reason"]
    assert net.calls["reaction"] == 0   # stopped between steps, no persona call after the deadline
    monkeypatch.setattr(pipeline, "RUN_DEADLINE_S", 240)
    again = live.post(f"/businesses/{a['bid']}/analysis-runs/{rid}/retry", json={}, headers=a["h"])
    assert again.status_code == 202
    assert live.get(f"/businesses/{a['bid']}/analysis-runs/{rid}", headers=a["h"]).json()["status"] == "selesai"
