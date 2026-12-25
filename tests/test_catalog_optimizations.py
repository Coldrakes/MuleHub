import os
import tempfile
import unittest
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLabel, QListView, QListWidgetItem, QPushButton, QSplitter
from PySide6.QtCore import QSize, Qt

from app import ART_SIZE, PosterGridView, Window, poster_icon
from automatic_requests import AutomaticRequests
from discover_catalog import DiscoverCatalog
from discover_view import DiscoverView
from library import LibraryEntry, LibraryScan, load_library_index, save_library_index, scan_libraries
from library_metadata import load_local_metadata, load_local_season, local_series_coverage
from media_detail import CinemaPage
from requests_view import QueueSection, TransferTable, compact_table, partition_transfers
from services import Mule, OperationCancelled, ServiceError


class LibraryOptimizationTests(unittest.TestCase):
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
            self.addCleanup(requests.keeper.close)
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
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def test_queue_tables_have_balanced_heights_and_independent_scroll(self):
        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.setChildrenCollapsible(False)
        search = compact_table(("Título", "Estado", "Detalle"), "Búsquedas")
        downloads = TransferTable()
        moves = TransferTable(library=True)
        for index, table in enumerate((search, downloads, moves)):
            splitter.addWidget(QueueSection(QLabel("Sección"), table, QPushButton("Acción"), empty_text="Sin archivos"))
            splitter.setStretchFactor(index, 1)
        splitter.setSizes([200, 200, 200])
        splitter.resize(900, 690)
        splitter.show()
        search.setRowCount(30)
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
