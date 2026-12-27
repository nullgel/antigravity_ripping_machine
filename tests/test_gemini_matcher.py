import pytest
from pathlib import Path
from backend.intelligence.gemini_matcher import GeminiMatcher, IdentificationResult


@pytest.mark.asyncio
async def test_gemini_matcher_fallback():
    # Test matcher without API key fails cleanly without corrupting track assignments
    matcher = GeminiMatcher(api_key="")

    canonical_eps = [
        {"season": 4, "episode": 1, "title": "Edge of Tomorty: Rick Die Rickpeat"},
        {"season": 4, "episode": 2, "title": "The Old Man and the Seat"},
        {"season": 4, "episode": 8, "title": "The Vat of Acid Episode"}
    ]

    with pytest.raises(ValueError, match="Gemini API key is not configured"):
        await matcher.match_track(
            show_hint="Rick and Morty",
            season_hint=4,
            track_index=2,
            duration_seconds=1320,
            subtitles_sample="Morty: A vat of acid? Are you dying of dementia?",
            title_card_images=[],
            canonical_episodes=canonical_eps
        )


@pytest.mark.asyncio
async def test_gemini_matcher_batch_fallback():
    matcher = GeminiMatcher(api_key="")

    canonical_eps = [
        {"season": 1, "episode": 1, "title": "No Pain, No Gain"},
        {"season": 1, "episode": 2, "title": "Who Gives a Buck?"},
        {"season": 1, "episode": 3, "title": "Leap Frogs"},
        {"season": 1, "episode": 4, "title": "Bedfellows"},
    ]

    tracks = [
        {"id": "t1", "track_index": 0, "duration_seconds": 1500, "subtitles_sample": "Sample dialogue 1"},
        {"id": "t2", "track_index": 1, "duration_seconds": 1520, "subtitles_sample": "Sample dialogue 2"},
    ]

    with pytest.raises(ValueError, match="Gemini API key is not configured"):
        await matcher.match_tracks_batch(
            show_hint="Rockos Modern Life",
            season_hint=1,
            tracks=tracks,
            canonical_episodes=canonical_eps
        )


def test_fetch_available_gemini_models_defaults():
    from backend.intelligence.gemini_matcher import fetch_available_gemini_models
    models = fetch_available_gemini_models(api_key="")
    assert len(models) > 0
    ids = [m["id"] for m in models]
    assert "gemini-3.8-flash" in ids
    assert "gemini-3.6-flash" in ids
    assert "gemini-2.5-flash" in ids
    # Top model should be recommended
    assert models[0]["is_recommended"] is True


def test_get_gemini_models_endpoint():
    from starlette.testclient import TestClient
    from backend.api.main import app

    client = TestClient(app)
    response = client.get("/api/gemini/models")
    assert response.status_code == 200
    data = response.json()
    assert isinstance(data, list)
    assert len(data) > 0
    assert "id" in data[0]
    assert "name" in data[0]
    assert "display_name" in data[0]
    assert "is_recommended" in data[0]


def test_hydrogen_models_recommended_and_ranked_first():
    from types import SimpleNamespace
    from unittest.mock import MagicMock, patch
    from backend.intelligence.gemini_matcher import fetch_available_gemini_models, _MODEL_CACHE

    _MODEL_CACHE.clear()
    fake_models = [
        SimpleNamespace(name="models/gemini-3.8-flash", display_name="Gemini 3.8 Flash", supported_actions=["generateContent"], description=""),
        SimpleNamespace(name="models/gemini-4-argon", display_name="Gemini 4 Argon", supported_actions=["generateContent"], description=""),
        SimpleNamespace(name="models/gemini-4-hydrogen", display_name="Gemini 4 Hydrogen", supported_actions=["generateContent"], description=""),
        SimpleNamespace(name="models/gemini-2.5-flash", display_name="Gemini 2.5 Flash", supported_actions=["generateContent"], description=""),
    ]
    fake_client = MagicMock()
    fake_client.models.list.return_value = fake_models

    with patch("google.genai.Client", return_value=fake_client):
        res = fetch_available_gemini_models(api_key="test-key-123456", force_refresh=True)

    assert res[0]["id"] == "gemini-4-hydrogen"
    assert res[0]["is_recommended"] is True
    assert res[1]["id"] == "gemini-3.8-flash"
    assert res[1]["is_recommended"] is True


