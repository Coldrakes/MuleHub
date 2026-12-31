import os
import json
import logging
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from queue import SimpleQueue
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLabel, QListView, QListWidgetItem, QPushButton, QSplitter
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QPixmap

from app import ART_SIZE, PosterGridView, Window, poster_icon
from automatic_requests import AutomaticRequests
from discover_catalog import DiscoverCatalog
from discover_view import DiscoverView
from diagnostics import SEARCH_RESULTS_LOG
from library import LibraryEntry, LibraryScan, load_library_index, save_library_index, scan_libraries
from library_metadata import load_local_metadata, load_local_season, load_saved_library_metadata, local_series_coverage
from media_detail import CinemaPage
from organizer import Organizer
from requests_view import QueueSection, SearchQueueTable, TransferTable, partition_transfers
from services import Mule, OperationCancelled, ServiceError, ranked_results


class LibraryOptimizationTests(unittest.TestCase):
    def test_startup_reads_saved_metadata_and_artwork_without_requesting_tmdb(self):
        key = ("movie", "ejemplo", "2020")
        stop = Event()
        item = {"id": 5, "media_type": "movie", "title": "Ejemplo", "poster_path": "/example.jpg"}
        with tempfile.TemporaryDirectory() as folder:
            folders = [Path(folder)]
            with patch("library_metadata.fetch_image", return_value=b"saved poster"):
                original = load_local_metadata(key, folders, Mock(), "Ejemplo", stop, selected=item, details=item)
            posters = SimpleQueue()
            with patch("library_metadata.request") as online:
                cached = load_saved_library_metadata(key, folders, "Ejemplo", stop, item, posters)
                missing = load_saved_library_metadata(("movie", "otro", "2020"), folders, "Otro", stop, None, posters)
            self.assertEqual(cached, original)
            self.assertIsNone(missing)
            self.assertEqual(posters.get_nowait(), (item, b"saved poster"))
            online.assert_not_called()

    def test_startup_paints_saved_library_before_scheduling_scan(self):
        calls = []
        page = object()
        window = SimpleNamespace(
            library_result=LibraryScan([], 0), library_startup_loading=False, library_startup_full_scan=False,
            queue_library_metadata=Mock(), library_timer=Mock(), local_metadata_jobs={"pending": Mock()},
            drain_saved_library_posters=lambda: calls.append("saved posters"),
            queue_visible_discover_artwork=lambda: calls.append("paint posters"), library_cards_pending=set(),
            pages=SimpleNamespace(currentWidget=lambda: page), available_page=page, kind="movie",
            local_metadata={"missing": None, "found": {"id": 5}}, stop_event=Event(),
            scan_local_library=lambda **_: calls.append("scan"),
        )
        Window.start_library(window)
        self.assertTrue(window.library_startup_loading)
        window.queue_library_metadata.assert_called_once()
        with patch("app.QTimer.singleShot", side_effect=lambda _, callback: callback()):
            Window.finish_library_startup(window)
            self.assertEqual(calls, [])
            window.local_metadata_jobs.clear()
            Window.finish_library_startup(window)
        self.assertEqual(calls, ["saved posters", "paint posters", "scan"])
        self.assertEqual(window.local_metadata, {"found": {"id": 5}})

    def test_periodic_scan_defers_when_a_scan_is_already_running(self):
        window = SimpleNamespace(stop_event=Event(), preferences=SimpleNamespace(library_locations=(("root", "movie"),)),
                                 library_job=Mock(), library_startup_loading=False, library_rescan_timer=Mock(),
                                 scan_local_library=Mock())
        Window.rescan_library_periodically(window)
        window.library_rescan_timer.start.assert_called_once()
        window.scan_local_library.assert_not_called()
        window.library_job = None
        Window.rescan_library_periodically(window)
        window.scan_local_library.assert_called_once_with()

    def test_scan_reports_progress_and_ignores_extras(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            movie = root / "Ejemplo (2020)"
            movie.mkdir()
            (movie / "Ejemplo (2020).mkv").touch()
            (movie / "extras").mkdir()
            (movie / "extras" / "Otro (2020).mkv").touch()
            progress = []
            scan = scan_libraries(((folder, "movie"),), report_progress=lambda *state: progress.append(state))
            self.assertEqual(len(scan.entries), 1)
            self.assertEqual(scan.unreadable, 0)
            self.assertEqual(progress[0], (1, 1, 0, 0))
            self.assertEqual(progress[-1], (1, 1, 2, 1))

    def test_unreachable_library_retains_entries_until_next_successful_scan(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            movies = root / "movies"
            series = root / "series"
            locations = ((str(movies), "movie"), (str(series), "tv"))
            movie = LibraryEntry("movie", "Ejemplo", movies / "Ejemplo.mkv")
            episode = LibraryEntry("tv", "Ejemplo", series / "S01E01.mkv", season=1, episode=1)
            with patch("library.scan_library", side_effect=[ServiceError("Sin acceso"), LibraryScan([], 0)]):
                result = scan_libraries(locations, previous_entries=(movie, episode))
            self.assertEqual(result, LibraryScan([movie], 1, (str(movies),),
                                                 unavailable_folders=(str(movies),)))
            index = root / "library.json"
            save_library_index(index, locations, result)
            self.assertEqual(load_library_index(index, locations), result)
            with patch("library.scan_library", return_value=LibraryScan([], 0)):
                self.assertEqual(scan_libraries(locations, previous_entries=result.entries), LibraryScan([], 0))

    def test_incremental_scan_reuses_unchanged_folder_and_keeps_only_failed_subtree(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            first = root / "Primera"
            second = root / "Segunda"
            first.mkdir()
            second.mkdir()
            removed = first / "Primera (2020).mkv"
            kept = second / "Segunda (2020).mkv"
            removed.touch()
            kept.touch()
            locations = ((folder, "movie"),)
            original = scan_libraries(locations)
            scandir = os.scandir
            with patch("library.os.scandir", wraps=scandir) as listing:
                cached = scan_libraries(locations, previous_entries=original.entries,
                                        previous_folders=original.folders, incremental=True)
                listing.assert_not_called()
            self.assertEqual(cached.entries, original.entries)
            removed.unlink()
            stamp = first.stat().st_mtime_ns + 2_000_000_000
            os.utime(first, ns=(stamp, stamp))
            with patch("library.os.scandir", wraps=scandir) as listing:
                changed = scan_libraries(locations, previous_entries=original.entries,
                                         previous_folders=original.folders, incremental=True)
                listing.assert_called_once_with(first)
            self.assertEqual([entry.path for entry in changed.entries], [kept])

            def unavailable_second(path):
                if path == second:
                    raise PermissionError("Sin acceso")
                return scandir(path)

            with patch("library.os.scandir", side_effect=unavailable_second):
                partial = scan_libraries(locations, previous_entries=original.entries)
            self.assertEqual([entry.path for entry in partial.entries], [kept])
            self.assertEqual(partial.unavailable_folders, (str(second),))

    def test_scan_honors_its_own_cancellation(self):
        with tempfile.TemporaryDirectory() as folder:
            cancelled = Event()
            with self.assertRaises(OperationCancelled):
                scan_libraries(((folder, "movie"),), cancelled, report_progress=lambda *_: cancelled.set())

    def test_series_metadata_loads_seasons_lazily_and_reuses_them_offline(self):
        with tempfile.TemporaryDirectory() as folder:
            catalog = Mock()
            catalog.get.return_value = {"episodes": [{"episode_number": 1, "air_date": "2020-01-02"}]}
            item = {"id": 5, "media_type": "tv", "seasons": [
                {"season_number": 1, "air_date": "2020-01-02"},
                {"season_number": 2, "air_date": "2020-02-02"},
            ]}
            stop = Event()
            record = load_local_metadata(
                ("tv", "ejemplo", "2020"), [Path(folder)], catalog, "Ejemplo", stop,
                selected=item, details=item,
            )
            catalog.get.assert_not_called()
            self.assertEqual(record[0]["seasons"], {})
            load_local_season(record, 1, catalog, stop)
            self.assertEqual(local_series_coverage(record, catalog, stop), {(1, 1), (2, 1)})
            self.assertEqual(catalog.get.call_count, 2)
            self.assertEqual(load_local_season(record, 1, None, stop), catalog.get.return_value["episodes"])

    def test_airing_season_refreshes_and_keeps_offline_copy(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "show.json"
            item = {"id": 5, "status": "Returning Series", "seasons": [
                {"season_number": 1, "air_date": "2020-01-02"},
            ]}
            legacy = [{"episode_number": 1, "air_date": "2020-01-02"}]
            updated = [*legacy, {"episode_number": 2, "air_date": "2020-01-09"}]
            record = ({"item": item, "seasons": {"1": legacy}}, path)
            catalog = Mock()
            catalog.get.return_value = {"episodes": updated}
            with patch("library_metadata.time", return_value=100_000):
                self.assertEqual(load_local_season(record, 1, catalog, Event()), updated)
                self.assertEqual(load_local_season(record, 1, catalog, Event()), updated)
            catalog.get.assert_called_once()
            catalog.get.side_effect = ServiceError("Sin conexión")
            with patch("library_metadata.time", return_value=200_000):
                self.assertEqual(load_local_season(record, 1, catalog, Event()), updated)
            self.assertEqual(load_local_season(record, 1, None, Event()), updated)
            self.assertFalse(path.exists())

    def test_country_search_reuses_basic_movie_metadata(self):
        catalog = DiscoverCatalog("test")
        catalog.get = Mock(side_effect=[
            {"results": [{"id": 7}]}, {"production_countries": [{"iso_3166_1": "ES"}]},
            {"results": [{"id": 7}]},
        ])
        for page in ("1", "2"):
            result = catalog.results("movie", {"q": "Ejemplo", "country": "ES", "page": page})
            self.assertEqual(result["results"], [{"id": 7}])
        catalog.get.assert_any_call("movie/7")
        self.assertEqual(catalog.get.call_count, 3)


class DownloadOptimizationTests(unittest.TestCase):
    def test_audio_preposition_and_telesync_release_are_not_treated_as_audio_and_quality(self):
        episode = {"media_type": "tv", "name": "McMillan y esposa", "original_language": "en"}
        movie = {"media_type": "movie", "title": "Werwulf", "release_date": "2026-01-01"}
        row = {"hash": "a" * 32, "size_bytes": 100_000_000, "sources": {"total": 5, "complete": 2}}
        spanish = dict(row, name="McMillan y esposa 2x06 Secuestro por un Rembrandt.mkv")
        portuguese = dict(row, name="McMillan y esposa 2x06 DVDRip.POR.1080p.mkv")
        self.assertEqual(ranked_results([spanish], episode, (2, 6), "castellano", require_language=True), [spanish])
        self.assertEqual(ranked_results([portuguese], episode, (2, 6), "castellano", require_language=True), [])
        telesync = dict(row, name="Werwulf.2026.TS.1080p.RU.UA.mkv")
        self.assertEqual(ranked_results([telesync], movie), [])

    def test_replacement_reuses_only_verified_alternatives_with_complete_sources(self):
        owned = (1, 100, "ejemplo", "global")
        old_hash = "a" * 32
        row = {"name": "Ejemplo.S01E02.Castellano.mkv", "size_bytes": 100_000_000}
        removed = dict(row, hash=old_hash, sources={"total": 5, "complete": 2})
        incomplete = dict(row, hash="b" * 32, sources={"total": 5, "complete": 0})
        available = dict(row, hash="c" * 32, sources={"total": 5, "complete": 2})
        with patch("services.request", return_value={"role": "admin", "token": "test"}):
            mule = Mule("http://127.0.0.1:49175", "test")
        mule.call = Mock(side_effect=[
            {"searches": [{"search_id": 1, "started_at": 100, "query": "ejemplo", "type": "global"}]},
            {"results": [removed, incomplete, available]},
        ])
        requests = SimpleNamespace(organizer=Mock())
        requests.organizer.searches_for_download.return_value = [owned]
        item = {"media_type": "tv", "name": "Ejemplo"}
        preferences = SimpleNamespace(resolution="1080p", allow_other_languages=False)
        result = AutomaticRequests.reuse_replacement_results(
            requests, mule, old_hash, item, (1, 2), {old_hash}, preferences, "castellano",
        )
        self.assertEqual(result, ([available], [owned]))

    def test_request_badge_includes_completed_download_awaiting_library_move(self):
        url = "http://127.0.0.1:49175"
        pending, moved, unknown = ("a" * 32, "b" * 32, "incoming:" + "c" * 32)
        tracked = {pending: {"kind": "movie", "tmdb_id": 73, "moved": ""},
                   moved: {"kind": "movie", "tmdb_id": 524, "moved": "Destino"}}
        organizer = Mock()
        organizer.tracked_downloads.return_value = tracked
        organizer.incoming_downloads.return_value = [{"hash": unknown, "status": "completed"}]
        window = SimpleNamespace(organizer=organizer, stop_event=Event())
        with patch("app.Mule") as client:
            client.return_value.downloads.return_value = [
                {"hash": pending, "status": "completed"}, {"hash": moved, "status": "completed"},
            ]
            preferences = SimpleNamespace(mule_url=url, mule_password="fake")
            _, _, _, _, (_, _, active, _) = Window.read_download_queue(window, preferences)
        self.assertEqual(active, {pending: ("movie", 73)})

    def test_incoming_file_reuses_tracked_tmdb_reference_after_leaving_amule_queue(self):
        digest = "f" * 32
        url = "http://127.0.0.1:49175"
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            incoming = root / "incoming"
            incoming.mkdir()
            source = incoming / "Pelicula.mkv"
            source.write_bytes(b"video")
            organizer = Organizer(root / "transfers.sqlite3")
            mule = Mock(base=url + "/api/v1/", started_searches=[])
            item = {"media_type": "movie", "id": 73, "title": "Ejemplo"}
            organizer.enqueue(mule, {"hash": digest}, item, None)
            shared = {"hash": digest, "name": source.name, "size_bytes": 5, "incomplete": False}
            replies = {"categories/0": {"save_path": str(incoming)}, "shared": {"shared": [shared]},
                       f"shared/{digest}": {**shared, "directory": str(incoming)}}
            mule.call.side_effect = replies.__getitem__
            tracked = organizer.tracked_downloads(url)
            rows = organizer.incoming_downloads(mule, [], tracked)
            self.assertEqual([row["hash"] for row in rows], [digest])
            self.assertEqual(tracked[digest]["tmdb_id"], 73)
            downloads, moves = partition_transfers(rows, organizer.unassigned_downloads(mule.base, rows),
                                                   tracked, {"movie": "Destino"})
            self.assertEqual(downloads, {})
            self.assertEqual(moves[digest]["status"], "pending_move")

    def test_incoming_file_without_amule_queue_entry_can_be_assigned_and_moved(self):
        url = "http://127.0.0.1:49175"
        item = {"media_type": "tv", "id": 8, "name": "Ejemplo", "first_air_date": "2021-01-01"}
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            incoming, series = root / "incoming", root / "series"
            incoming.mkdir()
            series.mkdir()
            source = incoming / "sin-referencia.1080p.mkv"
            source.write_bytes(b"video")
            (incoming / "incompleto.part").write_bytes(b"partial")
            preferences = SimpleNamespace(mule_url=url, mule_password="fake", series_directory=str(series),
                                          movies_directory="")
            organizer = Organizer(root / "transfers.sqlite3")
            with patch("organizer.Mule") as client:
                mule = client.return_value
                mule.base = url + "/api/v1/"
                mule.call.return_value = {"save_path": str(incoming)}
                mule.downloads.return_value = []
                rows = organizer.incoming_downloads(mule, [])
                self.assertEqual([row["name"] for row in rows], [source.name])
                digest = rows[0]["hash"]
                self.assertEqual(organizer.unassigned_downloads(mule.base, rows), {digest})
                organizer.assign_completed(preferences, digest, item, (1, 2), source_name=source.name)
                self.assertEqual(organizer.unassigned_downloads(mule.base, rows), set())
                moved, problems = Organizer(organizer.database).organize_pending(preferences)
            destination = series / "Ejemplo (2021)" / "Season 01" / "Ejemplo (2021) - S01E02 [1080p].mkv"
            self.assertEqual((moved, problems), ([destination.name], []))
            self.assertEqual(destination.read_bytes(), b"video")
            self.assertFalse(source.exists())

    def test_clear_all_removes_pending_and_completed_requests_for_selected_server(self):
        url = "http://127.0.0.1:49175"
        other = "http://127.0.0.1:49176"
        item = {"media_type": "movie", "id": 8, "title": "Ejemplo"}
        digest = "f" * 32
        with tempfile.TemporaryDirectory() as folder:
            requests = AutomaticRequests(SimpleNamespace(database=Path(folder) / "transfers.sqlite3"))
            requests.add(url, item)
            requests.add(url, dict(item, id=9))
            requests.add(other, item)
            requests.save_manual("manual", url, item, None)
            requests.save_manual("other", other, item, None)
            with closing(requests.connect()) as connection, connection:
                connection.execute("UPDATE requests SET hash=?, state='queued' WHERE server=? AND tmdb_id=8",
                                   (digest, url))
            requests.clear_all(url)
            self.assertEqual(requests.rows(url), [])
            self.assertEqual(len(requests.rows(other)), 1)
            self.assertEqual([row["key"] for row in requests.manual_rows()], ["other"])
            tracked = {digest: {"kind": "movie", "title": "Ejemplo", "year": ""}}
            with patch.object(requests, "needs_alternative", return_value=True):
                requests.restore_tracked_downloads(url, tracked, {digest: {}})
            self.assertEqual(requests.rows(url), [])

    def test_global_episode_accepts_localized_title_with_two_complete_sources_and_unknown_quality(self):
        item = {"media_type": "tv", "name": "Ejemplo", "original_language": "en"}
        row = {"name": "Ejemplo.1x02.La noche del mago.avi", "hash": "a" * 32,
               "size_bytes": 100_000_000, "sources": {"total": 5, "complete": 2}}
        with patch("services.request", return_value={"role": "admin", "token": "test"}):
            mule = Mule("http://127.0.0.1:49180", "test")
        mule.search_media_query = Mock(return_value=[row])
        self.assertEqual(mule.find_media(item, (1, 2), "global", "castellano", "1080p", require_language=True), [row])
        mule.search_media_query.assert_called_once()

    def test_empty_automatic_search_distinguishes_excluded_files_and_other_languages(self):
        item = {"media_type": "tv", "name": "Ejemplo", "original_language": "en"}
        with patch("services.request", return_value={"role": "admin", "token": "test"}):
            mule = Mule("http://127.0.0.1:49181", "test")
        for tags, excluded, expected in (("Castellano", {"a" * 32}, "no_new_candidates"),
                                         ("ENG", set(), "other_language")):
            row = {"name": f"Ejemplo.S01E02.{tags}.mkv", "hash": "a" * 32,
                   "size_bytes": 100_000_000, "sources": {"total": 5, "complete": 2}}
            mule.search_media_query = Mock(return_value=[row])
            self.assertEqual(mule.find_media(item, (1, 2), "kad", "castellano", "1080p",
                                             require_language=True, exclude=excluded), [])
            self.assertEqual(mule.search_empty_reason, expected)

    def test_localized_title_is_a_language_signal_without_explicit_audio(self):
        item = {"media_type": "tv", "name": "Ejemplo", "original_language": "en"}
        rows = [
            {"name": f"Ejemplo.S01E02.{tags}.mkv", "hash": digest * 32,
             "size_bytes": 100_000_000, "sources": {"total": 5, "complete": 2}}
            for digest, tags in (("a", "Dual"), ("b", "El fin de una leyenda.Dual"),
                                 ("c", "La noche del mago.ENG"), ("d", "Castellano"),
                                 ("e", "La nuit.Dual"))
        ]
        for language, preferred in (("castellano", "db"), ("french", "e"), ("english", "c")):
            ranked = ranked_results(rows, item, (1, 2), language, require_language=True)
            self.assertEqual("".join(row["hash"][0] for row in ranked[:len(preferred)]), preferred)
        self.assertNotIn(rows[2], ranked_results(rows, item, (1, 2), "castellano", require_language=True))

    def test_amule_cleanup_only_deletes_owned_search_matching_its_original_identity(self):
        searches = {"searches": [
            {"search_id": 1, "started_at": 100, "query": "ejemplo", "type": "global"},
            {"search_id": 2, "started_at": 200, "query": "ejemplo", "type": "global"},
            {"search_id": 3, "started_at": 100, "query": "manual", "type": "global"},
        ]}
        owned = [(1, 100, "ejemplo", "global"), (2, 100, "ejemplo", "global")]
        with patch("services.request", side_effect=[{"role": "admin", "token": "test"}, searches, None]) as request:
            mule = Mule("http://127.0.0.1:49175", "test")
            self.assertEqual(mule.delete_searches(owned), set(owned))
        deleted = [call.args[0] for call in request.call_args_list if call.kwargs.get("method") == "DELETE"]
        self.assertEqual(deleted, [mule.base + "search/1"])

    def test_completed_download_retires_searches_after_reopening_tracking_database(self):
        digest = "f" * 32
        owned = (1, 100, "ejemplo", "global")
        with tempfile.TemporaryDirectory() as folder:
            database = Path(folder) / "transfers.sqlite3"
            mule = SimpleNamespace(base="http://127.0.0.1:49175/api/v1/", started_searches=[owned],
                                   delete_searches=Mock(side_effect=lambda searches: searches))
            Organizer(database).track_download_searches(mule, digest)
            organizer = Organizer(database)
            organizer.clean_download_searches(mule, [{"hash": digest, "status": "downloading"}])
            mule.delete_searches.assert_called_once_with(set())
            organizer.clean_download_searches(mule, [{"hash": digest, "status": "completed"}])
            mule.delete_searches.assert_called_with({owned})
            organizer.clean_download_searches(mule, [{"hash": digest, "status": "completed"}])
            mule.delete_searches.assert_called_with(set())

    def test_clear_finished_preserves_pending_searches_and_active_downloads(self):
        url = "http://127.0.0.1:49175"
        with tempfile.TemporaryDirectory() as folder:
            requests = AutomaticRequests(SimpleNamespace(database=Path(folder) / "transfers.sqlite3"))
            for number in range(1, 6):
                requests.add(url, {"media_type": "movie", "id": number, "title": f"Ejemplo {number}"})
            with closing(requests.connect()) as connection, connection:
                connection.executemany("UPDATE requests SET state=?, hash=? WHERE tmdb_id=?", (
                    ("missing", "", 1), ("error", "", 2), ("queued", "a" * 32, 3), ("queued", "b" * 32, 4),
                ))
                connection.execute("INSERT INTO replacements (request_id, blocked_hash, checked_at) VALUES (1, ?, 0)",
                                   ("c" * 32,))
            requests.clear_finished(url, [], {"a" * 32})
            self.assertEqual({row["tmdb_id"] for row in requests.rows(url)}, {4, 5})
            with closing(requests.connect()) as connection:
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM replacements").fetchone()[0], 0)

    def test_automatic_audio_priority_and_ambiguous_alias(self):
        item = {"media_type": "tv", "name": "Ejemplo", "original_language": "en"}
        rows = [
            {"name": f"Ejemplo.S01E02.{tags}.mkv", "hash": digest * 32,
             "size_bytes": 100_000_000, "sources": {"total": 5, "complete": 2}}
            for digest, tags in (("a", "Dual"), ("b", "French"), ("c", "English"), ("d", "Dual Spanish-English"))
        ]
        rows[2]["alternate_names"] = [{"name": "Ejemplo.S01E02.1080p.mkv", "ecid": 0}]
        args = (rows, item, (1, 2), "castellano")
        for enabled, expected in ((False, "da"), (True, "dcba")):
            ranked = ranked_results(*args, require_language=True, allow_other_languages=enabled)
            self.assertEqual("".join(row["hash"][0] for row in ranked), expected)

    def test_broad_episode_search_only_skips_recent_absences(self):
        item = {"media_type": "tv", "name": "Ejemplo"}
        match = {"name": "Ejemplo.S01E08.Castellano.1080p.mkv", "hash": "a" * 32,
                 "size_bytes": 100_000_000, "sources": {"total": 8, "complete": 2}}
        with patch("services.request", return_value={"role": "admin", "token": "test"}):
            mule = Mule("http://127.0.0.1:49179", "test")
        mule.search_media_query = Mock(side_effect=lambda query, *args, **kwargs: [match] if query == "ejemplo" else [])

        for number, moment, expected_query, expected_results in (
                (1, 100, True, []),
                (2, 200, False, []),
                (8, 201, True, [match]),
                (2, 802, True, [])):
            with self.subTest(episode=number, moment=moment), patch("services.time.monotonic", return_value=moment):
                mule.search_media_query.reset_mock()
                self.assertEqual(mule.find_media(item, (1, number), "kad", "español", "1080p",
                                                 require_language=True), expected_results)
                self.assertEqual(any(call.args[0] == "ejemplo" for call in mule.search_media_query.call_args_list),
                                 expected_query)

    def test_automatic_episode_stops_after_first_strong_1x_result(self):
        item = {"media_type": "tv", "name": "Ejemplo", "original_name": "Example"}
        match = {"name": "Ejemplo.1x02.Castellano.1080p.mkv", "hash": "a" * 32,
                 "size_bytes": 100_000_000, "sources": {"total": 8, "complete": 2}}
        with patch("services.request", return_value={"role": "admin", "token": "test"}):
            mule = Mule("http://127.0.0.1:49176", "test")
        mule.search_media_query = Mock(return_value=[match])
        self.assertEqual(mule.find_media(item, (1, 2), "global", "español", "1080p", require_language=True), [match])
        mule.search_media_query.assert_called_once_with("ejemplo 1x02", "global", (1, 2), batch=1, title_variant=0)

    def test_automatic_episode_checks_canonical_format_if_fast_result_is_weaker(self):
        item = {"media_type": "tv", "name": "Ejemplo"}
        weak = {"name": "Ejemplo.1x02.Castellano.720p.mkv", "hash": "a" * 32,
                "size_bytes": 100_000_000, "sources": {"total": 8, "complete": 2}}
        strong = {"name": "Ejemplo.S01E02.Castellano.1080p.mkv", "hash": "b" * 32,
                  "size_bytes": 100_000_000, "sources": {"total": 8, "complete": 2}}
        with patch("services.request", return_value={"role": "admin", "token": "test"}):
            mule = Mule("http://127.0.0.1:49177", "test")
        mule.search_media_query = Mock(side_effect=[[weak], [strong]])
        self.assertEqual(mule.find_media(item, (1, 2), "global", "español", "1080p", require_language=True)[0], strong)
        self.assertEqual([call.args[0] for call in mule.search_media_query.call_args_list],
                         ["ejemplo 1x02", "ejemplo s01e02"])

    def test_manual_episode_retains_canonical_first_and_collects_title_variants(self):
        item = {"media_type": "tv", "name": "Ejemplo", "original_name": "Example"}
        match = {"name": "Ejemplo.S01E02.Castellano.1080p.mkv", "hash": "a" * 32,
                 "size_bytes": 100_000_000, "sources": {"total": 8, "complete": 2}}
        with patch("services.request", return_value={"role": "admin", "token": "test"}):
            mule = Mule("http://127.0.0.1:49178", "test")
        mule.search_media_query = Mock(side_effect=[[match], []])
        self.assertEqual(mule.find_media(item, (1, 2), "global", "español", "1080p"), [match])
        self.assertEqual([call.args[0] for call in mule.search_media_query.call_args_list],
                         ["ejemplo s01e02", "example s01e02"])

    def test_interrupted_automatic_request_survives_restart_and_can_resume(self):
        item = {"media_type": "tv", "id": 8, "name": "Ejemplo"}
        url = "http://127.0.0.1:49175"
        with tempfile.TemporaryDirectory() as folder:
            organizer = SimpleNamespace(database=Path(folder) / "transfers.sqlite3")
            first = AutomaticRequests(organizer)
            self.assertTrue(first.add(url, item, (1, 2)))
            with closing(first.connect()) as connection, connection:
                connection.execute("UPDATE requests SET state='working'")
            second = AutomaticRequests(organizer)
            preferences = SimpleNamespace(mule_url=url)
            with patch.object(second, "search", side_effect=OperationCancelled):
                self.assertFalse(second.next_job(preferences, Mock()))
            self.assertEqual(second.rows(url)[0]["state"], "pending")
            third = AutomaticRequests(organizer)
            with patch.object(third, "search", return_value=("finished", "in_library")) as search:
                self.assertTrue(third.next_job(preferences, Mock()))
            self.assertEqual(search.call_args.args[2]["episode"], 2)
            self.assertEqual(third.rows(url), [])

    def test_manual_search_and_selected_hash_are_restored_until_removed(self):
        digest = "f" * 32
        url = "http://127.0.0.1:49175"
        key = f"{url}|tv|8|S01E02"
        with tempfile.TemporaryDirectory() as folder:
            organizer = SimpleNamespace(database=Path(folder) / "transfers.sqlite3")
            first = AutomaticRequests(organizer)
            first.save_manual(key, url, {"media_type": "tv", "id": 8, "name": "Ejemplo"}, (1, 2))
            first.select_manual_file(key, digest)
            second = AutomaticRequests(organizer)
            window = SimpleNamespace(
                automatic=second, manual_requests={}, manual_search_entry=Window.manual_search_entry,
                preferences=SimpleNamespace(mule_url=url, mule_password="fake"), library_job=None,
                start_manual_search=Mock(),
            )
            Window.restore_manual_requests(window)
            self.assertEqual(window.manual_requests[key]["saved_hash"], digest)
            self.assertEqual(window.manual_requests[key]["episode"], (1, 2))
            Window.resume_manual_search(window)
            window.start_manual_search.assert_called_once_with(window.manual_requests[key], show_loading=False)
            second.remove_manual(key)
            self.assertEqual(AutomaticRequests(organizer).manual_rows(), [])

    def test_resumed_request_recognizes_the_previously_selected_completed_file(self):
        digest = "f" * 32
        url = "http://127.0.0.1:49175"
        with tempfile.TemporaryDirectory() as folder:
            organizer = SimpleNamespace(database=Path(folder) / "transfers.sqlite3")
            requests = AutomaticRequests(organizer)
            item = {"media_type": "movie", "id": 8, "title": "Ejemplo"}
            self.assertTrue(requests.add(url, item))
            with closing(requests.connect()) as connection, connection:
                connection.execute("UPDATE requests SET state='working', hash=?", (digest,))
            reopened = AutomaticRequests(organizer)
            preferences = SimpleNamespace(mule_url=url, mule_password="fake")
            inventory = SimpleNamespace(matching=lambda _: [])
            with patch("automatic_requests.Mule") as mule:
                mule.return_value.downloads.return_value = [{"hash": digest, "status": "completed"}]
                self.assertTrue(reopened.next_job(preferences, inventory))
                mule.return_value.find_media.assert_not_called()
            self.assertEqual(reopened.rows(url)[0]["state"], "queued")

    def test_optional_search_log_connects_queries_ranking_and_selected_file(self):
        digest = "d" * 32
        filename = "Ejemplo.2020.1080p.Castellano.mkv"
        row = {"name": filename, "hash": digest, "size_bytes": 100_000_000,
               "sources": {"total": 12, "complete": 3},
               "alternate_names": [{"name": "C:/Privado/Ejemplo.2020.Castellano.mkv", "ecid": 2}]}
        item = {"media_type": "movie", "id": 8, "title": "Ejemplo", "release_date": "2020-01-01"}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / SEARCH_RESULTS_LOG
            test_logger = logging.Logger("test_search_output", logging.INFO)
            handler = logging.FileHandler(path, mode="w", encoding="utf-8", delay=True)
            test_logger.addHandler(handler)
            try:
                with patch("services.request", return_value={"role": "admin", "token": "test"}):
                    mule = Mule("https://amule.example", "test")
                mule.collect_search_results = Mock(return_value=[row])
                mule.download = Mock()
                organizer = Organizer(Path(folder) / "transfers.sqlite3")
                with patch("diagnostics.search_results_logger", test_logger):
                    mule.find_media(item, None, "kad", "español", "1080p")
                    self.assertFalse(path.exists())
                    ranked = mule.find_media(item, None, "kad", "español", "1080p", search_log_mode="manual")
                    organizer.enqueue(mule, ranked[0], item, None)
            finally:
                handler.close()
            contents = path.read_text(encoding="utf-8")
            events = [json.loads(line) for line in contents.splitlines()]
            self.assertEqual([entry["event"] for entry in events], ["started", "query", "ranked", "selected"])
            self.assertEqual(len({entry["search_id"] for entry in events}), 1)
            self.assertEqual(events[1]["results"][0]["sources"], 12)
            self.assertEqual(events[-1]["file"]["name"], filename)
            self.assertNotIn("C:/Privado", contents)

    def test_request_can_start_during_rescan_when_an_index_is_available(self):
        worker = Mock()
        window = SimpleNamespace(automatic_job=None, preferences=SimpleNamespace(auto_download=True, mule_password="test"),
                                 library_job=Mock(), library_result=None, next_automatic_check=0,
                                 next_blocked_check=float("inf"), automatic_executor=worker,
                                 automatic=SimpleNamespace(next_job=Mock()), inventory=Mock())
        Window.update_automatic_requests(window)
        worker.submit.assert_not_called()
        window.library_result = LibraryScan([], 0)
        Window.update_automatic_requests(window)
        worker.submit.assert_called_once_with(window.automatic.next_job, window.preferences, window.inventory, False)

    def test_completed_downloads_appear_in_library_stage_only(self):
        rows = [{"hash": digest, "name": f"{digest}.mkv", "status": state} for digest, state in (
            ("a", "downloading"), ("b", "completed"), ("c", "completed"),
            ("d", "completed"), ("e", "completed"), ("f", "completed"),
        )]
        tracked = {
            "b": {"kind": "movie", "moved": "", "problem": ""},
            "c": {"kind": "tv", "moved": "", "problem": ""},
            "e": {"kind": "movie", "moved": "Destino", "problem": ""},
            "f": {"kind": "movie", "moved": "", "problem": "Archivo ocupado"},
        }
        downloads, moves = partition_transfers(rows, {"d"}, tracked, {"movie": "Destino"})
        self.assertEqual(list(downloads), ["a"])
        self.assertEqual({key: row["status"] for key, row in moves.items()}, {
            "b": "pending_move", "c": "missing_destination", "d": "unassigned", "f": "move_error",
        })
        self.assertEqual(moves["f"]["move_problem"], "Archivo ocupado")

    def test_request_badge_tracks_pending_and_queued_until_queue_confirms_removal(self):
        digest = "f" * 32
        url = "http://127.0.0.1:49175"
        request = {"kind": "tv", "tmdb_id": 8, "state": "pending", "hash": ""}
        window = SimpleNamespace(
            preferences=SimpleNamespace(mule_url=url), request_queue_snapshot=(url, 0, {}, set()),
            automatic=SimpleNamespace(rows=Mock(return_value=[request])), manual_requests={},
            requested_media_ids=set(), requested_titles=set(), request_hashes_seen={},
            refresh_availability=Mock(),
        )
        item = {"media_type": "tv", "id": 8, "name": "Ejemplo"}
        Window.refresh_request_badges(window)
        self.assertTrue(Window.media_requested(window, item))
        request.update(state="queued", hash=digest)
        with patch("app.time.monotonic", return_value=100):
            Window.refresh_request_badges(window)
        window.request_queue_snapshot = (url, 110, {digest: None}, set())
        Window.refresh_request_badges(window)
        self.assertTrue(Window.media_requested(window, item))
        window.request_queue_snapshot = (url, 120, {}, set())
        Window.refresh_request_badges(window)
        self.assertFalse(Window.media_requested(window, item))
        request["state"] = "error"
        Window.refresh_request_badges(window)
        self.assertFalse(Window.media_requested(window, item))

    def test_source_checks_wait_for_a_stall_and_fresh_check_bypasses_cache(self):
        digest = "d" * 32
        with patch("services.request", return_value={"role": "admin", "token": "test"}):
            mule = Mule("http://127.0.0.1:49174", "test")
        mule.downloads = Mock(side_effect=lambda **_: [{
            "hash": digest, "status": "waiting", "sources": {"total": 1},
        }])
        mule.call = Mock(return_value={"clients": [{"download_state": "low_to_low_ip"}]})
        with patch("services.time.monotonic", return_value=100):
            self.assertNotIn("low_id_blocked", mule.downloads_with_connectivity(reuse_recent=True)[0])
        mule.call.assert_not_called()
        with patch("services.time.monotonic", return_value=125):
            self.assertTrue(mule.downloads_with_connectivity(reuse_recent=True)[0]["low_id_blocked"])
            self.assertTrue(mule.downloads_with_connectivity(reuse_recent=True)[0]["low_id_blocked"])
            mule.call.assert_called_once()
            mule.downloads_with_connectivity(only_hash=digest)
            self.assertEqual(mule.call.call_count, 2)

    def test_queue_snapshot_is_copied_and_invalidated_after_cancel(self):
        digest = "a" * 32
        with patch("services.request", return_value={"role": "admin", "token": "test"}):
            mule = Mule("http://127.0.0.1:49173", "test")
        mule.call = Mock(return_value={"downloads": [{"hash": digest, "sources": {"total": 1}}]})
        mule.downloads()[0]["sources"]["total"] = 0
        self.assertEqual(mule.downloads(reuse_recent=True)[0]["sources"]["total"], 1)
        mule.call.assert_called_once()
        mule.cancel_download(digest)
        mule.downloads(reuse_recent=True)
        self.assertEqual(mule.call.call_count, 3)

    def test_replacement_does_not_cancel_a_download_that_resumed(self):
        digest = "a" * 32
        with tempfile.TemporaryDirectory() as folder:
            organizer = SimpleNamespace(database=Path(folder) / "transfers.sqlite3")
            requests = AutomaticRequests(organizer)
            mule = Mock()
            mule.downloads_with_connectivity.return_value = [{
                "hash": digest, "status": "downloading", "speed_bytes_per_second": 200,
                "sources": {"total": 2, "transferring": 1},
            }]
            job = {"id": 1, "hash": digest, "server": "test", "kind": "movie",
                   "tmdb_id": 1, "scope": "item", "season": -1, "episode": -1}
            previous = {"status": "waiting", "low_id_blocked": True, "sources": {"total": 1}}
            requests.finish_replacement(mule, job, "b" * 32, previous)
            mule.downloads_with_connectivity.assert_called_once_with(only_hash=digest)
            mule.cancel_download.assert_not_called()


class CatalogPagingTests(unittest.TestCase):
    def test_detail_response_for_previous_selection_is_ignored(self):
        page = object()
        job = Mock(done=Mock(return_value=True))
        window = SimpleNamespace(
            detail_job=(("movie", 1), page, job, "token"),
            detail_item={"media_type": "movie", "id": 2},
            pages=Mock(currentWidget=Mock(return_value=page)),
            preferences=SimpleNamespace(catalog_token="token"), show_online_detail=Mock(),
        )
        Window.update_detail_job(window)
        self.assertIsNone(window.detail_job)
        window.show_online_detail.assert_not_called()
        job.result.assert_not_called()

    def test_recent_episodes_are_rendered_without_another_request(self):
        episodes = [{"episode_number": 1}]
        window = SimpleNamespace(
            detail_item={"id": 7}, local_record=Mock(return_value=None),
            preferences=SimpleNamespace(catalog_token="token"),
            episode_cache={(7, 2): (100, episodes)}, series_page=Mock(), discover_executor=Mock(),
        )
        with patch("app.time.monotonic", return_value=101):
            Window.load_episodes(window, 2)
        window.series_page.show_episodes.assert_called_once_with(2, episodes)
        window.discover_executor.submit.assert_not_called()

    def test_header_search_uses_discover_from_library_and_other_pages(self):
        for kind, active in (("movie", False), ("tv", False), ("", False), ("", True)):
            with self.subTest(kind=kind, active=active):
                button = Mock()
                window = SimpleNamespace(
                    kind=kind, nav_buttons={"": button}, catalog_page=object(), pages=Mock(),
                    discover=Mock(active=Mock(return_value=active)),
                )
                Window.search_catalog(window)
                self.assertEqual(window.kind, "")
                window.discover.refresh.assert_called_once_with()
                if active:
                    window.pages.setCurrentWidget.assert_not_called()
                else:
                    button.setChecked.assert_called_once_with(True)
                    window.pages.setCurrentWidget.assert_called_once_with(window.catalog_page)

    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def test_saved_poster_is_drawable_without_queueing_a_network_job(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "poster.jpg"
            original = QPixmap(30, 45)
            original.fill(Qt.GlobalColor.blue)
            self.assertTrue(original.save(str(path)))
            window = SimpleNamespace(artwork={}, library_poster_bytes={"/poster.jpg": path.read_bytes()},
                                     artwork_jobs={}, artwork_executor=Mock())
            poster = Window.queue_artwork(window, "/poster.jpg")
            self.assertEqual(poster.size(), original.size())
            window.artwork_executor.submit.assert_not_called()

    def test_queue_tables_have_balanced_heights_and_independent_scroll(self):
        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.setChildrenCollapsible(False)
        search = SearchQueueTable()
        downloads = TransferTable()
        moves = TransferTable(library=True)
        for index, table in enumerate((search, downloads, moves)):
            splitter.addWidget(QueueSection(QLabel("Sección"), table, QPushButton("Acción"), empty_text="Sin archivos"))
            splitter.setStretchFactor(index, 1)
        splitter.setSizes([200, 200, 200])
        splitter.resize(900, 690)
        splitter.show()
        search.update_requests([(("automatic", i), f"Búsqueda {i}", "Pendiente", "", "pending") for i in range(30)])
        downloads.update_transfers({str(i): {"name": f"Descarga {i:02}", "status": "waiting"} for i in range(30)})
        moves.update_transfers({
            "a": {"name": "Archivo activo", "status": "moving", "progress": {"percent": 28}, "remaining_seconds": 75},
        })
        self.application.processEvents()
        heights = [table.height() for table in (search, downloads, moves)]
        self.assertLessEqual(max(heights) - min(heights), 2)
        search.verticalScrollBar().setValue(120)
        self.assertEqual(search.verticalScrollBar().value(), 120)
        self.assertEqual(downloads.verticalScrollBar().value(), 0)
        self.assertEqual(moves.cellWidget(0, moves.progress_column).format(), "28%")
        self.assertEqual(moves.item(0, moves.columns.index("remaining")).text(), "1 min 15 s")
        splitter.close()

    def test_large_search_queue_updates_without_recreating_rows_or_losing_selection(self):
        table = SearchQueueTable()
        table.resize(900, 260)
        manual = (("manual", "pelicula"), "Película", "Para revisar", "3 resultados", "active")
        rows = [manual, *[(("automatic", i), f"Episodio {i}", "Pendiente", "", "pending") for i in range(4_000)]]
        table.update_requests(rows)
        table.show()
        self.application.processEvents()
        table.selectRow(0)
        table.verticalScrollBar().setValue(800)
        model = table.model()
        changes, resets = [], []
        model.dataChanged.connect(lambda first, last, *_: changes.append((first.row(), last.row())))
        model.modelReset.connect(lambda: resets.append(True))
        rows = list(rows)
        rows[500] = (rows[500][0], "Episodio 499", "Buscando", "", "active")
        table.update_requests(rows)
        self.assertEqual(changes, [(500, 500)])
        self.assertEqual(resets, [])
        self.assertEqual(table.verticalScrollBar().value(), 800)
        table.update_requests([*rows[:500], *rows[501:]])
        self.assertEqual(model.rowCount(), 4_000)
        self.assertEqual(table.currentIndex().data(Qt.ItemDataRole.UserRole), "pelicula")
        self.assertEqual(table.verticalScrollBar().value(), 800)
        table.close()

    def test_requested_ribbon_preserves_availability_ribbon(self):
        poster = poster_icon(None, "tv", "Incompleta", True).pixmap(ART_SIZE).toImage()
        self.assertEqual(poster.pixelColor(20, ART_SIZE.height() - 60).name(), "#1d4ed8")
        self.assertEqual(poster.pixelColor(20, ART_SIZE.height() - 25).name(), "#46351d")

    def test_detail_page_has_no_request_badge(self):
        for kind in ("movie", "tv"):
            page = CinemaPage(lambda: None, lambda *_: None, kind=kind)
            self.assertIsNone(page.findChild(QLabel, "requestedBadge"))
            page.close()

    def test_metadata_refresh_waits_for_scroll_and_keeps_anchor_after_reordering(self):
        view = PosterGridView()
        view.resize(190, 350)
        view.setViewMode(QListView.IconMode)
        view.setVerticalScrollMode(QListView.ScrollPerPixel)
        view.setGridSize(QSize(150, 210))

        def append(title):
            card = QListWidgetItem(title)
            card.setData(Qt.ItemDataRole.UserRole, {"title": title, "media_type": "movie"})
            view.addItem(card)
            return card

        for number in range(10):
            append(f"Película {number}")
        view.show()
        self.application.processEvents()
        scroll = view.verticalScrollBar()
        scroll.setValue(260)
        anchor = view.item(1)
        offset = view.visualItemRect(anchor).top()

        def reorder():
            view.insertItem(0, view.takeItem(view.count() - 1))

        window = SimpleNamespace(available_page=view, pages=SimpleNamespace(currentWidget=lambda: view),
                                 kind="movie", available_results=view, library_cards_pending={"movie"},
                                 library_cards_timer=Mock(), library_scroll_at=100, show_available=Mock(side_effect=reorder))
        with patch("app.time.monotonic", return_value=100.1):
            Window.apply_pending_library_cards(window)
        window.show_available.assert_not_called()
        with patch("app.time.monotonic", return_value=101):
            Window.apply_pending_library_cards(window)
        window.show_available.assert_called_once()
        self.assertEqual(view.visualItemRect(anchor).top(), offset)

    def test_new_page_keeps_existing_cards_and_scroll_position(self):
        view = PosterGridView()
        view.resize(490, 530)
        view.setViewMode(QListView.IconMode)
        view.setVerticalScrollMode(QListView.ScrollPerPixel)
        view.setGridSize(QSize(150, 210))
        view.show()
        callbacks = []
        window = SimpleNamespace(
            results=view, status=QLabel(),
            add_discover_placeholder=lambda target, count: Window.add_discover_placeholder(None, target, count),
            fill_cards=lambda target, rows: [target.addItem(QListWidgetItem(str(item["id"]))) for item in rows],
        )
        controller = SimpleNamespace(
            window=window, media="movie", term="", catalog=Mock(), filters={}, result_page=1,
            entries={}, has_more=True, auto_paused=False, empty_pages=0, more=QPushButton(),
            can_load_more=lambda: True, fill_result_viewport=lambda: None,
            submit=lambda _key, _work, callback: callbacks.append(callback),
        )
        controller.remove_result_placeholders = lambda: DiscoverView.remove_result_placeholders(controller)
        DiscoverView.load_more(controller)
        self.application.processEvents()
        scroll = view.verticalScrollBar()
        scroll.setValue(95)
        self.assertEqual(scroll.value(), 95)
        callbacks.pop()({"results": [{"id": i} for i in range(20)], "total_pages": 2})
        first = view.item(0)
        DiscoverView.load_more(controller)
        callbacks.pop()({"results": [{"id": 20}], "total_pages": 2})
        self.assertIs(view.item(0), first)
        self.assertEqual(view.count(), 21)
        self.assertEqual(scroll.value(), 95)
