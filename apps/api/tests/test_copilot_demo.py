"""Checks for the demo Copilot: tool guarding and deterministic SSE order."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest
from app import llm, tools
from app.routes import api_v1


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def test_execute_rejects_unknown_tool() -> None:
    with pytest.raises(tools.ToolError, match="tidak tersedia"):
        tools.execute(SimpleNamespace(), "drop_tables", {})


def test_execute_rejects_unknown_argument() -> None:
    with pytest.raises(tools.ToolError, match="tidak dikenal"):
        tools.execute(SimpleNamespace(), "get_dataset_summary", {"datasetId": "x", "sql": "1"})


def test_dataset_uuid_rejects_non_uuid() -> None:
    with pytest.raises(tools.ToolError, match="bukan UUID"):
        tools.dataset_uuid({"datasetId": "'; DROP TABLE app.dataset; --"})


def test_specifications_expose_only_read_only_tools() -> None:
    assert [spec["name"] for spec in tools.specifications()] == [
        "get_dataset_summary",
        "search_buildings",
        "get_building_details",
        "select_buildings_by_height",
        "select_buildings_near",
        "get_building_statistics",
    ]


def test_height_selection_needs_at_least_one_bound() -> None:
    with pytest.raises(tools.ToolError, match="minHeightM atau maxHeightM"):
        tools.execute(SimpleNamespace(), "select_buildings_by_height",
                      {"datasetId": "8b1a0e26-0f6c-4a4e-9d0e-1c0f5c2a7d31"})


def test_height_selection_rejects_inverted_bounds() -> None:
    with pytest.raises(tools.ToolError, match="tidak boleh lebih besar"):
        tools.execute(SimpleNamespace(), "select_buildings_by_height",
                      {"datasetId": "8b1a0e26-0f6c-4a4e-9d0e-1c0f5c2a7d31",
                       "minHeightM": 50, "maxHeightM": 10})


def test_height_selection_rejects_an_unknown_extreme() -> None:
    with pytest.raises(tools.ToolError, match="extreme harus salah satu"):
        tools.execute(SimpleNamespace(), "select_buildings_by_height",
                      {"datasetId": "8b1a0e26-0f6c-4a4e-9d0e-1c0f5c2a7d31",
                       "extreme": "highest"})


def test_height_selection_rejects_a_count_below_one() -> None:
    with pytest.raises(tools.ToolError, match="count harus bilangan bulat"):
        tools.execute(SimpleNamespace(), "select_buildings_by_height",
                      {"datasetId": "8b1a0e26-0f6c-4a4e-9d0e-1c0f5c2a7d31",
                       "extreme": "tallest", "count": 0})


def test_the_height_tool_announces_the_superlative_arguments() -> None:
    # A superlative the model cannot express is a threshold the model invents,
    # so the contract has to name these or "bangunan tertinggi" guesses again.
    schema = tools.SCHEMAS["select_buildings_by_height"]["properties"]
    assert set(schema["extreme"]["enum"]) == {"tallest", "shortest"}
    assert "count" in schema
    description = tools.DESCRIPTIONS["select_buildings_by_height"]
    assert "tertinggi" in description and "terpendek" in description


def test_nearby_selection_needs_a_reference_and_a_radius() -> None:
    with pytest.raises(tools.ToolError, match="ofBuildingId"):
        tools.execute(SimpleNamespace(), "select_buildings_near",
                      {"datasetId": "8b1a0e26-0f6c-4a4e-9d0e-1c0f5c2a7d31", "radiusM": 50})
    with pytest.raises(tools.ToolError, match="radiusM"):
        tools.execute(SimpleNamespace(), "select_buildings_near",
                      {"datasetId": "8b1a0e26-0f6c-4a4e-9d0e-1c0f5c2a7d31",
                       "ofBuildingId": "logical:X"})


@pytest.mark.parametrize("radius", [0, -5, 100_000])
def test_nearby_selection_rejects_a_useless_radius(radius: float) -> None:
    # Zero selects nothing and a city-wide radius is a whole-dataset query in
    # disguise; both would be answered confidently and mean nothing.
    with pytest.raises(tools.ToolError, match="radiusM"):
        tools.execute(SimpleNamespace(), "select_buildings_near",
                      {"datasetId": "8b1a0e26-0f6c-4a4e-9d0e-1c0f5c2a7d31",
                       "ofBuildingId": "logical:X", "radiusM": radius})


def test_the_nearby_tool_measures_outlines_not_bounding_boxes() -> None:
    # A bounding box on a dense complex overlaps its neighbours, which reported
    # two thirds of the dataset as zero metres away. The query must not go back.
    assert "footprint::geography" in str(tools.NEARBY)
    assert "bounding_box" not in str(tools.NEARBY)


def test_statistics_only_aggregate_derived_rows() -> None:
    # Attribute rows live in the same table under a different generator; folding
    # them in would count every object twice.
    assert "ANY(:generators)" in str(tools.STATISTICS)
    assert "percentile_cont" in str(tools.STATISTICS)


def test_height_selection_rejects_non_numeric_bound() -> None:
    with pytest.raises(tools.ToolError, match="angka dalam meter"):
        tools.execute(SimpleNamespace(), "select_buildings_by_height",
                      {"datasetId": "8b1a0e26-0f6c-4a4e-9d0e-1c0f5c2a7d31",
                       "minHeightM": "tinggi sekali"})


def test_system_prompt_names_the_active_dataset_without_an_extra_user_turn() -> None:
    prompt = llm.system_prompt("8b1a0e26-0f6c-4a4e-9d0e-1c0f5c2a7d31")
    assert "datasetId=8b1a0e26-0f6c-4a4e-9d0e-1c0f5c2a7d31" in prompt
    messages = llm.ollama_messages(
        [{"role": "user", "content": "berapa?"}], "8b1a0e26-0f6c-4a4e-9d0e-1c0f5c2a7d31"
    )
    assert [message["role"] for message in messages] == ["system", "user"]


def test_system_prompt_is_indonesian_and_forbids_invention() -> None:
    assert "Bahasa Indonesia" in llm.SYSTEM_PROMPT
    assert "Jangan pernah mengarang" in llm.SYSTEM_PROMPT


def events_of(payload: str) -> list[tuple[str, dict[str, Any]]]:
    parsed = []
    for block in payload.split("\n\n"):
        if not block.strip():
            continue
        name = block.split("event: ", 1)[1].split("\n", 1)[0]
        parsed.append((name, json.loads(block.split("data: ", 1)[1])))
    return parsed


@pytest.mark.anyio
async def test_turn_events_run_tool_then_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    rounds = iter([
        [{"type": "toolCalls", "toolCalls": [
            {"name": "get_dataset_summary", "arguments": {"datasetId": "abc"}}]}],
        [{"type": "delta", "text": "Dataset berisi 3 objek."}],
    ])

    def fake_stream(provider: str, settings: Any, history: list[dict[str, Any]],
                    client: Any, dataset_id: str | None = None):
        async def generate():
            for frame in next(rounds):
                yield frame
        return generate()

    monkeypatch.setattr(api_v1, "provider_stream", fake_stream)
    monkeypatch.setattr(api_v1, "engine_tool",
                        lambda engine, call, dataset_id=None: {"objectCount": 3})
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
        copilot_config=SimpleNamespace(ollama_model="qwen2.5:3b", gemini_model=""),
        reader_db_engine=object(),
    )))
    body = api_v1.ChatRequest(provider="ollama", messages=[{"role": "user", "content": "berapa?"}])

    events = events_of("".join([chunk async for chunk in api_v1.turn_events(request, body)]))

    assert [name for name, _ in events] == ["start", "toolCall", "toolResult", "delta", "done"]
    assert events[0][1] == {"provider": "ollama", "model": "qwen2.5:3b"}
    assert events[2][1]["result"] == {"objectCount": 3}


@pytest.mark.anyio
async def test_turn_events_reports_unavailable_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_stream(provider: str, settings: Any, history: list[dict[str, Any]],
                    client: Any, dataset_id: str | None = None):
        raise llm.ProviderUnavailable("Gemini belum aktif")

    monkeypatch.setattr(api_v1, "provider_stream", fake_stream)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
        copilot_config=SimpleNamespace(ollama_model="", gemini_model="gemini-2.5-flash"),
        reader_db_engine=object(),
    )))
    body = api_v1.ChatRequest(provider="gemini", messages=[{"role": "user", "content": "hai"}])

    events = events_of("".join([chunk async for chunk in api_v1.turn_events(request, body)]))

    assert [name for name, _ in events] == ["start", "error"]
    assert events[1][1]["detail"] == "Gemini belum aktif"


@pytest.mark.anyio
async def test_turn_events_repair_once_when_the_tool_is_only_described(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rounds = iter([
        [{"type": "delta",
          "text": "Saya akan memakai select_buildings_by_height dengan minHeightM 10."}],
        [{"type": "toolCalls", "toolCalls": [
            {"name": "select_buildings_by_height", "arguments": {"datasetId": "abc",
                                                                 "minHeightM": 10}}]}],
        [{"type": "delta", "text": "Ada 42 bangunan di atas 10 meter."}],
    ])

    def fake_stream(provider: str, settings: Any, history: list[dict[str, Any]],
                    client: Any, dataset_id: str | None = None):
        async def generate():
            for frame in next(rounds):
                yield frame
        return generate()

    monkeypatch.setattr(api_v1, "provider_stream", fake_stream)
    monkeypatch.setattr(api_v1, "engine_tool",
                        lambda engine, call, dataset_id=None: {"matchCount": 42})
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
        copilot_config=SimpleNamespace(ollama_model="qwen2.5:3b", gemini_model=""),
        reader_db_engine=object(),
    )))
    body = api_v1.ChatRequest(provider="ollama", messages=[{"role": "user", "content": "10 m?"}])

    events = events_of("".join([chunk async for chunk in api_v1.turn_events(request, body)]))

    assert [name for name, _ in events] == [
        "start", "delta", "repair", "toolCall", "toolResult", "delta", "done",
    ]
    assert events[2][1] == {"reason": "tool_described_not_called"}


@pytest.mark.anyio
async def test_turn_events_repair_only_once(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_stream(provider: str, settings: Any, history: list[dict[str, Any]],
                    client: Any, dataset_id: str | None = None):
        async def generate():
            yield {"type": "delta", "text": "select_buildings_by_height sepertinya cocok."}
        return generate()

    monkeypatch.setattr(api_v1, "provider_stream", fake_stream)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
        copilot_config=SimpleNamespace(ollama_model="qwen2.5:3b", gemini_model=""),
        reader_db_engine=object(),
    )))
    body = api_v1.ChatRequest(provider="ollama", messages=[{"role": "user", "content": "10 m?"}])

    events = events_of("".join([chunk async for chunk in api_v1.turn_events(request, body)]))

    assert [name for name, _ in events] == ["start", "delta", "repair", "delta", "done"]


def test_narrates_a_tool_ignores_ordinary_answers() -> None:
    assert api_v1.narrates_a_tool("Saya akan memanggil select_buildings_by_height.")
    assert not api_v1.narrates_a_tool("Ada 42 bangunan di atas 10 meter.")


def test_citing_a_tool_that_ran_is_not_narration() -> None:
    assert not api_v1.narrates_a_tool(
        "Menurut search_buildings ada 21 kos.", {"search_buildings"}
    )


def test_narrating_a_second_uncalled_tool_still_counts() -> None:
    """The failure that shipped: one tool ran, so a made-up second one went unchecked."""
    narration = (
        "Kami menemukan 25 objek dengan search_buildings. Mari saya gunakan "
        "get_building_details untuk 10 objek: gmlId ..., ObjectStatus RENTED."
    )

    assert api_v1.narrates_a_tool(narration, {"search_buildings"})


def test_a_missing_dataset_is_an_error_not_an_empty_result() -> None:
    """A mistyped-but-valid UUID must not read like a genuine "none matched"."""
    class NoRows:
        def execute(self, *_: object, **__: object) -> NoRows:
            return self

        def first(self) -> None:
            return None

    for name, arguments in [
        ("search_buildings", {}),
        ("select_buildings_by_height", {"minHeightM": 10}),
    ]:
        with pytest.raises(tools.ToolError, match="tidak ditemukan"):
            tools.execute(NoRows(), name,
                          {"datasetId": "8b1a0e26-0f6c-4a4e-9d0e-1c0f5c2a7d31"} | arguments)


def test_attribute_filters_reject_malformed_input() -> None:
    dataset = {"datasetId": "8b1a0e26-0f6c-4a4e-9d0e-1c0f5c2a7d31"}
    for arguments, expected in [
        ({"attributeFilters": "kos"}, "daftar"),
        ({"attributeFilters": [{"name": "peruntukan"}]}, "terisi"),
        ({"attributeFilters": [{"nama": "peruntukan", "value": "kos"}]}, "tidak dikenal"),
        ({"minValue": 2021}, "numericAttributeName"),
        ({"numericAttributeName": "tahunDibuat", "minValue": 2025, "maxValue": 2020},
         "lebih besar"),
    ]:
        with pytest.raises(tools.ToolError, match=expected):
            tools.attribute_conditions(dataset | arguments)


def test_attribute_filters_are_parameterised_not_interpolated() -> None:
    """Values must never reach the SQL text; only bind names do."""
    sql, parameters, _ = tools.attribute_conditions(
        {"attributeFilters": [{"name": "nama_pemilik", "value": "'; DROP TABLE app.dataset; --"}]}
    )

    assert "DROP TABLE" not in sql
    assert parameters["attribute_value_0"] == "'; DROP TABLE app.dataset; --"


def test_every_attribute_filter_must_hold() -> None:
    sql, parameters, applied = tools.attribute_conditions(
        {"attributeFilters": [{"name": "peruntukan", "value": "kos"},
                              {"name": "statusKepemilikan", "value": "sewa"}]}
    )

    assert sql.count(" AND ") == 2
    assert parameters["attribute_name_0"] == "peruntukan"
    assert parameters["attribute_name_1"] == "statusKepemilikan"
    assert applied["attributeFilters"] == [
        {"name": "peruntukan", "value": "kos"},
        {"name": "statusKepemilikan", "value": "sewa"},
    ]


def test_engine_tool_repairs_a_mistyped_dataset_uuid(monkeypatch: pytest.MonkeyPatch) -> None:
    """qwen2.5:7b doubled two characters while copying the UUID by hand."""
    seen: dict[str, Any] = {}
    monkeypatch.setattr(api_v1, "run_tool",
                        lambda engine, name, arguments: seen.update(arguments) or {"ok": True})
    active = "63a7dc14-8a58-418b-a1fe-be0d044ce2ff"
    mistyped = "63a7dc14-8a58-418b-a1fe-be0d0d044ce2ff"

    api_v1.engine_tool(object(), {"name": "get_dataset_summary",
                                  "arguments": {"datasetId": mistyped}}, active)

    assert seen["datasetId"] == active


def test_engine_tool_supplies_the_active_dataset_when_the_model_omits_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}
    monkeypatch.setattr(api_v1, "run_tool",
                        lambda engine, name, arguments: seen.update(arguments) or {"ok": True})

    api_v1.engine_tool(object(), {"name": "select_buildings_by_height",
                                  "arguments": {"minHeightM": 10}}, "dataset-from-ui")

    assert seen == {"minHeightM": 10, "datasetId": "dataset-from-ui"}


def test_engine_tool_keeps_an_explicit_dataset_from_the_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}
    monkeypatch.setattr(api_v1, "run_tool",
                        lambda engine, name, arguments: seen.update(arguments) or {"ok": True})

    # Real UUIDs: a datasetId that is not one is a copying slip, not a choice,
    # and engine_tool now repairs it.
    other = "8b1a0e26-0f6c-4a4e-9d0e-1c0f5c2a7d31"
    api_v1.engine_tool(object(), {"name": "get_dataset_summary",
                                  "arguments": {"datasetId": other}},
                       "63a7dc14-8a58-418b-a1fe-be0d044ce2ff")

    assert seen == {"datasetId": other}


@pytest.mark.anyio
async def test_no_repair_when_a_tool_already_ran_and_the_answer_cites_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The system prompt asks the model to name its source, so citing a tool in
    the final answer must not be mistaken for a narrated non-call."""
    rounds = iter([
        [{"type": "toolCalls", "toolCalls": [
            {"name": "select_buildings_by_height", "arguments": {"minHeightM": 10}}]}],
        [{"type": "delta",
          "text": "Menurut select_buildings_by_height ada 42 bangunan di atas 10 meter."}],
    ])

    def fake_stream(provider: str, settings: Any, history: list[dict[str, Any]],
                    client: Any, dataset_id: str | None = None):
        async def generate():
            for frame in next(rounds):
                yield frame
        return generate()

    monkeypatch.setattr(api_v1, "provider_stream", fake_stream)
    monkeypatch.setattr(api_v1, "engine_tool",
                        lambda engine, call, dataset_id=None: {"matchCount": 42})
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
        copilot_config=SimpleNamespace(ollama_model="qwen2.5:3b", gemini_model=""),
        reader_db_engine=object(),
    )))
    body = api_v1.ChatRequest(provider="ollama", messages=[{"role": "user", "content": "10 m?"}])

    events = events_of("".join([chunk async for chunk in api_v1.turn_events(request, body)]))

    assert [name for name, _ in events] == [
        "start", "toolCall", "toolResult", "delta", "done",
    ]


