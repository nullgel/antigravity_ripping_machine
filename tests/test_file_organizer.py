from pathlib import Path
from backend.intelligence.file_organizer import FileOrganizer


def test_sanitize_filename():
    organizer = FileOrganizer(Path("/media"))
    raw = 'The Vat of Acid Episode: The Return? <Director\'s Cut> *Special*'
    clean = organizer.sanitize_filename(raw)
    assert clean == "The Vat of Acid Episode The Return Director's Cut Special"


def test_build_destination_path_standard_tv():
    organizer = FileOrganizer(Path("/media"))
    path = organizer.build_destination_path(
        show_title="Rick and Morty",
        season=4,
        episode=8,
        episode_title="The Vat of Acid Episode",
        year=2013
    )
    expected = Path("/media/Television/Rick and Morty (2013)/Season 04/Rick and Morty - S04E08 - The Vat of Acid Episode.mkv")
    assert path == expected


def test_build_destination_path_multi_segment():
    organizer = FileOrganizer(Path("/media"))
    path = organizer.build_destination_path(
        show_title="Rocko's Modern Life",
        season=1,
        episode=15,
        episode_title="A Sucker for the Suck-O-Matic",
        second_episode=16,
        second_title="Canned"
    )
    expected = Path("/media/Television/Rocko's Modern Life/Season 01/Rocko's Modern Life - S01E15-E16 - A Sucker for the Suck-O-Matic & Canned.mkv")
    assert path == expected


def test_build_destination_path_two_part_identical_title():
    organizer = FileOrganizer(Path("/media"))
    path = organizer.build_destination_path(
        show_title="Star Trek: The Next Generation",
        season=1,
        episode=1,
        episode_title="Encounter at Farpoint",
        second_episode=2,
        second_title="Encounter at Farpoint"
    )
    expected = Path("/media/Television/Star Trek The Next Generation/Season 01/Star Trek The Next Generation - S01E01-E02 - Encounter at Farpoint (Parts 1 & 2).mkv")
    assert path == expected


def test_build_destination_path_two_part_part1_part2():
    organizer = FileOrganizer(Path("/media"))
    path = organizer.build_destination_path(
        show_title="Star Trek: The Next Generation",
        season=3,
        episode=26,
        episode_title="The Best of Both Worlds (Part 1)",
        second_episode=1,
        second_title="The Best of Both Worlds (Part 2)"
    )
    expected = Path("/media/Television/Star Trek The Next Generation/Season 03/Star Trek The Next Generation - S03E26-E01 - The Best of Both Worlds (Parts 1 & 2).mkv")
    assert path == expected


def test_build_destination_path_extra_featurette():
    organizer = FileOrganizer(Path("/media"))
    path = organizer.build_destination_path(
        show_title="Star Trek: The Next Generation",
        season=1,
        episode=None,
        episode_title="The Making of a Legend"
    )
    expected = Path("/media/Television/Star Trek The Next Generation/Season 01/Star Trek The Next Generation - The Making of a Legend-featurette.mkv")
    assert path == expected


def test_build_destination_path_movie():
    organizer = FileOrganizer(Path("/media"))
    path = organizer.build_destination_path(
        show_title="Interstellar",
        year=2014,
        media_type="movie"
    )
    expected = Path("/media/Movies/Interstellar (2014).mkv")
    assert path == expected


def test_build_destination_path_movie_no_year():
    organizer = FileOrganizer(Path("/media"))
    path = organizer.build_destination_path(
        show_title="Airplane!",
        media_type="movie"
    )
    expected = Path("/media/Movies/Airplane!.mkv")
    assert path == expected


def test_build_destination_path_movie_featurette():
    organizer = FileOrganizer(Path("/media"))
    path = organizer.build_destination_path(
        show_title="Interstellar",
        episode_title="Behind the Scenes",
        year=2014,
        media_type="movie"
    )
    expected = Path("/media/Movies/Interstellar (2014) - Behind the Scenes-featurette.mkv")
    assert path == expected


def test_build_destination_path_movie_4k_multi_version():
    organizer = FileOrganizer(Path("/media"))
    path = organizer.build_destination_path(
        show_title="Oppenheimer",
        year=2023,
        media_type="movie",
        disc_type="4K"
    )
    expected = Path("/media/Movies/Oppenheimer (2023) - 4K.mkv")
    assert path == expected


def test_build_destination_path_movie_preserves_canonical_name_when_existing(tmp_path: Path):
    media_dir = tmp_path / "media"
    movies_dir = media_dir / "Movies"
    movies_dir.mkdir(parents=True, exist_ok=True)
    (movies_dir / "Oppenheimer (2023).mkv").write_text("existing movie")

    organizer = FileOrganizer(media_dir)
    bd_path = organizer.build_destination_path(
        show_title="Oppenheimer",
        year=2023,
        media_type="movie",
        disc_type="BD"
    )
    assert bd_path == movies_dir / "Oppenheimer (2023).mkv"

    dvd_path = organizer.build_destination_path(
        show_title="Oppenheimer",
        year=2023,
        media_type="movie",
        disc_type="DVD"
    )
    assert dvd_path == movies_dir / "Oppenheimer (2023).mkv"

    uhd_path = organizer.build_destination_path(
        show_title="Oppenheimer",
        year=2023,
        media_type="movie",
        disc_type="4K"
    )
    assert uhd_path == movies_dir / "Oppenheimer (2023) - 4K.mkv"


def test_build_destination_path_single_episode_with_second_title():
    organizer = FileOrganizer(Path("/media"))
    path = organizer.build_destination_path(
        show_title="Invader Zim",
        season=1,
        episode=4,
        episode_title="Bestest Friend",
        second_episode=None,
        second_title="NanoZIM",
        year=2001,
    )
    expected = Path("/media/Television/Invader Zim (2001)/Season 01/Invader Zim - S01E04 - Bestest Friend & NanoZIM.mkv")
    assert path == expected


def test_build_destination_path_invader_zim_multi_episode():
    organizer = FileOrganizer(Path("/media"))
    path = organizer.build_destination_path(
        show_title="Invader Zim",
        season=1,
        episode=4,
        episode_title="Bestest Friend",
        second_episode=5,
        second_title="NanoZIM",
        year=2001,
    )
    expected = Path("/media/Television/Invader Zim (2001)/Season 01/Invader Zim - S01E04-E05 - Bestest Friend & NanoZIM.mkv")
    assert path == expected


def test_plex_token_header_prefix_stripped():
    organizer = FileOrganizer(Path("/media"), "http://plex:32400/", "X-Plex-Token: abc123")
    assert organizer.plex_url == "http://plex:32400"
    assert organizer.plex_token == "abc123"


