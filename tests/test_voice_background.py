"""后台语音发送路径回归测试：覆盖 worker 后台分支与 mixin 回退策略。"""
import importlib.util
import json
import sys
import tempfile
import unittest
import wave
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bridge"))

import bg_media
import voice_media
import voice_worker


def _write_wav(path):
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", ""))
        out.writeframes(bytes(32000))


def _load_voice_mixin(fake_engine):
    with patch.dict(sys.modules, {"engine": fake_engine, "cover_audio": SimpleNamespace()}):
        spec = importlib.util.spec_from_file_location("bg_test_voice_mixin", ROOT / "bridge" / "voice_mixin.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


@unittest.skipUnless(sys.platform == "win32", "Windows voice worker")
class VoiceWorkerBackgroundTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = self.temp.name
        data = Path(self.root, "data")
        self.jobs = data / "voice-send-jobs"
        self.jobs.mkdir(parents=True)
        (data / "voice-send.json").write_text(
            json.dumps({"Enabled": True, "Device": "stub-device", "RecordingHotkey": "Ctrl+Alt"}),
            encoding="utf-8",
        )
        self.job = self.jobs / ("b" * 32 + ".json")
        self.job.write_text(json.dumps({"Text": "你好", "Hwnd": 42}), encoding="utf-8")

    def _synth(self, _settings, _key, _text, outfile, _inst, _timeout):
        _write_wav(outfile)
        return {"RequestMs": 120, "HeadersMs": 80, "HttpStatus": 200}

    def test_background_send_never_activates_window_or_uses_hotkey(self):
        go = {
            "Chat": "文件传输助手",
            "Background": True,
            "Pid": 123,
            "Foreground": 99,
            "Unhide": True,
            "Timing": {"clickSettle": 0.2},
        }
        Path(str(self.job) + ".go").write_text(json.dumps(go, ensure_ascii=False), encoding="utf-8")
        # 模拟用户在两个非微信窗口之间切换（99 → 100），微信仍在后台。
        sender = SimpleNamespace(hwnd=42, original_fg=100, watch=SimpleNamespace(changed=False))
        info = {
            "nodes": [SimpleNamespace() for _ in range(bg_media.bg.MIN_NODES)],
            "ctrl": SimpleNamespace(ProcessId=123),
            "edit": SimpleNamespace(Name="文件传输助手长按鼠标 语音输入"),
            "value": "",
        }
        orig_timing = dict(bg_media.bg.TIMING)

        @contextmanager
        def fake_session(hwnd, unhide=True):
            self.assertEqual((hwnd, unhide), (42, True))
            yield sender

        def fake_record(s, chat, start, play, cancelled):
            self.assertIs(s, sender)
            self.assertEqual(chat, "文件传输助手")
            self.assertEqual(start, (20, 30))
            self.assertFalse(cancelled())
            play(lambda: None)

        try:
            with (
                patch.object(voice_worker, "user32") as u,
                patch.object(voice_worker, "_capture") as capture,
                patch.object(voice_worker.time, "sleep"),
                patch.object(voice_media, "require_device", return_value="stub-device"),
                patch.object(voice_media, "load_key", return_value="fixture-key"),
                patch.object(voice_media, "synthesize", side_effect=self._synth),
                patch.object(voice_media, "parse_shortcut") as parse_shortcut,
                patch.object(voice_media, "_media_player_play") as play_audio,
                patch.object(bg_media, "session", side_effect=fake_session),
                patch.object(bg_media.bg, "read_ui", return_value=info),
                patch.object(bg_media, "button", return_value=(20, 30)),
                patch.object(bg_media, "check_window"),
                patch.object(bg_media, "record", side_effect=fake_record),
            ):
                code = voice_worker.run(self.root, str(self.job))
            self.assertEqual(code, 0)
            self.assertEqual(bg_media.bg.TIMING["clickSettle"], 0.2)
            outcome = json.loads(Path(str(self.job) + ".result").read_text(encoding="utf-8"))
            self.assertEqual(outcome["Status"], "sent_unconfirmed")
            u.ShowWindow.assert_not_called()
            u.SetForegroundWindow.assert_not_called()
            u.SendInput.assert_not_called()
            capture.assert_not_called()
            parse_shortcut.assert_not_called()
            play_audio.assert_called_once()
        finally:
            bg_media.bg.TIMING = orig_timing

    def test_background_abort_before_recording_on_pid_change(self):
        go = {
            "Chat": "文件传输助手",
            "Background": True,
            "Pid": 123,
            "Foreground": 99,
            "Unhide": True,
        }
        Path(str(self.job) + ".go").write_text(json.dumps(go, ensure_ascii=False), encoding="utf-8")
        sender = SimpleNamespace(hwnd=42, original_fg=99, watch=SimpleNamespace(changed=False))
        info = {
            "nodes": [SimpleNamespace() for _ in range(bg_media.bg.MIN_NODES)],
            "ctrl": SimpleNamespace(ProcessId=456),
            "edit": SimpleNamespace(Name="文件传输助手长按鼠标 语音输入"),
            "value": "",
        }

        @contextmanager
        def fake_session(hwnd, unhide=True):
            yield sender

        with (
            patch.object(voice_worker, "user32") as u,
            patch.object(voice_worker.time, "sleep"),
            patch.object(voice_media, "require_device", return_value="stub-device"),
            patch.object(voice_media, "load_key", return_value="fixture-key"),
            patch.object(voice_media, "synthesize", side_effect=self._synth),
            patch.object(voice_media, "_media_player_play") as play_audio,
            patch.object(bg_media, "session", side_effect=fake_session),
            patch.object(bg_media.bg, "read_ui", return_value=info),
        ):
            code = voice_worker.run(self.root, str(self.job))
        self.assertEqual(code, 2)
        outcome = json.loads(Path(str(self.job) + ".result").read_text(encoding="utf-8"))
        self.assertEqual(outcome["Status"], "failed")
        play_audio.assert_not_called()
        u.ShowWindow.assert_not_called()
        u.SetForegroundWindow.assert_not_called()

    def test_background_playback_failure_cancels_and_reports_uncertain(self):
        go = {
            "Chat": "文件传输助手",
            "Background": True,
            "Pid": 123,
            "Foreground": 99,
            "Unhide": True,
        }
        Path(str(self.job) + ".go").write_text(json.dumps(go, ensure_ascii=False), encoding="utf-8")
        sender = Mock(hwnd=42, original_fg=99, watch=SimpleNamespace(changed=False))
        info = {
            "nodes": [SimpleNamespace() for _ in range(bg_media.bg.MIN_NODES)],
            "ctrl": SimpleNamespace(ProcessId=123),
            "edit": SimpleNamespace(Name="文件传输助手长按鼠标 语音输入"),
            "value": "",
        }

        @contextmanager
        def fake_session(hwnd, unhide=True):
            yield sender

        with (
            patch.object(voice_worker, "user32") as u,
            patch.object(voice_worker.time, "sleep"),
            patch.object(voice_media, "require_device", return_value="stub-device"),
            patch.object(voice_media, "load_key", return_value="fixture-key"),
            patch.object(voice_media, "synthesize", side_effect=self._synth),
            patch.object(voice_media, "_media_player_play", side_effect=RuntimeError("audio interrupted")),
            patch.object(bg_media, "session", side_effect=fake_session),
            patch.object(bg_media.bg, "read_ui", return_value=info),
            patch.object(bg_media, "button", return_value=(20, 30)),
            patch.object(bg_media, "check_window"),
            patch.object(bg_media, "record_state", return_value=((10, 10), (90, 10))),
        ):
            code = voice_worker.run(self.root, str(self.job))
        self.assertEqual(code, 3)
        outcome = json.loads(Path(str(self.job) + ".result").read_text(encoding="utf-8"))
        self.assertEqual(outcome["Status"], "uncertain")
        # 先点开始录音，播放失败后点击取消按钮。
        self.assertEqual([c.args for c in sender.click_screen.call_args_list], [(20, 30), (10, 10)])
        u.ShowWindow.assert_not_called()
        u.SetForegroundWindow.assert_not_called()

    def test_background_pre_record_error_reports_failed_instead_of_uncertain(self):
        go = {
            "Chat": "文件传输助手",
            "Background": True,
            "Pid": 123,
            "Foreground": 99,
            "Unhide": True,
        }
        Path(str(self.job) + ".go").write_text(json.dumps(go, ensure_ascii=False), encoding="utf-8")
        sender = Mock(hwnd=42, original_fg=99, watch=SimpleNamespace(changed=False))
        info = {
            "nodes": [SimpleNamespace() for _ in range(bg_media.bg.MIN_NODES)],
            "ctrl": SimpleNamespace(ProcessId=123),
            "edit": SimpleNamespace(Name="文件传输助手长按鼠标 语音输入"),
            "value": "",
        }

        @contextmanager
        def fake_session(hwnd, unhide=True):
            yield sender

        with (
            patch.object(voice_worker, "user32") as u,
            patch.object(voice_worker.time, "sleep"),
            patch.object(voice_media, "require_device", return_value="stub-device"),
            patch.object(voice_media, "load_key", return_value="fixture-key"),
            patch.object(voice_media, "synthesize", side_effect=self._synth),
            patch.object(bg_media, "session", side_effect=fake_session),
            patch.object(bg_media.bg, "read_ui", return_value=info),
            patch.object(bg_media, "button", return_value=(20, 30)),
            patch.object(bg_media, "check_window"),
            patch.object(bg_media, "record", side_effect=bg_media.PreRecordError("未能打开微信录音面板")),
        ):
            code = voice_worker.run(self.root, str(self.job))
        self.assertEqual(code, 2)
        outcome = json.loads(Path(str(self.job) + ".result").read_text(encoding="utf-8"))
        self.assertEqual(outcome["Status"], "failed")
        u.ShowWindow.assert_not_called()
        u.SetForegroundWindow.assert_not_called()


class VoiceMixinBackgroundTargetTest(unittest.TestCase):
    def _make_engine(self, *, background=True, enabled=True, fallback=True, unhide=True):
        import os
        import time
        return SimpleNamespace(
            ROOT=str(ROOT),
            os=os,
            time=time,
            log=Mock(),
            BACKGROUND_SEND=background,
            BG_SEND={"enabled": enabled, "fallback": fallback, "unhide": unhide},
            voice_reply=SimpleNamespace(deliver=Mock(return_value=True)),
        )

    def test_returns_background_dict_with_timing(self):
        fake = self._make_engine()
        mod = _load_voice_mixin(fake)
        sender = SimpleNamespace(original_fg=99)
        info = {"ctrl": SimpleNamespace(ProcessId=321)}

        @contextmanager
        def fake_session(hwnd, unhide):
            self.assertEqual((hwnd, unhide), (42, True))
            yield sender

        with (
            patch.object(bg_media.bg, "user32") as u,
            patch.object(bg_media.bg, "_running_wechat_version", return_value=(4, 2, 0)),
            patch.object(bg_media.bg, "configure"),
            patch.object(bg_media, "session", side_effect=fake_session),
            patch.object(bg_media, "navigate", return_value=info),
            patch.object(bg_media, "button", return_value=(20, 30)),
            patch.object(bg_media, "exact_chat", return_value="文件传输助手"),
        ):
            u.GetForegroundWindow.return_value = 99
            target = mod._background_target(42, ["文件传输助手"])
        self.assertEqual(target["Chat"], "文件传输助手")
        self.assertTrue(target["Background"])
        self.assertEqual(target["Pid"], 321)
        self.assertEqual(target["Foreground"], 99)
        self.assertTrue(target["Unhide"])
        self.assertIsInstance(target["Timing"], dict)

    def test_wechat_in_foreground_respects_fallback_flag(self):
        for fallback, expected in ((True, None), (False, "")):
            with self.subTest(fallback=fallback):
                fake = self._make_engine(fallback=fallback)
                mod = _load_voice_mixin(fake)
                with patch.object(bg_media.bg, "user32") as u:
                    u.GetForegroundWindow.return_value = 42
                    self.assertEqual(mod._background_target(42, ["文件传输助手"]), expected)

    def test_draft_conflict_never_falls_back_to_foreground(self):
        fake = self._make_engine(fallback=True)
        mod = _load_voice_mixin(fake)

        @contextmanager
        def fake_session(_hwnd, _unhide):
            yield SimpleNamespace(original_fg=99)

        with (
            patch.object(bg_media.bg, "user32") as u,
            patch.object(bg_media.bg, "_running_wechat_version", return_value=(4, 2, 0)),
            patch.object(bg_media.bg, "configure"),
            patch.object(bg_media, "session", side_effect=fake_session),
            patch.object(bg_media, "navigate", side_effect=ValueError("已有草稿")),
        ):
            u.GetForegroundWindow.return_value = 99
            self.assertEqual(mod._background_target(42, ["文件传输助手"]), "")

    def test_environment_failure_falls_back_only_when_allowed(self):
        for fallback, expected in ((True, None), (False, "")):
            with self.subTest(fallback=fallback):
                fake = self._make_engine(fallback=fallback)
                mod = _load_voice_mixin(fake)
                with (
                    patch.object(bg_media.bg, "user32") as u,
                    patch.object(bg_media.bg, "_running_wechat_version", return_value=(4, 2, 0)),
                    patch.object(bg_media.bg, "configure"),
                    patch.object(bg_media, "session", side_effect=ValueError("无法从托盘恢复")),
                ):
                    u.GetForegroundWindow.return_value = 99
                    self.assertEqual(mod._background_target(42, ["文件传输助手"]), expected)

    def test_send_voice_reply_calls_background_target_without_strict_and_skips_allow_fg(self):
        import threading
        import voice_evidence
        import voice_reply

        fake = self._make_engine(fallback=True)
        mod = _load_voice_mixin(fake)
        bot = mod.VoiceMixin()
        bot.group_is_alive = lambda _u: True
        bot.account_send_allowed = lambda *_a: True
        bot.send_policy_allows = lambda *_a: True
        bot.sticker_quarantine_allows = lambda *_a: True
        bot.aliases_for = lambda _u, w: [w]
        bot.ACCOUNT = {"hwnd": 42}
        bot.me = "self"
        bot.db = Mock()
        bot.send_lock = threading.Lock()
        bot.gui_lock = threading.Lock()

        bg_target = {"Chat": "文件传输助手", "Background": True, "Pid": 123, "Foreground": 99, "Unhide": True, "Timing": {}}
        allow_fg = Mock()
        with (
            patch.object(mod, "_background_target", return_value=bg_target) as target_fn,
            patch.object(voice_evidence, "snapshot", return_value=set()),
            patch.object(voice_evidence, "confirm", return_value=True),
        ):
            def fake_deliver(_root, _text, _hwnd, prepare, _log, **kwargs):
                got = prepare()
                self.assertEqual(got, bg_target)
                return True

            fake.voice_reply.deliver = fake_deliver
            self.assertTrue(bot.send_voice_reply("你好", "文件传输助手", "filehelper"))
        # 不应再硬编码 strict=True，改由 BG_SEND['fallback'] 决定是否回退。
        target_fn.assert_called_once_with(42, ["文件传输助手"])

        with tempfile.TemporaryDirectory() as root:
            data = Path(root, "data")
            data.mkdir()
            (data / "voice-send.json").write_text('{"Enabled":true}', encoding="utf-8")

            class Process:
                pid = 777
                done = False

                def __init__(self, args, **_kwargs):
                    self.path = args[-1]
                    Path(self.path + ".ready").write_text("ready", encoding="utf-8")

                def poll(self):
                    return 0 if self.done else None

                def wait(self, **_kwargs):
                    self.done = True
                    Path(self.path + ".result").write_text('{"Status":"sent_unconfirmed"}', encoding="utf-8")
                    return 0

            with patch.object(voice_reply.subprocess, "Popen", Process):
                self.assertTrue(
                    voice_reply.deliver(root, "你好", 42, lambda: bg_target, lambda *_a: None, allow_foreground=allow_fg)
                )
            allow_fg.assert_not_called()


if __name__ == "__main__":
    unittest.main()