@pytest.mark.asyncio
async def test_match_tracks_batch_runs_per_track_with_progress_callback(tmp_path):
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    matcher = GeminiMatcher(api_key="")
    matcher.api_key = "test-key"
    mock_client = MagicMock()
    matcher.client = mock_client

    imgs = []
    for i in range(5):
        p = tmp_path / f"f{i}.jpg"
        p.write_bytes(b"jpgdata")
        imgs.append(p)

    mock_client.models.generate_content.side_effect = [
        SimpleNamespace(text='{"media_type": "tv", "show_title": "Gravity Falls", "season": 2, "episode": 15, "episode_title": "The Last Mabelcorn", "confidence": 0.99, "is_multi_segment": false, "reasoning": "Unicorn"}'),
        SimpleNamespace(text='{"media_type": "tv", "show_title": "Gravity Falls", "season": 2, "episode": 16, "episode_title": "Roadside Attraction", "confidence": 0.98, "is_multi_segment": false, "reasoning": "RV"}'),
    ]

    progress_events = []
    async def on_prog(done, total, res):
        progress_events.append((done, total, res.episode))

    tracks = [
        {"track_id": "t1", "track_index": 0, "duration_seconds": 1320, "title_card_images": imgs},
        {"track_id": "t2", "track_index": 1, "duration_seconds": 1324, "title_card_images": imgs[:2]},
    ]
    results = await matcher.match_tracks_batch(
        show_hint="Gravity Falls",
        season_hint=2,
        tracks=tracks,
        canonical_episodes=[
            {"season": 2, "episode": 15, "title": "The Last Mabelcorn", "runtime": 22, "summary": ""},
            {"season": 2, "episode": 16, "title": "Roadside Attraction", "runtime": 22, "summary": ""},
        ],
        progress_callback=on_prog,
    )

    assert len(results) == 2
    assert mock_client.models.generate_content.call_count == 2
    # First track attached prompt + all 5 frames
    first_call_contents = mock_client.models.generate_content.call_args_list[0].kwargs["contents"]
    assert len(first_call_contents) == 6
    # Second track prompt includes S02E15 in claimed context
    second_prompt = mock_client.models.generate_content.call_args_list[1].kwargs["contents"][0]
    assert "S02E15" in second_prompt
    assert progress_events == [(1, 2, 15), (2, 2, 16)]


@pytest.mark.asyncio
async def test_match_track_retries_empty_json_response():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock, patch

    matcher = GeminiMatcher(api_key="")
    matcher.api_key = "test-key"
    matcher.model_name = "gemini-4-hydrogen"
    mock_client = MagicMock()
    matcher.client = mock_client

    mock_client.models.generate_content.side_effect = [
        SimpleNamespace(text=""),
        SimpleNamespace(
            text='{"media_type": "tv", "show_title": "The Pink Panther", "season": 7, "episode": 9, '
                 '"episode_title": "Pink 8 Ball", "confidence": 0.99, "is_multi_segment": false, "reasoning": "Retry succeeded"}'
        ),
    ]

    with patch("backend.intelligence.gemini_matcher.asyncio.sleep", new=AsyncMock()):
        res = await matcher.match_track(
            show_hint="The Pink Panther",
            season_hint=7,
            track_index=16,
            duration_seconds=388,
            subtitles_sample="",
            title_card_images=[],
            canonical_episodes=[],
        )

    assert mock_client.models.generate_content.call_count == 2
    assert mock_client.models.generate_content.call_args_list[0].kwargs["model"] == "gemini-4-hydrogen"
    assert mock_client.models.generate_content.call_args_list[1].kwargs["model"] == "gemini-4-hydrogen"
    assert res.episode == 9
    assert res.episode_title == "Pink 8 Ball"


