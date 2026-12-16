"""Offline regressions for status display and status cache memory."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, patch

import main


class DashboardTests(unittest.IsolatedAsyncioTestCase):
    def test_compact_legacy_cache_preserves_full_status_and_invalidates(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "status.json"
            entry = {"status": path}
            legacy = {"state": "submitted", "position": [1, 2, 3],
                      "screen_text": ["Задание: Обучение"], "events": ["Test " * 2000]}
            path.write_text(json.dumps(legacy), encoding="utf-8")
            snapshot = main.read_state_info(entry)
            self.assertEqual(snapshot, {"state": "submitted", "in_world": True})
            self.assertIs(main.read_state_info(entry), snapshot)
            self.assertEqual(main.read_status(entry), legacy)
            path.write_text('{"state":"submitted","in_world":false}', encoding="utf-8")
            self.assertFalse(main.world_evidence(main.read_state_info(entry)))
            path.with_name("state.json").write_text(
                '{"state":"authenticated","in_world":true}', encoding="utf-8")
            self.assertEqual(main.read_state_info(entry), {"state": "authenticated", "in_world": True})

    def test_old_state_file_rechecks_fresh_status(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "status.json"
            path.with_name("state.json").write_text('{"state":"submitted"}', encoding="utf-8")
            entry = {"status": path}
            path.write_text('{"state":"submitted","in_world":false}', encoding="utf-8")
            self.assertFalse(main.world_evidence(main.read_state_info(entry)))
            path.write_text('{"state":"submitted","in_world":true}', encoding="utf-8")
            self.assertTrue(main.world_evidence(main.read_state_info(entry)))

    def test_batch_summary_preserves_counters(self):
        def entry(state, live=True, **fields):
            return {"process": NS(poll=lambda: None if live else 1),
                    "snapshot": dict(state=state, **fields)}
        entries = dict(enumerate([entry("authenticated", in_world=True), entry("submitted"),
                                  entry("submitted", in_world=True), entry("connecting"),
                                  entry("idle", False)]))
        with patch.object(main, "read_state_info", side_effect=lambda e: e["snapshot"]) as read:
            summary = main.batch_summary({"bots": entries, "batch_total": 7, "batch_attempted": 5})
        self.assertEqual(read.call_count, 4)
        self.assertEqual(summary.splitlines(), [
            "Запущено процессов: 4/7", "Соединение установлено: 3",
            "🟢 В игре (получены игровые данные): 2", "Вход подтверждён протоколом: 1",
            "Регистрация отправлена, ждём игровые данные: 1", "Ожидают соединения: 1",
            "В очереди: 2", "Не работают: 1"])

    def test_rss_report_counts_parent_and_measured_live_workers(self):
        entries = {i: {"process": NS(pid=i, poll=lambda i=i: 1 if i == 3 else None)}
                   for i in (1, 2, 3)}
        values = {0: 2048, 1: 1024, 2: None}
        with patch.object(main.os, "getpid", return_value=0), \
                patch.object(main, "process_rss_kib", side_effect=values.__getitem__) as reader:
            result = main.memory_summary({"bots": entries})
        self.assertEqual([c.args[0] for c in reader.call_args_list], [0, 1, 2])
        self.assertEqual(result, "\nRAM процессов (RSS): 3.0 МиБ"
                                 " (2/3 измерено; общая память может учитываться повторно)")
        with patch.object(main, "process_rss_kib", return_value=None):
            self.assertEqual(main.memory_summary({"bots": entries}), "")

    async def test_status_page_keeps_insertion_order_and_navigation(self):
        entries = {n: {"nick": f"Bot_{n}", "process": NS(poll=lambda: None)}
                   for n in range(45, 0, -1)}
        update = NS(effective_chat=NS(type="private"))
        context = NS(args=[], bot_data={"bots": entries, "batch": "test"})
        with patch.object(main, "allowed", return_value=True), \
                patch.object(main, "read_state_info", return_value={"state": "connecting"}), \
                patch.object(main, "resource_summary", return_value=""), \
                patch.object(main, "memory_summary", return_value=""), \
                patch.object(main, "show_screen", new_callable=AsyncMock) as show:
            await main.status_command(update, context, page=1)
        args, kwargs = show.await_args
        self.assertIn("Страница 2/3", args[1])
        rows = kwargs["reply_markup"].inline_keyboard
        self.assertEqual([row[0].callback_data for row in rows[:20]],
                         [f"b:test:{number}:status" for number in range(25, 5, -1)])
        self.assertEqual([button.callback_data for button in rows[20]], ["status:page:0", "status:page:2"])
