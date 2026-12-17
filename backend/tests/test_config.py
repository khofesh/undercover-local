from backend import db, versions


def test_version_1_is_seeded_current_from_the_instructions_file(client):
    versions_list = client.get("/api/config/versions").json()
    assert len(versions_list) == 1
    version = versions_list[0]
    assert version["version"] == 1
    assert version["current"] is True
    assert version["model"] == "openai/gpt-6-luna"
    assert version["reasoning_effort"] == "low"
    assert version["instructions"] == (db.INSTRUCTIONS / "claim.md").read_text(
        encoding="utf-8"
    )
    assert version["reason"]
    assert version["proposed_by"]
    assert version["approved_by"]
    assert version["created_at"]
    assert version["approved_at"]
    assert version["diff"] == {
        "instructions": [],
        "model_before": None,
        "model_after": "openai/gpt-6-luna",
        "reasoning_effort_before": None,
        "reasoning_effort_after": "low",
    }
    assert version["held_out_scores"] is None
    assert client.get("/api/config/current").json()["version"] == 1


def test_claim_configuration_has_no_scores(client):
    response = client.get("/api/config/claim")
    assert response.status_code == 200
    assert set(response.json()) == {"instructions", "model", "reasoning_effort"}
    assert "score" not in response.text
    assert "round" not in response.text
    assert "handler_decision" not in response.text
    assert "held_out" not in response.text


def test_new_version_records_who_proposed_and_approved_and_diffs_lines(client):
    created = client.post(
        "/api/config/versions",
        json={
            "instructions": "Line one.\nLine two changed.\nLine three added.\n",
            "model": "google/gemini-3.5-flash-lite",
            "reasoning_effort": "minimal",
            "reason": "A clearer and cheaper prompt.",
            "proposed_by": "Improver",
            "approved_by": "Dana Whitfield",
            "make_current": False,
        },
    )
    assert created.status_code == 200, created.text
    version = created.json()
    assert version["version"] == 2
    assert version["model"] == "google/gemini-3.5-flash-lite"
    assert version["reasoning_effort"] == "minimal"
    assert version["reason"] == "A clearer and cheaper prompt."
    assert version["proposed_by"] == "Improver"
    assert version["approved_by"] == "Dana Whitfield"
    assert version["created_at"]
    assert version["approved_at"]
    assert version["current"] is False
    diff = version["diff"]
    assert diff["model_before"] == "openai/gpt-6-luna"
    assert diff["model_after"] == "google/gemini-3.5-flash-lite"
    assert diff["reasoning_effort_before"] == "low"
    assert diff["reasoning_effort_after"] == "minimal"
    added = [line for line in diff["instructions"] if line.startswith("+")]
    removed = [line for line in diff["instructions"] if line.startswith("-")]
    assert any("Line three added." in line for line in added)
    assert any(
        "work one claim at a time" in line or "UnderCover Agent" in line
        for line in removed
    )

    listed = client.get("/api/config/versions").json()
    assert [v["version"] for v in listed] == [2, 1]
    assert listed[0]["diff"]["instructions"] == diff["instructions"]
    assert client.get("/api/config/versions/1").json()["current"] is True
    assert (
        client.get("/api/config/versions/2/claim").json()["instructions"]
        == "Line one.\nLine two changed.\nLine three added.\n"
    )
    assert client.get("/api/config/versions/99").status_code == 404
    assert client.get("/api/config/versions/99/claim").status_code == 404


def test_version_creation_refuses_models_outside_the_allowed_list(client):
    response = client.post(
        "/api/config/versions",
        json={
            "instructions": "New.",
            "model": "other/model",
            "reasoning_effort": "low",
            "reason": "Test.",
            "proposed_by": "Improver",
            "approved_by": "Dana Whitfield",
            "make_current": False,
        },
    )
    assert response.status_code == 422
    wrong_effort = client.post(
        "/api/config/versions",
        json={
            "instructions": "New.",
            "model": "openai/gpt-6-luna",
            "reasoning_effort": "high",
            "reason": "Test.",
            "proposed_by": "Improver",
            "approved_by": "Dana Whitfield",
            "make_current": False,
        },
    )
    assert wrong_effort.status_code == 422


def test_unified_lines_shows_additions_and_removals():
    lines = versions.unified_lines("a\nb\nc", "a\nB\nc\nd")
    assert "-b" in lines
    assert "+B" in lines
    assert "+d" in lines
    assert all(not line.startswith(("---", "+++")) for line in lines)


def test_new_version_can_replace_the_current_one(client):
    created = client.post(
        "/api/config/versions",
        json={
            "instructions": "Replacement.",
            "model": "deepseek/deepseek-v4.1-flash",
            "reasoning_effort": "low",
            "reason": "Simpler.",
            "proposed_by": "Improver",
            "approved_by": "Dana Whitfield",
            "make_current": True,
        },
    ).json()
    assert created["current"] is True
    assert client.get("/api/config/current").json()["version"] == 2
    assert client.get("/api/config/versions/1").json()["current"] is False


def test_free_model_mode_uses_model_name_for_configuration_and_allowed_models(
    client, monkeypatch
):
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    configuration = client.get("/api/config/claim").json()
    assert configuration["model"] == "openrouter/free"
    assert configuration["reasoning_effort"] == "default"
    models = client.get("/api/settings").json()["models"]
    assert models == [
        {
            "model": "openrouter/free",
            "reasoning_efforts": ["default"],
            "input_price": 0.0,
            "output_price": 0.0,
        }
    ]
    refused = client.post(
        "/api/config/versions",
        json={
            "instructions": "New.",
            "model": "openai/gpt-6-luna",
            "reasoning_effort": "low",
            "reason": "Test.",
            "proposed_by": "Improver",
            "approved_by": "Dana Whitfield",
            "make_current": False,
        },
    )
    assert refused.status_code == 422
    allowed = client.post(
        "/api/config/versions",
        json={
            "instructions": "New.",
            "model": "openrouter/free",
            "reasoning_effort": "default",
            "reason": "Test.",
            "proposed_by": "Improver",
            "approved_by": "Dana Whitfield",
            "make_current": True,
        },
    )
    assert allowed.status_code == 200
    assert allowed.json()["model"] == "openrouter/free"
    assert allowed.json()["reasoning_effort"] == "default"
