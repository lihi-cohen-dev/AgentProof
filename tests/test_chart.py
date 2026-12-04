import importlib.util
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_chart_module():
    spec = importlib.util.spec_from_file_location("make_chart", os.path.join(ROOT, "scripts", "make_chart.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_chart_ignores_demo_runs_with_the_fake_model(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    results = tmp_path / "results"
    results.mkdir()
    (results / "agent_results_20260101_000000.json").write_text(
        json.dumps([{"task": "t", "variant": "edge_cases", "model": "qwen2.5-coder:7b"}]))
    (results / "agent_results_20260102_000000.json").write_text(
        json.dumps([{"task": "t", "variant": "edge_cases", "model": "scripted"}]))
    latest = load_chart_module().latest_file_per_variant()
    assert os.path.basename(latest["edge_cases"][0]) == "agent_results_20260101_000000.json"


def test_chart_keeps_the_newest_file_for_each_model_and_variant(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    results = tmp_path / "results"
    results.mkdir()
    runs = {
        "agent_results_20260101_000000.json": [{"task": "t", "variant": "no_hint"}],  # old file, no model field
        "agent_results_20260102_000000.json": [{"task": "t", "variant": "no_hint", "model": "llama3.2:3b"}],
        "agent_results_20260103_000000.json": [{"task": "t", "variant": "no_hint", "model": "llama3.2:3b"}],
    }
    for name, data in runs.items():
        (results / name).write_text(json.dumps(data))
    latest = load_chart_module().latest_files()
    assert set(latest) == {("qwen2.5-coder:7b", "no_hint"), ("llama3.2:3b", "no_hint")}
    assert os.path.basename(latest[("llama3.2:3b", "no_hint")][0]) == "agent_results_20260103_000000.json"


def test_chart_skips_runs_with_a_different_step_limit(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    results = tmp_path / "results"
    results.mkdir()
    (results / "agent_results_20260101_000000.json").write_text(
        json.dumps([{"task": "t", "variant": "self_tests", "model": "qwen2.5-coder:7b"}]))
    (results / "agent_results_20260102_000000.json").write_text(
        json.dumps([{"task": "t", "variant": "self_tests", "model": "qwen2.5-coder:7b", "max_steps": 20}]))
    latest = load_chart_module().latest_files()
    assert os.path.basename(latest[("qwen2.5-coder:7b", "self_tests")][0]) == "agent_results_20260101_000000.json"