@pytest.mark.asyncio
async def test_match_tracks_batch_preserves_partial_results_on_single_track_failure():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock, patch

    matcher = GeminiMatcher(api_key="")
    matcher.api_key = "test-key"
    matcher.model_name = "gemini-4-hydrogen"
    mock_client = MagicMock()
    matcher.client = mock_client

    # Track 1 fails across primary retry + fallback (3 empty responses), Track 2 succeeds
    mock_client.models.generate_content.side_effect = [
        SimpleNamespace(text=""),
        SimpleNamespace(text=""),
        SimpleNamespace(text="   "),
        SimpleNamespace(
            text='{"media_type": "tv", "show_title": "The Pink Panther", "season": 7, "episode": 10, '
                 '"episode_title": "Pink Pipes", "confidence": 0.98, "is_multi_segment": false, "reasoning": "Matched track 2"}'
        ),
    ]

    progress_events = []

    async def on_prog(done, total, res):
        progress_events.append((done, total, res.episode if res else None))

    tracks = [
        {"track_id": "t1", "track_index": 0, "duration_seconds": 388},
        {"track_id": "t2", "track_index": 1, "duration_seconds": 387},
    ]

    with patch("backend.intelligence.gemini_matcher.asyncio.sleep", new=AsyncMock()):
        results = await matcher.match_tracks_batch(
            show_hint="The Pink Panther",
            season_hint=7,
            tracks=tracks,
            canonical_episodes=[],
            progress_callback=on_prog,
        )

    assert len(results) == 1
    assert results[0].track_id == "t2"
    assert results[0].episode == 10
    assert mock_client.models.generate_content.call_count == 4
    assert mock_client.models.generate_content.call_args_list[2].kwargs["model"] == "gemini-3.8-flash"
    assert progress_events == [(1, 2, None), (2, 2, 10)]

    # If all tracks fail, error is still surfaced
    mock_client.models.generate_content.side_effect = [
        SimpleNamespace(text=""),
        SimpleNamespace(text=""),
        SimpleNamespace(text=""),
    ]
    with patch("backend.intelligence.gemini_matcher.asyncio.sleep", new=AsyncMock()):
        with pytest.raises(ValueError, match="Empty response text"):
            await matcher.match_tracks_batch(
                show_hint="The Pink Panther",
                season_hint=7,
                tracks=[{"track_id": "t1", "track_index": 0, "duration_seconds": 388}],
                canonical_episodes=[],
            )


@pytest.mark.asyncio
async def test_extract_title_card_frames_duration_tiers(tmp_path):
    from unittest.mock import AsyncMock, MagicMock, patch
    from backend.intelligence.media_analyzer import MediaAnalyzer

    ma = MediaAnalyzer()
    seen_ss = []

    async def _fake_exec(*cmd, **kwargs):
        if "-ss" in cmd:
            seen_ss.append(int(cmd[cmd.index("-ss") + 1]))
        proc = MagicMock()
        proc.communicate = AsyncMock(return_value=(b"", b""))
        return proc

    vid = tmp_path / "sample.mkv"
    vid.write_bytes(b"0")

    with patch("asyncio.create_subprocess_exec", side_effect=_fake_exec):
        with patch.object(ma, "get_duration", new=AsyncMock(return_value=388)):
            seen_ss.clear()
            await ma.extract_title_card_frames(vid, tmp_path / "out1")
            assert seen_ss == [8, 20, 42, 60, 150, 320]

        with patch.object(ma, "get_duration", new=AsyncMock(return_value=715)):
            seen_ss.clear()
            await ma.extract_title_card_frames(vid, tmp_path / "out_short")
            assert seen_ss == [8, 20, 42, 60, 150, 320]

        with patch.object(ma, "get_duration", new=AsyncMock(return_value=1320)):
            seen_ss.clear()
            await ma.extract_title_card_frames(vid, tmp_path / "out2")
            assert seen_ss == [90, 240, 540, 900, 1260]

        with patch.object(ma, "get_duration", new=AsyncMock(return_value=2700)):
            seen_ss.clear()
            await ma.extract_title_card_frames(vid, tmp_path / "out3")
            assert seen_ss == [90, 300, 720, 1320, 1920]


