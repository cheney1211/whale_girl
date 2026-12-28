"""表情包与图片后台发送路径回归测试（纯 mock，不操作真实微信）。"""
from contextlib import contextmanager
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tests'))
sys.path.insert(0, str(ROOT / 'bridge'))

import bg_media
import sticker_transport as transport
from bridge_ast import init, load_function


class FakeDB:
    account = 'test-account'
    wxid = 'self-user'

    def __init__(self):
        self.contacts = [{'username': 'peer', 'nick_name': 'Peer', 'remark': ''}]
        self.baseline = [{'sort_seq': 10, 'type': '图片', 'sender_username': 'self-user'}]
        self.new = []

    def search_contact(self, key):
        return [row for row in self.contacts if any(key in str(v) for v in row.values())]

    def get_messages(self, username, limit):
        return self.baseline

    def get_new_messages(self, username, since_seq, limit):
        return self.new


class FakeDesktop:
    def __init__(self, in_foreground=False):
        self.in_foreground = in_foreground
        self.has_focus = False
        self.focus = Mock()
        self.input_value = ''

    def foreground(self, hwnd):
        return self.in_foreground and hwnd == 100

    def focused(self, control, hwnd):
        return self.has_focus

    def value(self, control):
        return getattr(control, '_value', self.input_value)

    def clipboard_matches(self, path):
        return False


def _make_send_sticker_env(root, path, *, fallback=True, background=True, enabled=True,
                           desktop=None, gui=None, db=None, aliases=None, resolve=None):
    desktop = desktop or FakeDesktop(in_foreground=False)
    db = db or FakeDB()
    env = dict(
        STICKER_TEST_ON=True,
        BACKGROUND_SEND=background,
        BG_SEND={'enabled': enabled, 'fallback': fallback, 'unhide': True},
        ACCOUNT_WANTED='',
        CONFIG_PATH='unused-fake-config',
        ROOT=str(root),
        os=os,
        db=db,
        time=SimpleNamespace(time=lambda: 1, sleep=lambda delay: None),
        send_lock=threading.Lock(),
        gui_lock=threading.Lock(),
        sticker_base='http://fake.invalid',
        sticker_headers={},
        sticker_result=transport.result,
        sticker_config_now=lambda: {'sticker': {'dir': str(root)}},
        sticker_gate=lambda generation, job_id='': True,
        sticker_quarantine_allows=lambda *a, **k: True,
        sticker_activity_allowed=lambda *a, **k: True,
        sticker_account_evidence_allowed=lambda: True,
        sticker_draft_quarantine={},
        send_policy_allows=lambda *a, **k: True,
        account_send_allowed=lambda *a: True,
        ACCOUNT={'verified': True, 'hwnd': 100, 'pid': 42},
        wechat_window_alive=lambda: True,
        WindowsDesktop=Mock(return_value=desktop),
        gui=gui,
        resolve_sticker_target=resolve or (lambda *a: ('peer', aliases if aliases is not None else frozenset({'peer', 'Peer'}))),
        sticker_alias_match=transport.alias_match,
        force_foreground=Mock(return_value=False),
        log_throttled=Mock(),
        _compat_mod=lambda: SimpleNamespace(pinned_window=lambda: 100),
        SEND_STATE={'active': False, 'start': 0},
        guarded_sticker_send=lambda *a, **k: transport.guarded_send(
            *a, **k, sleep=lambda _d: None, confirm_timeout=0, image_check=lambda *_: None),
    )
    init(env)
    load_function('send_sticker', env)
    return env


def _make_bg_info(chat='Peer', value='', edit_name=None):
    edit = SimpleNamespace(
        ControlTypeName='EditControl',
        AutomationId='root.chat_input_field',
        Name=edit_name if edit_name is not None else chat + '长按鼠标 语音输入',
    )
    btn = SimpleNamespace(
        ClassName='mmui::XButton',
        Name='发送文件',
        IsOffscreen=False,
        BoundingRectangle=SimpleNamespace(left=10, right=40, top=10, bottom=30),
    )
    return {
        'ctrl': SimpleNamespace(NativeWindowHandle=100, ProcessId=42),
        'nodes': [btn] + [SimpleNamespace(ClassName='', Name='', IsOffscreen=False) for _ in range(bg_media.bg.MIN_NODES)],
        'edit': edit,
        'value': value,
        'send_xy': (200, 300),
        'send_button': SimpleNamespace(IsEnabled=True),
    }


class StickerBackgroundTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = self.temp.name
        self.path = str(Path(self.root) / 'a.png')
        Path(self.path).write_bytes(b'mock-png')

    def test_background_send_succeeds_without_foreground_clipboard_or_get_uia(self):
        desktop = FakeDesktop(in_foreground=False)
        db = FakeDB()
        gui = SimpleNamespace(
            main_hwnd=100,
            use_window=Mock(return_value=True),
            _get_uia=Mock(side_effect=AssertionError('后台模式不得调用 _get_uia')),
            copy_files_to_clipboard=Mock(side_effect=AssertionError('后台模式不得写剪贴板')),
            _input=SimpleNamespace(key=Mock(side_effect=AssertionError('后台模式不得发按键'))),
        )
        env = _make_send_sticker_env(self.root, self.path, desktop=desktop, gui=gui, db=db)
        sender = SimpleNamespace(hwnd=100, original_fg=99, watch=SimpleNamespace(changed=False))
        bg_info = _make_bg_info('Peer', value='')

        @contextmanager
        def fake_session(hwnd, unhide=True):
            self.assertEqual((hwnd, unhide), (100, True))
            yield sender

        def fake_choose(s, p, verify):
            verify()
            bg_info['value'] = '\ufffc'
            desktop.input_value = '\ufffc'

        def fake_submit(s, chat):
            self.assertIs(s, sender)
            self.assertEqual(chat, 'Peer')
            db.new = [{'sort_seq': 11, 'type': '图片', 'sender_username': 'self-user'}]

        with patch.object(bg_media.bg, 'configure') as configure, \
                patch.object(bg_media.bg, '_running_wechat_version', return_value=(4, 2, 0)), \
                patch.object(bg_media, 'session', side_effect=fake_session), \
                patch.object(bg_media, 'navigate', return_value=bg_info) as navigate, \
                patch.object(bg_media, 'check_window'), \
                patch.object(bg_media.bg, 'read_ui', side_effect=lambda _h: bg_info), \
                patch.object(bg_media, 'choose_image', side_effect=fake_choose) as choose, \
                patch.object(bg_media, 'submit_image', side_effect=fake_submit) as submit, \
                patch('sticker_window.StickerWindow', side_effect=AssertionError('不得切到前台')):
            outcome = env['send_sticker'](self.path, 'Peer', 'peer', 'g1', 'job-1')

        self.assertEqual(outcome, {'status': 'confirmed', 'error': ''})
        configure.assert_called_once()
        navigate.assert_called_once()
        choose.assert_called_once()
        submit.assert_called_once()
        gui._get_uia.assert_not_called()
        gui.copy_files_to_clipboard.assert_not_called()
        env['force_foreground'].assert_not_called()
        self.assertEqual(env['sticker_draft_quarantine'], {})

    def test_below_42_strict_mode_fails_and_auto_mode_falls_back(self):
        # 严后台模式：微信 < 4.2 直接失败，绝不切前台
        env_strict = _make_send_sticker_env(self.root, self.path, fallback=False)
        with patch.object(bg_media.bg, 'configure'), \
                patch.object(bg_media.bg, '_running_wechat_version', return_value=(4, 1, 15)), \
                patch('sticker_window.StickerWindow', side_effect=AssertionError('严后台不得切前台')):
            outcome = env_strict['send_sticker'](self.path, 'Peer', 'peer', 'g1', 'job-1')
        self.assertEqual(outcome['status'], 'failed')
        self.assertIn('4.2', outcome['error'])

        # 自动模式：微信 < 4.2 回退前台
        env_auto = _make_send_sticker_env(self.root, self.path, fallback=True)
        env_auto['guarded_sticker_send'] = Mock(return_value=transport.result('confirmed'))
        desktop = env_auto['WindowsDesktop'].return_value
        env_auto['gui'] = SimpleNamespace(
            main_hwnd=100,
            use_window=Mock(return_value=True),
            _uia=SimpleNamespace(current_chat=lambda: 'Peer', open_chat=Mock(return_value=True)),
        )

        class FakeWindow:
            def __init__(self, *_a):
                self.reason = ''

            def prepare(self):
                desktop.in_foreground = True
                return True

            def valid(self):
                return True

            def restore(self):
                pass

        with patch.object(bg_media.bg, 'configure'), \
                patch.object(bg_media.bg, '_running_wechat_version', return_value=(4, 1, 15)), \
                patch('sticker_window.StickerWindow', FakeWindow):
            outcome = env_auto['send_sticker'](self.path, 'Peer', 'peer', 'g1', 'job-1')
        self.assertEqual(outcome['status'], 'confirmed')
        env_auto['guarded_sticker_send'].assert_called_once()

    def test_draft_and_target_mismatch_never_fall_back_to_foreground(self):
        for err_msg in ('已有草稿', '目标会话校验失败'):
            with self.subTest(err_msg=err_msg):
                env = _make_send_sticker_env(self.root, self.path, fallback=True)
                sender = SimpleNamespace(hwnd=100, original_fg=99, watch=SimpleNamespace(changed=False))

                @contextmanager
                def fake_session(hwnd, unhide=True):
                    yield sender

                with patch.object(bg_media.bg, 'configure'), \
                        patch.object(bg_media.bg, '_running_wechat_version', return_value=(4, 2, 0)), \
                        patch.object(bg_media, 'session', side_effect=fake_session), \
                        patch.object(bg_media, 'navigate', side_effect=ValueError(err_msg)), \
                        patch('sticker_window.StickerWindow', side_effect=AssertionError('不得回退前台')):
                    outcome = env['send_sticker'](self.path, 'Peer', 'peer', 'g1', 'job-1')
                self.assertEqual(outcome['status'], 'failed')
                self.assertIn(err_msg, outcome['error'])

    def test_pre_submit_picker_failure_does_not_quarantine_and_respects_fallback(self):
        for fallback, expected_fg in ((False, False), (True, True)):
            with self.subTest(fallback=fallback):
                desktop = FakeDesktop(in_foreground=False)
                gui = SimpleNamespace(
                    main_hwnd=100,
                    use_window=Mock(return_value=True),
                    _uia=SimpleNamespace(current_chat=lambda: 'Peer', open_chat=Mock(return_value=True)),
                )
                env = _make_send_sticker_env(self.root, self.path, fallback=fallback, desktop=desktop, gui=gui)
                sender = SimpleNamespace(hwnd=100, original_fg=99, watch=SimpleNamespace(changed=False))
                bg_info = _make_bg_info('Peer', value='')
                fg_called = []

                class FakeWindow:
                    def __init__(self, *_a):
                        self.reason = ''

                    def prepare(self):
                        fg_called.append(True)
                        desktop.in_foreground = True
                        return True

                    def valid(self):
                        return True

                    def restore(self):
                        pass

                orig_guarded = env['guarded_sticker_send']

                def guarded_switch(*a, **k):
                    if k.get('sender') is not None:
                        return orig_guarded(*a, **k)
                    return transport.result('confirmed')

                env['guarded_sticker_send'] = guarded_switch

                @contextmanager
                def fake_session(hwnd, unhide=True):
                    yield sender

                with patch.object(bg_media.bg, 'configure'), \
                        patch.object(bg_media.bg, '_running_wechat_version', return_value=(4, 2, 0)), \
                        patch.object(bg_media, 'session', side_effect=fake_session), \
                        patch.object(bg_media, 'navigate', return_value=bg_info), \
                        patch.object(bg_media, 'check_window'), \
                        patch.object(bg_media.bg, 'read_ui', side_effect=lambda _h: bg_info), \
                        patch.object(bg_media, 'choose_image', side_effect=bg_media.PreSubmitError('未检测到唯一文件选择窗口')), \
                        patch('sticker_window.StickerWindow', FakeWindow):
                    outcome = env['send_sticker'](self.path, 'Peer', 'peer', 'g1', 'job-1')

                self.assertEqual(env['sticker_draft_quarantine'], {})
                self.assertEqual(bool(fg_called), expected_fg)
                self.assertEqual(outcome['status'], 'confirmed' if expected_fg else 'failed')

    def test_post_submit_failure_quarantines_and_never_falls_back(self):
        desktop = FakeDesktop(in_foreground=False)
        env = _make_send_sticker_env(self.root, self.path, fallback=True, desktop=desktop)
        sender = SimpleNamespace(hwnd=100, original_fg=99, watch=SimpleNamespace(changed=False))
        bg_info = _make_bg_info('Peer', value='')

        @contextmanager
        def fake_session(hwnd, unhide=True):
            yield sender

        with patch.object(bg_media.bg, 'configure'), \
                patch.object(bg_media.bg, '_running_wechat_version', return_value=(4, 2, 0)), \
                patch.object(bg_media, 'session', side_effect=fake_session), \
                patch.object(bg_media, 'navigate', return_value=bg_info), \
                patch.object(bg_media, 'check_window'), \
                patch.object(bg_media.bg, 'read_ui', side_effect=lambda _h: bg_info), \
                patch.object(bg_media, 'choose_image', side_effect=RuntimeError('post-submit boom')), \
                patch('sticker_window.StickerWindow', side_effect=AssertionError('提交后不确定不得回退前台')):
            outcome = env['send_sticker'](self.path, 'Peer', 'peer', 'g1', 'job-1')

        self.assertEqual(outcome['status'], 'unconfirmed')
        self.assertIn('peer', env['sticker_draft_quarantine'])

    def test_ambiguous_display_name_is_excluded_from_bg_keys(self):
        # 模拟 resolve_target 已剔除重名显示名 'DupName'，只保留 {'peer', 'SafeAlias'}。
        env = _make_send_sticker_env(
            self.root,
            self.path,
            aliases=frozenset({'peer', 'SafeAlias'}),
            resolve=lambda *a: ('peer', frozenset({'peer', 'SafeAlias'})),
        )
        sender = SimpleNamespace(hwnd=100, original_fg=99, watch=SimpleNamespace(changed=False))
        captured = {}

        @contextmanager
        def fake_session(hwnd, unhide=True):
            yield sender

        def fake_navigate(s, keys):
            captured['keys'] = list(keys)
            return _make_bg_info('SafeAlias', value='')

        env['guarded_sticker_send'] = Mock(return_value=transport.result('confirmed'))

        with patch.object(bg_media.bg, 'configure'), \
                patch.object(bg_media.bg, '_running_wechat_version', return_value=(4, 2, 0)), \
                patch.object(bg_media, 'session', side_effect=fake_session), \
                patch.object(bg_media, 'navigate', side_effect=fake_navigate):
            outcome = env['send_sticker'](self.path, 'DupName', 'peer', 'g1', 'job-1')

        self.assertEqual(outcome['status'], 'confirmed')
        self.assertNotIn('DupName', captured['keys'])
        self.assertEqual(captured['keys'], ['SafeAlias', 'peer'])

    def test_guard_problem_reports_background_window_state_not_foreground(self):
        desktop = FakeDesktop(in_foreground=False)
        db = FakeDB()
        sender = SimpleNamespace(hwnd=100)
        control = SimpleNamespace(
            ControlTypeName='EditControl',
            AutomationId='root.chat_input_field',
            Name='Peer',
        )
        uia = SimpleNamespace(
            hwnd=100,
            _win=SimpleNamespace(NativeWindowHandle=100),
            current_chat=lambda: 'Peer',
            _chat_input=lambda: control,
        )
        gui = bg_media.BackgroundGUI(100)
        with patch.object(bg_media, 'check_window', side_effect=ValueError('窗口被激活')):
            outcome = transport.guarded_send(
                gui, uia, 100, frozenset({'Peer'}), self.path, self.root, db, 'peer',
                gate=lambda: True, account_valid=lambda: True, activity_allowed=lambda: True,
                desktop=desktop, image_check=lambda *_: None, sleep=lambda _d: None,
                confirm_timeout=0, sender=sender,
            )
        self.assertEqual(outcome['status'], 'failed')
        self.assertIn('background window changed', outcome['error'])
        self.assertNotIn('foreground window', outcome['error'])

    def test_transient_value_error_during_poll_recovers_and_confirms(self):
        desktop = FakeDesktop(in_foreground=False)
        db = FakeDB()
        sender = SimpleNamespace(hwnd=100)
        control = SimpleNamespace(
            ControlTypeName='EditControl',
            AutomationId='root.chat_input_field',
            Name='Peer',
        )
        uia = SimpleNamespace(
            hwnd=100,
            _win=SimpleNamespace(NativeWindowHandle=100),
            current_chat=lambda: 'Peer',
            _chat_input=lambda: control,
        )
        gui = bg_media.BackgroundGUI(100)
        reads = [0]

        def flaky_value(_ctrl):
            reads[0] += 1
            if reads[0] == 1:
                return ''  # 初始空框检查
            if reads[0] == 2:
                raise RuntimeError('transient COMError')
            return '\ufffc'

        desktop.value = flaky_value
        bg_info = _make_bg_info('Peer', value='')

        with patch.object(bg_media, 'check_window'), \
                patch.object(bg_media.bg, 'read_ui', return_value=bg_info), \
                patch.object(bg_media, 'choose_image', side_effect=lambda s, p, v: v()), \
                patch.object(bg_media, 'submit_image',
                             side_effect=lambda *_: setattr(db, 'new', [
                                 {'sort_seq': 11, 'type': '图片', 'sender_username': 'self-user'}])):
            outcome = transport.guarded_send(
                gui, uia, 100, frozenset({'Peer'}), self.path, self.root, db, 'peer',
                gate=lambda: True, account_valid=lambda: True, activity_allowed=lambda: True,
                desktop=desktop, image_check=lambda *_: None, sleep=lambda _d: None,
                confirm_timeout=0, sender=sender,
            )

        self.assertEqual(outcome, {'status': 'confirmed', 'error': ''})
        self.assertGreaterEqual(reads[0], 3)

    def test_submit_stage_exception_reports_stage_and_redacts_path(self):
        desktop = FakeDesktop(in_foreground=False)
        db = FakeDB()
        sender = SimpleNamespace(hwnd=100)
        control = SimpleNamespace(
            ControlTypeName='EditControl',
            AutomationId='root.chat_input_field',
            Name='Peer',
        )
        uia = SimpleNamespace(
            hwnd=100,
            _win=SimpleNamespace(NativeWindowHandle=100),
            current_chat=lambda: 'Peer',
            _chat_input=lambda: control,
        )
        gui = bg_media.BackgroundGUI(100)
        bg_info = _make_bg_info('Peer', value='')

        def choose(_s, _p, verify):
            verify()
            desktop.input_value = '\ufffc'

        with patch.object(bg_media, 'check_window'), \
                patch.object(bg_media.bg, 'read_ui', return_value=bg_info), \
                patch.object(bg_media, 'choose_image', side_effect=choose), \
                patch.object(bg_media, 'submit_image', side_effect=RuntimeError('failed on ' + self.path)):
            outcome = transport.guarded_send(
                gui, uia, 100, frozenset({'Peer'}), self.path, self.root, db, 'peer',
                gate=lambda: True, account_valid=lambda: True, activity_allowed=lambda: True,
                desktop=desktop, image_check=lambda *_: None, sleep=lambda _d: None,
                confirm_timeout=0, sender=sender,
            )

        self.assertEqual(outcome['status'], 'unconfirmed')
        self.assertIn('attachment action is uncertain', outcome['error'])
        self.assertIn('stage=submit_image', outcome['error'])
        self.assertIn('RuntimeError', outcome['error'])
        self.assertNotIn(self.path, outcome['error'])
        self.assertNotIn(os.path.basename(self.path), outcome['error'])

    def test_warmup_installs_quiet_uia_without_waking_in_background_mode(self):
        from contextlib import nullcontext
        calls = []

        class FakeUIA:
            def __init__(self, hwnd):
                self.hwnd = hwnd
                calls.append(('init', hwnd))

            def ensure_window(self, wake=True):
                calls.append(('ensure_window', wake))
                return True

        gui = SimpleNamespace(main_hwnd=100, _uia=None, _get_uia=Mock(side_effect=lambda: gui._uia))
        env = dict(
            BACKGROUND_SEND=True,
            selected_window_ready=Mock(return_value=True),
            gui_lock=nullcontext(),
            ensure_uia_ready=Mock(return_value={'ok': True, 'res': {'hwnd': 100}}),
            gui=gui,
            UIA_CACHE={'u': None},
            time=SimpleNamespace(sleep=Mock(), time=lambda: 123.0),
            install_quiet_uia=Mock(side_effect=lambda eng: calls.append(('install_quiet_uia', eng.hwnd))),
            uia_driver_ready=Mock(return_value=True),
            pick_account_window=Mock(return_value=False),
            ACCOUNT={'hwnd': 100, 'why': ''},
            log=Mock(),
            safe_name=Mock(return_value='wx'),
            explain_uia_failure=Mock(),
        )
        init(env)
        load_function('warmup', env)
        fake_mod = SimpleNamespace(WeChatUIA=FakeUIA)
        with patch.dict(sys.modules, {'wechatauto.uia_driver': fake_mod}):
            env['warmup']()

        self.assertEqual(calls, [('init', 100), ('install_quiet_uia', 100), ('ensure_window', False)])
        self.assertIsNotNone(gui._uia)
        self.assertTrue(gui._uia_tried)
        self.assertEqual(gui._uia_check_ts, 123.0)
        gui._get_uia.assert_called_once()


if __name__ == '__main__':
    unittest.main(verbosity=2)
