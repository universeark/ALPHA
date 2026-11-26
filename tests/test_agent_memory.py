"""Tests for ALPHA v2.0 Autonomous Agent, Memory, Reminders, and Endpoints."""
import sys
from pathlib import Path
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app.main import app
from app.services.agent_service import (
    agent_service,
    strip_thinking_tags,
    extract_code_artifacts,
)
from app.services.memory_service import memory_service
from app.services.rag_service import rag_service

client = TestClient(app)


def test_agent_tools_catalog():
    """Verify all 20 JARVIS, RAG, and full-laptop skills are registered."""
    catalog = agent_service.get_tools_catalog()
    names = {t["name"] for t in catalog}
    expected = {
        "web_search",
        "fetch_webpage",
        "open_application",
        "open_url",
        "play_youtube",
        "laptop_hardware",
        "gui_automate",
        "process_manager",
        "inspect_webcam",
        "get_system_health",
        "window_manager",
        "inspect_screen",
        "run_python_code",
        "run_powershell",
        "manage_laptop_files",
        "rag_documents",
        "remember_fact",
        "recall_memories",
        "manage_reminder",
        "clipboard_tool",
    }
    assert expected.issubset(names)
    assert len(catalog) == 20


def test_strip_thinking_tags_and_extract_artifacts():
    """Thinking tags should be stripped and code blocks extracted into artifacts."""
    raw = "<think>Checking math</think>\nHere is the script:\n```python\nx = 2 + 2\nprint(x)\n```"
    cleaned, thoughts = strip_thinking_tags(raw)
    assert "<think>" not in cleaned
    assert "Here is the script:" in cleaned
    assert "Checking math" in thoughts

    artifacts = extract_code_artifacts(cleaned)
    assert len(artifacts) == 1
    assert artifacts[0]["lang"] == "PYTHON"
    assert "print(x)" in artifacts[0]["code"]


@pytest.mark.asyncio
async def test_memory_and_reminder_lifecycle():
    """Verify SQLite session history, ChromaDB semantic memory, and reminders."""
    await memory_service.initialize()

    # Session history
    sid = "pytest_session_v2"
    await memory_service.clear_history(sid)
    await memory_service.save_message(sid, "user", "Hello ALPHA")
    await memory_service.save_message(sid, "assistant", "Hello Operator", model="qwen")
    hist = await memory_service.get_history(sid, limit=10)
    assert len(hist) == 2
    assert hist[0]["content"] == "Hello ALPHA"
    await memory_service.clear_history(sid)

    # Semantic memory
    saved = await memory_service.remember("Operator prefers Stark Cyan HUD theme", category="preference")
    assert saved["id"].startswith("mem_")
    recalled = await memory_service.recall("HUD theme preference", n_results=3)
    assert any("Stark Cyan" in m["fact"] for m in recalled)
    await memory_service.delete_memory(saved["id"])

    # Reminders
    rem = await memory_service.add_reminder("Check build status", delay_minutes=15)
    assert rem["id"] > 0
    active = await memory_service.list_reminders()
    assert any(r["id"] == rem["id"] for r in active)
    assert await memory_service.delete_reminder(rem["id"]) is True


@pytest.mark.asyncio
async def test_agent_local_tools_execution():
    """Verify local Python execution, health diagnostics, and workspace inspection tools."""
    health = await agent_service._tool_get_system_health()
    assert "cpu_percent" in health
    assert "ram_percent" in health
    assert health["ram_total_gb"] > 0

    py_out, artifact = await agent_service._tool_run_python_code("print(6 * 7)", title="math_test.py")
    assert py_out["returncode"] == 0
    assert py_out["stdout"].strip() == "42"
    assert artifact["title"] == "math_test.py"

    files = await agent_service._tool_workspace_files("list", ".")
    assert files["success"] is True
    assert len(files["entries"]) > 0

    # Confirmation gate for destructive power & recycle bin actions
    shut = await agent_service._tool_laptop_hardware("shutdown", confirm=False)
    assert shut.get("needs_confirmation") is True
    recycle = await agent_service._tool_workspace_files("empty_recycle_bin", confirm=False)
    assert recycle.get("needs_confirmation") is True

    # PowerShell safety guardrail blocks encoded/iex bypasses
    blocked = await agent_service._tool_run_powershell("powershell -EncodedCommand ZQBjAGgAbwA=")
    assert blocked.get("success") is False


@pytest.mark.asyncio
async def test_document_rag_lifecycle():
    """Verify Document RAG ingestion, semantic search, listing, and deletion."""
    res = await rag_service.ingest_bytes(
        "alpha_notes_test.md",
        b"# ALPHA Architecture\nALPHA uses ChromaDB for semantic document retrieval and Faster-Whisper for local STT.",
    )
    assert res["success"] is True
    assert res["chunks_indexed"] >= 1

    hits = await rag_service.search("How does ALPHA handle document retrieval?", n_results=3)
    assert any("ChromaDB" in h["excerpt"] for h in hits)

    docs = await rag_service.list_documents()
    assert any(d["source"] == "alpha_notes_test.md" for d in docs)

    deleted = await rag_service.delete_document("alpha_notes_test.md")
    assert deleted >= 1


def test_new_v2_routes():
    """Verify v2 agent, memory, reminder, laptop hardware, RAG, and system endpoints."""
    with TestClient(app) as tc:
        r_tools = tc.get("/api/v1/agent/tools")
        assert r_tools.status_code == 200
        assert r_tools.json()["count"] == 20

        r_info = tc.get("/api/v1/system/info")
        assert r_info.status_code == 200
        info = r_info.json()
        assert info["subsystems"]["tools_count"] == 20
        assert "rag_docs_count" in info["subsystems"]

        r_laptop = tc.get("/api/v1/laptop/status")
        assert r_laptop.status_code == 200
        lap = r_laptop.json()
        assert "battery" in lap and "network" in lap

        r_apps = tc.get("/api/v1/laptop/apps?q=calc")
        assert r_apps.status_code == 200
        assert r_apps.json()["count"] >= 1

        r_rag = tc.get("/api/v1/rag/documents")
        assert r_rag.status_code == 200
        assert "documents" in r_rag.json()

        r_mem = tc.get("/api/v1/memory/list")
        assert r_mem.status_code == 200
        assert "memories" in r_mem.json()

        r_rem = tc.get("/api/v1/reminders")
        assert r_rem.status_code == 200
        assert "reminders" in r_rem.json()