@pytest.mark.anyio
async def test_round_limit_with_an_answer_ends_as_done_not_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_stream(provider: str, settings: Any, history: list[dict[str, Any]],
                    client: Any, dataset_id: str | None = None):
        async def generate():
            yield {"type": "delta", "text": "Ada 42 bangunan."}
            yield {"type": "toolCalls", "toolCalls": [
                {"name": "search_buildings", "arguments": {"nameContains": "Tangga"}}]}
        return generate()

    monkeypatch.setattr(api_v1, "provider_stream", fake_stream)
    monkeypatch.setattr(api_v1, "engine_tool",
                        lambda engine, call, dataset_id=None: {"matchCount": 2})
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
        copilot_config=SimpleNamespace(ollama_model="qwen2.5:3b", gemini_model=""),
        reader_db_engine=object(),
    )))
    body = api_v1.ChatRequest(provider="ollama", messages=[{"role": "user", "content": "hm?"}])

    events = events_of("".join([chunk async for chunk in api_v1.turn_events(request, body)]))

    assert [name for name, _ in events][-1] == "done"
    assert events[-1][1]["roundLimitReached"] is True


def test_gemini_replays_the_thought_signature_of_a_function_call() -> None:
    contents = llm.gemini_contents([
        {"role": "user", "content": "10 m?"},
        {"role": "assistant", "content": "", "toolCalls": [
            {"name": "select_buildings_by_height", "arguments": {"minHeightM": 10},
             "thoughtSignature": b"opaque"}]},
        {"role": "tool", "name": "select_buildings_by_height", "content": '{"matchCount": 42}'},
    ])

    assert contents[1]["parts"][0]["thought_signature"] == b"opaque"