def test_format_canonical_episodes_keeps_all_episodes_over_120():
    # Build 125 episodes across 4 seasons (S01..S03: 33 each = 99, S04: 26 eps -> total 125)
    episodes = []
    for s in (1, 2, 3):
        for e in range(1, 34):
            episodes.append({"season": s, "episode": e, "title": f"S{s} Ep {e}", "runtime": 12, "summary": f"Plot S{s}E{e}"})
    for e in range(1, 27):
        episodes.append({"season": 4, "episode": e, "title": f"S4 Ep {e}", "runtime": 12, "summary": f"Plot S4E{e}"})

    formatted = GeminiMatcher._format_canonical_episodes(episodes, season_hint=4)
    lines = formatted.splitlines()
    assert len(lines) == 125
    assert "S04E24: 'S4 Ep 24' (Runtime: 12m) - Summary: Plot S4E24" in formatted
    assert "S04E26: 'S4 Ep 26' (Runtime: 12m) - Summary: Plot S4E26" in formatted
    # Non-hinted seasons stay compact to fit full catalog cleanly
    assert "S01E01: 'S1 Ep 1' (12m)" in formatted
    assert "Plot S1E1" not in formatted


@pytest.mark.asyncio
async def test_match_tracks_batch_dynamic_catalog_resolver():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock

    matcher = GeminiMatcher(api_key="")
    matcher.api_key = "test-key"
    matcher.model_name = "gemini-3.8-flash"
    matcher.client = MagicMock()

    seen_calls = []

    async def _fake_match_track(**kwargs):
        seen_calls.append(kwargs)
        idx = kwargs["track_index"]
        return IdentificationResult(
            media_type="tv",
            show_title="The Angry Beavers",
            season=1,
            episode=idx + 1,
            episode_title=f"Ep {idx + 1}",
            confidence=0.95,
            reasoning="Matched",
        )

    matcher.match_track = _fake_match_track
    resolved_catalog = [
        {"season": 1, "episode": 1, "title": "Born to Be Beavers", "runtime": 12},
        {"season": 3, "episode": 9, "title": "I Dare You", "runtime": 12},
    ]
    resolver = AsyncMock(return_value=resolved_catalog)

    results = await matcher.match_tracks_batch(
        show_hint="Ab",
        season_hint=1,
        tracks=[
            {"track_id": "t1", "track_index": 0, "duration_seconds": 700},
            {"track_id": "t2", "track_index": 1, "duration_seconds": 700},
        ],
        canonical_episodes=[],
        catalog_resolver=resolver,
    )

    assert len(results) == 2
    resolver.assert_awaited_once_with("The Angry Beavers")
    assert seen_calls[0]["show_hint"] == "Ab"
    assert seen_calls[0]["canonical_episodes"] == []
    assert seen_calls[1]["show_hint"] == "The Angry Beavers"
    assert seen_calls[1]["canonical_episodes"] == resolved_catalog


@pytest.mark.asyncio
async def test_match_track_masks_split_placeholder_filenames_and_includes_plot_in_claimed():
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    assert GeminiMatcher._sanitize_raw_filename_for_prompt("9aac8332_t02_s01e06.mkv") == (
        "Split segment (pre-match placeholder filename omitted)"
    )
    assert GeminiMatcher._sanitize_raw_filename_for_prompt("B1_t00.mkv") == "B1_t00.mkv"

    matcher = GeminiMatcher(api_key="")
    matcher.api_key = "test-key"
    matcher.model_name = "gemini-4-hydrogen"
    matcher.client = MagicMock()
    matcher.client.models.generate_content.side_effect = [
        SimpleNamespace(
            text='{"media_type": "tv", "show_title": "The Angry Beavers", "season": 3, "episode": 42, '
                 '"episode_title": "Home Loners", "confidence": 0.98, "is_multi_segment": false, '
                 '"reasoning": "Both think the other left the dam."}'
        ),
        SimpleNamespace(
            text='{"media_type": "tv", "show_title": "The Angry Beavers", "season": 3, "episode": 43, '
                 '"episode_title": "Ugly Roomers", "confidence": 0.98, "is_multi_segment": false, '
                 '"reasoning": "They build separate bedrooms."}'
        ),
    ]

    catalog = [
        {"season": 3, "episode": 42, "title": "Home Loners", "runtime": 12, "summary": ""},
        {"season": 3, "episode": 43, "title": "Ugly Roomers", "runtime": 12, "summary": "<p>Beavers build separate rooms.</p>"},
    ]

    results = await matcher.match_tracks_batch(
        show_hint="The Angry Beavers",
        season_hint=3,
        tracks=[
            {"track_id": "t1", "track_index": 0, "duration_seconds": 708, "raw_filename": "5b898175_t01_s03e10.mkv"},
            {"track_id": "t2", "track_index": 1, "duration_seconds": 716, "raw_filename": "C1_t06.mkv"},
        ],
        canonical_episodes=catalog,
    )

    assert [r.episode for r in results] == [42, 43]
    prompt_1 = matcher.client.models.generate_content.call_args_list[0].kwargs["contents"][0]
    prompt_2 = matcher.client.models.generate_content.call_args_list[1].kwargs["contents"][0]
    assert "s03e10" not in prompt_1
    assert "IMPORTANT FILENAME GUARD" in prompt_1
    assert "Home Loners' (Runtime: 12m)\n" in prompt_1
    assert "- Summary: Beavers build separate rooms." in prompt_1
    assert "Both think the other left the dam." in prompt_2
    assert "DO NOT reuse the claimed episode" in prompt_2


@pytest.mark.asyncio
async def test_match_track_and_batch_include_already_in_library_prior():
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    matcher = GeminiMatcher(api_key="")
    matcher.api_key = "test-key"
    matcher.model_name = "gemini-4-hydrogen"
    matcher.client = MagicMock()
    matcher.client.models.generate_content.return_value = SimpleNamespace(
        text='{"media_type": "tv", "show_title": "Home Movies", "season": 3, "episode": 1, '
             '"episode_title": "Shoreleave", "confidence": 0.96, "is_multi_segment": false, '
             '"reasoning": "Vacation trip to the shore."}'
    )

    catalog = [
        {"season": 1, "episode": 1, "title": "Get Away from My Mom", "runtime": 22},
        {"season": 3, "episode": 1, "title": "Shoreleave", "runtime": 22},
    ]
    lib_summary = [
        "Season 01 (all 13 episodes owned: S01E01-S01E13)",
        "Season 02 (all 13 episodes owned: S02E01-S02E13)",
    ]

    results = await matcher.match_tracks_batch(
        show_hint="Home Movies",
        season_hint=None,
        tracks=[{"track_id": "hm_t01", "track_index": 0, "duration_seconds": 1350, "raw_filename": "DISC1_t00.mkv"}],
        canonical_episodes=catalog,
        already_in_library=lib_summary,
    )

    assert len(results) == 1
    assert results[0].season == 3
    sent_prompt = matcher.client.models.generate_content.call_args_list[0].kwargs["contents"][0]
    assert "EPISODES ALREADY IN USER'S PLEX LIBRARY (NEGATIVE PRIOR):" in sent_prompt
    assert "Season 01 (all 13 episodes owned: S01E01-S01E13)" in sent_prompt
    assert "strongly prefer matching to an UNOWNED season/episode" in sent_prompt


@pytest.mark.asyncio
async def test_reconcile_disc_assignments_resolves_collision_and_handles_failure():
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    matcher = GeminiMatcher(api_key="")
    matcher.api_key = "test-key"
    matcher.model_name = "gemini-4-hydrogen"
    matcher.client = MagicMock()

    matcher.client.models.generate_content.return_value = SimpleNamespace(
        text=(
            '{"assignments": ['
            '{"track_id": "t1", "season": 3, "episode": 1, "episode_title": "Founder Friendly", "confidence": 1.0, "reasoning": "Verified S03E01"},'
            '{"track_id": "t2", "season": 3, "episode": 2, "episode_title": "Two in the Box", "confidence": 0.99, "reasoning": "Verified S03E02"},'
            '{"track_id": "t3", "season": 3, "episode": 3, "episode_title": "Meinertzhagen\'s Haversack", "confidence": 0.97, "reasoning": "Dialogue about touring Maleant while plotting skunkworks matches E03."},'
            '{"track_id": "t4", "season": 3, "episode": 4, "episode_title": "Maleant Data Systems Solutions", "confidence": 0.99, "reasoning": "Confrontation over skunkworks matches E04."},'
            '{"track_id": "t5", "season": 3, "episode": 5, "episode_title": "The Empty Chair", "confidence": 0.99, "reasoning": "Verified S03E05"}'
            ']}'
        )
    )

    tracks_in = [
        {"track_id": "t1", "track_index": 0, "duration_seconds": 1734, "raw_filename": "C1_t00.mkv", "subtitles_sample": "Founder Friendly"},
        {"track_id": "t2", "track_index": 1, "duration_seconds": 1708, "raw_filename": "D1_t01.mkv", "subtitles_sample": "Two in the Box"},
        {"track_id": "t3", "track_index": 2, "duration_seconds": 1696, "raw_filename": "E1_t02.mkv", "subtitles_sample": "Touring Maleant"},
        {"track_id": "t4", "track_index": 3, "duration_seconds": 1739, "raw_filename": "F1_t03.mkv", "subtitles_sample": "Jack Barker confronts Richard"},
        {"track_id": "t5", "track_index": 4, "duration_seconds": 1707, "raw_filename": "G1_t04.mkv", "subtitles_sample": "Empty chair"},
    ]
    initial = [
        IdentificationResult(track_id="t1", show_title="Silicon Valley", season=3, episode=1, episode_title="Founder Friendly", confidence=1.0, reasoning="E01"),
        IdentificationResult(track_id="t2", show_title="Silicon Valley", season=3, episode=2, episode_title="Two in the Box", confidence=0.99, reasoning="E02"),
        IdentificationResult(track_id="t3", show_title="Silicon Valley", season=3, episode=4, episode_title="Maleant Data Systems Solutions", confidence=0.99, reasoning="Collided on Maleant"),
        IdentificationResult(track_id="t4", show_title="Silicon Valley", season=3, episode=4, episode_title="Maleant Data Systems Solutions", confidence=0.99, reasoning="Actual E04"),
        IdentificationResult(track_id="t5", show_title="Silicon Valley", season=3, episode=5, episode_title="The Empty Chair", confidence=0.99, reasoning="E05"),
    ]
    catalog = [
        {"season": 3, "episode": e, "title": t, "runtime": 30}
        for e, t in [
            (1, "Founder Friendly"),
            (2, "Two in the Box"),
            (3, "Meinertzhagen's Haversack"),
            (4, "Maleant Data Systems Solutions"),
            (5, "The Empty Chair"),
        ]
    ]

    reconciled = await matcher.reconcile_disc_assignments(
        show_hint="Silicon Valley",
        season_hint=3,
        disc_label="SILICON_VALLEY_S3_DISC1",
        tracks=tracks_in,
        initial_results=initial,
        canonical_episodes=catalog,
        anomalies=["Duplicate assignment for S03E04"],
    )
    assert [r.episode for r in reconciled] == [1, 2, 3, 4, 5]
    assert "[Disc Reconciliation]" in reconciled[2].reasoning
    assert "[Disc Reconciliation]" not in reconciled[0].reasoning

    # Invalid JSON or exception falls back cleanly to initial results
    matcher.client.models.generate_content.return_value = SimpleNamespace(text="not-json")
    fallback = await matcher.reconcile_disc_assignments(
        show_hint="Silicon Valley",
        season_hint=3,
        disc_label="SILICON_VALLEY_S3_DISC1",
        tracks=tracks_in,
        initial_results=initial,
        canonical_episodes=catalog,
    )
    assert [r.episode for r in fallback] == [1, 2, 4, 4, 5]


@pytest.mark.asyncio
async def test_reconcile_disc_assignments_attaches_visual_frames_only_for_suspect_outlier(tmp_path):
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    outlier_frame = tmp_path / "t1_frame.jpg"
    outlier_frame.write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 200)
    normal_frame = tmp_path / "t2_frame.jpg"
    normal_frame.write_bytes(b"\xff\xd8\xff\xe0" + b"1" * 200)

    matcher = GeminiMatcher(api_key="")
    matcher.api_key = "test-key"
    matcher.model_name = "gemini-4-hydrogen"
    matcher.client = MagicMock()

    matcher.client.models.generate_content.return_value = SimpleNamespace(
        text=(
            '{"assignments": ['
            '{"track_id": "t1", "season": 6, "episode": 8, "episode_title": "Intro to Recycled Cinema", "confidence": 0.98, "reasoning": "Attached frames show Chief Starr sci-fi movie, not Ladders."},'
            '{"track_id": "t2", "season": 6, "episode": 9, "episode_title": "Grifting 101", "confidence": 0.99, "reasoning": "Verified S06E09"},'
            '{"track_id": "t3", "season": 6, "episode": 10, "episode_title": "Basic RV Repair and Palmistry", "confidence": 0.99, "reasoning": "Verified S06E10"},'
            '{"track_id": "t4", "season": 6, "episode": 11, "episode_title": "Modern Espionage", "confidence": 1.0, "reasoning": "Verified S06E11"},'
            '{"track_id": "t5", "season": 6, "episode": 12, "episode_title": "Wedding Videography", "confidence": 0.99, "reasoning": "Verified S06E12"},'
            '{"track_id": "t6", "season": 6, "episode": 13, "episode_title": "Emotional Consequences of Broadcast Television", "confidence": 0.99, "reasoning": "Verified S06E13"}'
            ']}'
        )
    )

    tracks_in = [
        {"track_id": "t1", "track_index": 0, "duration_seconds": 1703, "raw_filename": "title_t00.mkv", "subtitles_sample": "", "title_card_images": [outlier_frame]},
        {"track_id": "t2", "track_index": 1, "duration_seconds": 1728, "raw_filename": "title_t01.mkv", "subtitles_sample": "", "title_card_images": [normal_frame]},
        {"track_id": "t3", "track_index": 2, "duration_seconds": 1569, "raw_filename": "title_t02.mkv", "subtitles_sample": "", "title_card_images": [normal_frame]},
        {"track_id": "t4", "track_index": 3, "duration_seconds": 1712, "raw_filename": "title_t03.mkv", "subtitles_sample": "", "title_card_images": [normal_frame]},
        {"track_id": "t5", "track_index": 4, "duration_seconds": 1569, "raw_filename": "title_t04.mkv", "subtitles_sample": "", "title_card_images": [normal_frame]},
        {"track_id": "t6", "track_index": 5, "duration_seconds": 1636, "raw_filename": "title_t05.mkv", "subtitles_sample": "", "title_card_images": [normal_frame]},
    ]
    initial = [
        IdentificationResult(track_id="t1", show_title="Community", season=6, episode=1, episode_title="Ladders", confidence=0.99, reasoning="Frisbees callback"),
        IdentificationResult(track_id="t2", show_title="Community", season=6, episode=9, episode_title="Grifting 101", confidence=0.99, reasoning="S06E09"),
        IdentificationResult(track_id="t3", show_title="Community", season=6, episode=10, episode_title="Basic RV Repair and Palmistry", confidence=0.99, reasoning="S06E10"),
        IdentificationResult(track_id="t4", show_title="Community", season=6, episode=11, episode_title="Modern Espionage", confidence=1.0, reasoning="S06E11"),
        IdentificationResult(track_id="t5", show_title="Community", season=6, episode=12, episode_title="Wedding Videography", confidence=0.99, reasoning="S06E12"),
        IdentificationResult(track_id="t6", show_title="Community", season=6, episode=13, episode_title="Emotional Consequences of Broadcast Television", confidence=0.99, reasoning="S06E13"),
    ]
    catalog = [
        {"season": 6, "episode": e, "title": t, "runtime": 28}
        for e, t in [
            (1, "Ladders"),
            (8, "Intro to Recycled Cinema"),
            (9, "Grifting 101"),
            (10, "Basic RV Repair and Palmistry"),
            (11, "Modern Espionage"),
            (12, "Wedding Videography"),
            (13, "Emotional Consequences of Broadcast Television"),
        ]
    ]

    reconciled = await matcher.reconcile_disc_assignments(
        show_hint="Community",
        season_hint=6,
        disc_label="Community",
        tracks=tracks_in,
        initial_results=initial,
        canonical_episodes=catalog,
        anomalies=["Sequence outlier: Track #1 (title_t00.mkv) assigned to S06E01 jumps 8 episodes from the disc cluster S06E09-E13"],
    )

    assert [r.episode for r in reconciled] == [8, 9, 10, 11, 12, 13]
    call_contents = matcher.client.models.generate_content.call_args.kwargs["contents"]
    assert isinstance(call_contents, list)
    # Prompt + suspect header + exactly 1 image Part (for t1 only, NOT t2..t6)
    assert len(call_contents) == 3
    assert "VISUAL VERIFICATION:" in call_contents[0]
    assert "track_id='t1'" in call_contents[1]
    assert "Track #1" in call_contents[1]
    assert "track_id='t2'" not in call_contents[1]
    assert hasattr(call_contents[2], "inline_data")
    assert call_contents[2].inline_data.data == outlier_frame.read_bytes()








