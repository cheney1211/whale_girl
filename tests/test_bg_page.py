"""后台通道的页面归位：停在通讯录/收藏/发现/朋友圈时也要能点回聊天页。"""
import sys
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'bridge'))
import bg_sender  # noqa: E402


def _tab(name, left=10, top=100):
    return SimpleNamespace(
        Name=name,
        ClassName='mmui::XTabBarItem',
        BoundingRectangle=SimpleNamespace(left=left, top=top, right=left + 40, bottom=top + 40),
    )


def _info(**kw):
    base = {'rows': [], 'edit': None, 'tabs': [], 'chat': None}
    base.update(kw)
    return base


class ChatTabTest(unittest.TestCase):
    def test_search_excludes_history_network_and_duplicate_names(self):
        def row(cls, name='群A'):
            return SimpleNamespace(ClassName='mmui::'+cls, Name=name, IsOffscreen=False)
        hit = row('SearchContentCellView')
        noise = [row('SearchMessageCellView'), row('XTableCell'), row('SearchContentCellView','群A2')]
        self.assertIs(bg_sender._search_hit(noise+[hit], '群A'), hit)
        self.assertIsNone(bg_sender._search_hit([hit, row('SearchContentCellView')], '群A'))
        assistant = row('XTableCell', '文件传输助手')
        self.assertIsNone(bg_sender._search_hit([assistant], assistant.Name))
        self.assertIs(bg_sender._search_hit([row('XTableCell','功能'), assistant], assistant.Name), assistant)

    def test_minimized_restored_on_failure_but_not_during_user_takeover(self):
        for foreground, expected in [(12, 1), (42, 0)]:
            with patch.object(bg_sender, 'user32') as api:
                api.IsIconic.side_effect = [True, False]
                api.GetForegroundWindow.side_effect = [12, foreground, foreground, foreground, foreground]
                with self.assertRaises(ValueError), bg_sender._restore_minimized(42):
                    raise ValueError()
                self.assertEqual(api.ShowWindow.call_count, expected)

    def test_bridge_activation_restores_original_foreground(self):
        with patch.object(bg_sender, 'user32') as api, \
                patch.object(bg_sender, '_last_input_tick', return_value=10):
            api.IsIconic.return_value = False
            api.IsWindowVisible.return_value = True
            api.GetForegroundWindow.side_effect = [12, 42, 42, 42, 42]
            api.IsWindow.return_value = True
            with bg_sender._restore_minimized(42) as watch:
                watch.started_input = 10
                watch.changed = True
            api.SetForegroundWindow.assert_called_once_with(12)

    def test_failed_bridge_operation_returns_to_chat_without_stealing_other_app_focus(self):
        clicks = []
        chat = _tab('微信')
        before = _info(tabs=[('微信', chat)])
        after = _info(rows=[('Peer', object())], tabs=[('微信', chat)])
        sender = SimpleNamespace(hwnd=42, click_screen=lambda x, y: clicks.append((x, y)))
        with patch.object(bg_sender, '_foreground_hwnd', return_value=99), \
                patch.object(bg_sender, '_last_input_tick', return_value=10), \
                patch.object(bg_sender, 'WeChatSender', return_value=sender), \
                patch.object(bg_sender.user32, 'IsWindow', return_value=True), \
                patch.object(bg_sender.user32, 'IsIconic', return_value=False), \
                patch.object(bg_sender.user32, 'IsWindowVisible', return_value=True), \
                patch.object(bg_sender.user32, 'SetForegroundWindow') as restore_foreground, \
                patch.object(bg_sender, 'read_ui', side_effect=[before, after]), \
                patch.object(bg_sender.time, 'sleep'):
            with self.assertRaises(ValueError), bg_sender._restore_minimized(42, recover_chat_page=True) as watch:
                watch.started_input = 10
                watch.changed = True
                raise ValueError()
        self.assertEqual(clicks, [(30, 120)])
        restore_foreground.assert_not_called()

    def test_user_input_after_activation_does_not_restore_old_foreground(self):
        with patch.object(bg_sender, 'user32') as api, \
                patch.object(bg_sender, '_last_input_tick', return_value=11):
            api.IsIconic.return_value = False
            api.IsWindowVisible.return_value = True
            api.GetForegroundWindow.side_effect = [12, 42, 99]
            with bg_sender._restore_minimized(42) as watch:
                watch.started_input = 10
                watch.changed = True
            api.SetForegroundWindow.assert_not_called()

    def test_user_takeover_schedules_restore_after_the_operation_stops(self):
        foreground = {'hwnd': 42}
        with patch.object(bg_sender, '_foreground_hwnd', side_effect=lambda: foreground['hwnd']), \
                patch.object(bg_sender, '_last_input_tick', return_value=11), \
                patch.object(bg_sender, '_schedule_deferred_chat_restore') as schedule, \
                patch.object(bg_sender.user32, 'IsIconic', return_value=False), \
                patch.object(bg_sender.user32, 'IsWindowVisible', return_value=True):
            with bg_sender._restore_minimized(42) as watch:
                watch.started_input = 10
                watch.changed = True
                self.assertTrue(watch.user_takeover)
                foreground['hwnd'] = 99
        schedule.assert_called_once_with(42)

    def test_restore_minimized_handles_empty_desktop_and_shell_focus_transitions(self):
        # 1. before=0，退出时 fg=0，零接管 -> SW_MINIMIZE
        with patch.object(bg_sender, 'user32') as api, \
                patch.object(bg_sender, '_last_input_tick', return_value=10):
            api.IsIconic.side_effect = [True, False]
            api.IsWindowVisible.return_value = True
            api.GetForegroundWindow.side_effect = [0, 0, 0]
            with bg_sender._restore_minimized(42) as watch:
                watch.started_input = 10
            api.ShowWindow.assert_called_once_with(42, 6)
            api.ShowWindowAsync.assert_not_called()

        # 2. before=12，退出时焦点切到另一个桌面壳窗口 13 -> SW_MINIMIZE
        with patch.object(bg_sender, 'user32') as api, \
                patch.object(bg_sender, '_last_input_tick', return_value=10):
            api.IsIconic.side_effect = [True, False]
            api.IsWindowVisible.return_value = True
            api.GetForegroundWindow.side_effect = [12, 13, 13]
            with bg_sender._restore_minimized(42) as watch:
                watch.started_input = 10
            api.ShowWindow.assert_called_once_with(42, 6)
            api.ShowWindowAsync.assert_not_called()

        # 3. before=0，退出时微信被动在前台且 changed=False（未满 debounce），零输入 -> ShowWindowAsync(42, 6)
        with patch.object(bg_sender, 'user32') as api, \
                patch.object(bg_sender, '_last_input_tick', return_value=10):
            api.IsIconic.side_effect = [True, False]
            api.IsWindowVisible.return_value = True
            api.GetForegroundWindow.side_effect = [0, 42, 42]
            with bg_sender._restore_minimized(42) as watch:
                watch.started_input = 10
                watch.user_input = False
                watch.changed = False
            api.ShowWindowAsync.assert_called_once_with(42, 6)
            api.ShowWindow.assert_not_called()

        # 4. 同一场景若用户已接管 -> 不收走微信窗口
        with patch.object(bg_sender, 'user32') as api, \
                patch.object(bg_sender, '_last_input_tick', return_value=11), \
                patch.object(bg_sender, '_schedule_deferred_chat_restore'):
            api.IsIconic.side_effect = [True, False]
            api.IsWindowVisible.return_value = True
            api.GetForegroundWindow.side_effect = [0, 42, 42]
            with bg_sender._restore_minimized(42) as watch:
                watch.started_input = 10
                watch.user_input = True
            api.ShowWindow.assert_not_called()
            api.ShowWindowAsync.assert_not_called()

    def test_foreground_watch_ignores_pointer_only_move_but_catches_click_and_key(self):
        watch = bg_sender._ForegroundWatch(42)
        watch.started_input = 10
        watch.last_input = 10
        watch._last_cursor = (100, 100)
        watch.ignore_pointer_only = True

        # 仅移动鼠标且没有任何按键按下：user_input 保持 True（不破旧语义），但 active_* 仍为 False
        with patch.object(bg_sender, '_foreground_hwnd', return_value=42), \
                patch.object(bg_sender, '_last_input_tick', return_value=11), \
                patch.object(bg_sender, '_cursor_pos', return_value=(120, 130)), \
                patch.object(bg_sender, '_any_input_key_down', return_value=False):
            self.assertTrue(watch.active_user_takeover is False)
            self.assertTrue(watch.user_input)
            self.assertFalse(watch.active_input)

        # 光标不动但输入时间戳推进（例如按键或滚轮）：立刻锁存 active_input / active_user_takeover
        with patch.object(bg_sender, '_foreground_hwnd', return_value=42), \
                patch.object(bg_sender, '_last_input_tick', return_value=12), \
                patch.object(bg_sender, '_cursor_pos', return_value=(120, 130)), \
                patch.object(bg_sender, '_any_input_key_down', return_value=False):
            self.assertTrue(watch.active_user_takeover)
            self.assertTrue(watch.active_input)

        # 鼠标按键正按住（即便时间戳未变）：也会锁存接管
        click_watch = bg_sender._ForegroundWatch(42)
        click_watch.started_input = 10
        click_watch.last_input = 10
        click_watch._last_cursor = (100, 100)
        click_watch.ignore_pointer_only = True
        with patch.object(bg_sender, '_foreground_hwnd', return_value=42), \
                patch.object(bg_sender, '_last_input_tick', return_value=10), \
                patch.object(bg_sender, '_cursor_pos', return_value=(100, 100)), \
                patch.object(bg_sender, '_any_input_key_down', return_value=True):
            self.assertTrue(click_watch.active_user_takeover)
            self.assertTrue(click_watch.active_input)

        # _restore_minimized：ignore_pointer_only=True 且仅晃鼠标时仍恢复最小化
        with patch.object(bg_sender, 'user32') as api, \
                patch.object(bg_sender, '_last_input_tick', return_value=11), \
                patch.object(bg_sender, '_cursor_pos', return_value=(130, 140)), \
                patch.object(bg_sender, '_any_input_key_down', return_value=False):
            api.IsIconic.side_effect = [True, False]
            api.IsWindowVisible.return_value = True
            api.GetForegroundWindow.side_effect = [0, 42, 42]
            with bg_sender._restore_minimized(42) as w:
                w.ignore_pointer_only = True
                w.started_input = 10
                w.last_input = 10
                w._last_cursor = (100, 100)
            api.ShowWindowAsync.assert_called_once_with(42, 6)
            api.ShowWindow.assert_not_called()

        # 一旦发生真实按键/点击则不再收走微信窗口
        with patch.object(bg_sender, 'user32') as api, \
                patch.object(bg_sender, '_last_input_tick', return_value=11), \
                patch.object(bg_sender, '_cursor_pos', return_value=(100, 100)), \
                patch.object(bg_sender, '_any_input_key_down', return_value=True), \
                patch.object(bg_sender, '_schedule_deferred_chat_restore'):
            api.IsIconic.side_effect = [True, False]
            api.IsWindowVisible.return_value = True
            api.GetForegroundWindow.side_effect = [0, 42, 42]
            with bg_sender._restore_minimized(42) as w:
                w.ignore_pointer_only = True
                w.started_input = 10
                w.last_input = 10
                w._last_cursor = (100, 100)
            api.ShowWindow.assert_not_called()
            api.ShowWindowAsync.assert_not_called()

    def test_idle_restore_returns_to_chat_in_background_after_user_leaves(self):
        clicks = []
        chat = _tab('微信')
        before = _info(tabs=[('微信', chat)])
        after = _info(rows=[('Peer', object())], tabs=[('微信', chat)])
        sender = SimpleNamespace(hwnd=42, click_screen=lambda x, y: clicks.append((x, y)))
        with patch.object(bg_sender, '_foreground_hwnd', return_value=99), \
                patch.object(bg_sender, '_last_input_tick', return_value=10), \
                patch.object(bg_sender, '_WriteGuard', return_value=nullcontext()), \
                patch.object(bg_sender, 'WeChatSender', return_value=sender), \
                patch.object(bg_sender.user32, 'IsWindow', return_value=True), \
                patch.object(bg_sender.user32, 'IsIconic', return_value=False), \
                patch.object(bg_sender.user32, 'IsWindowVisible', return_value=True), \
                patch.object(bg_sender, 'read_ui', side_effect=[before, after]), \
                patch.object(bg_sender.time, 'sleep'):
            self.assertTrue(bg_sender._restore_chat_page_when_idle(42, 10))
        self.assertEqual(clicks, [(30, 120)])

    def test_picks_wechat_tab_not_first(self):
        chat = _tab('微信')
        other = _tab('通讯录', left=100)
        self.assertIs(bg_sender._chat_tab_target(_info(tabs=[('通讯录', other), ('微信', chat)])), chat)

    def test_falls_back_to_first_tab(self):
        first = _tab('通讯录')
        self.assertIs(bg_sender._chat_tab_target(_info(tabs=[('通讯录', first)])), first)

    def test_no_tabs(self):
        self.assertIsNone(bg_sender._chat_tab_target(_info()))


class EnsureChatPageTest(unittest.TestCase):
    def setUp(self):
        self.clicked = []
        self.sender = SimpleNamespace(
            hwnd=1,
            click_screen=lambda x, y: self.clicked.append((x, y)),
        )

    def test_clicks_chat_tab_then_reads_session_list(self):
        chat = _tab('微信')
        before = _info(tabs=[('微信', chat)])
        after = _info(rows=[('Peer', object())], tabs=[('微信', chat)])
        with patch.object(bg_sender, 'read_ui', side_effect=[after]), \
                patch.object(bg_sender.time, 'sleep'):
            out = bg_sender._ensure_chat_page(self.sender, before, timeout=0)
        self.assertEqual(self.clicked, [(30, 120)])
        self.assertEqual(out['rows'][0][0], 'Peer')

    def test_no_tab_does_not_click(self):
        with patch.object(bg_sender, 'read_ui') as read:
            out = bg_sender._ensure_chat_page(self.sender, _info(), timeout=0)
        self.assertEqual(out['rows'], [])
        self.assertEqual(self.clicked, [])
        read.assert_not_called()

    def test_already_on_chat_page_does_not_click(self):
        info = _info(rows=[('Peer', object())], tabs=[('微信', _tab('微信'))])
        with patch.object(bg_sender, 'read_ui') as read:
            out = bg_sender._ensure_chat_page(self.sender, info)
        self.assertIs(out, info)
        self.assertEqual(self.clicked, [])
        read.assert_not_called()

    def test_force_exits_open_chat_to_reveal_list(self):
        chat = _tab('微信')
        before = _info(edit=object(), chat='Other', tabs=[('微信', chat)])
        after = _info(rows=[('Peer', object())], tabs=[('微信', chat)])
        with patch.object(bg_sender, 'read_ui', side_effect=[after]), \
                patch.object(bg_sender.time, 'sleep'):
            out = bg_sender._ensure_chat_page(self.sender, before, timeout=0, force=True)
        self.assertEqual(self.clicked, [(30, 120)])
        self.assertEqual(out['rows'][0][0], 'Peer')


class ForegroundRecoveryTest(unittest.TestCase):
    def test_recovers_chat_page_in_background_without_changing_foreground(self):
        state = {'foreground': 99, 'input_tick': 10, 'clicks': []}
        chat = _tab('微信')
        sender = SimpleNamespace(hwnd=1, click_screen=lambda x, y: state['clicks'].append((x, y)))
        watch = SimpleNamespace(changed=True, user_takeover=False, started_input=10)
        after = _info(rows=[('Peer', object())], tabs=[('微信', chat)])
        with patch.object(bg_sender, '_foreground_hwnd', side_effect=lambda: state['foreground']), \
                patch.object(bg_sender, '_last_input_tick', side_effect=lambda: state['input_tick']), \
                patch.object(bg_sender.user32, 'IsWindow', return_value=True), \
                patch.object(bg_sender.user32, 'IsWindowVisible', return_value=True), \
                patch.object(bg_sender.user32, 'IsIconic', return_value=False), \
                patch.object(bg_sender, 'read_ui', return_value=after), \
                patch.object(bg_sender.time, 'sleep'):
            recovered = bg_sender._recover_chat_page_after_activation(
                sender, _info(tabs=[('微信', chat)]), watch)
        self.assertEqual(state['clicks'], [(30, 120)])
        self.assertEqual(state['foreground'], 99)
        self.assertEqual(recovered['rows'][0][0], 'Peer')

    def test_user_input_during_activation_skips_page_recovery(self):
        clicks = []
        sender = SimpleNamespace(hwnd=1, click_screen=lambda x, y: clicks.append((x, y)))
        watch = SimpleNamespace(changed=True, user_takeover=True, started_input=10)
        info = _info(tabs=[('微信', _tab('微信'))])
        with patch.object(bg_sender, '_last_input_tick', return_value=11), \
                patch.object(bg_sender.user32, 'IsWindow') as is_window:
            recovered = bg_sender._recover_chat_page_after_activation(sender, info, watch)
        self.assertIs(recovered, info)
        self.assertEqual(clicks, [])
        is_window.assert_not_called()

    def test_user_input_just_before_navigation_cancels_background_click(self):
        ticks = iter((10, 11))
        clicks = []
        sender = SimpleNamespace(hwnd=1, click_screen=lambda x, y: clicks.append((x, y)))
        class Watch:
            changed = True
            started_input = 10

            @property
            def user_takeover(self):
                return next(ticks) != self.started_input

        watch = Watch()
        info = _info(tabs=[('微信', _tab('微信'))])
        after = _info(rows=[('Peer', object())])
        with patch.object(bg_sender, '_last_input_tick', side_effect=lambda: next(ticks)), \
                patch.object(bg_sender.user32, 'IsWindow', return_value=True), \
                patch.object(bg_sender.user32, 'IsWindowVisible', return_value=True), \
                patch.object(bg_sender.user32, 'IsIconic', return_value=False), \
                patch.object(bg_sender, 'read_ui', return_value=after), \
                patch.object(bg_sender.time, 'sleep'):
            bg_sender._recover_chat_page_after_activation(sender, info, watch)
        self.assertEqual(clicks, [])

    def test_foreground_watch_distinguishes_bridge_activation_from_user_input(self):
        watch = bg_sender._ForegroundWatch(42)
        watch.started_input = 10
        watch.changed = True
        with patch.object(bg_sender, '_foreground_hwnd', return_value=42), \
                patch.object(bg_sender, '_last_input_tick', return_value=10):
            self.assertFalse(watch.user_takeover)
        with patch.object(bg_sender, '_foreground_hwnd', return_value=42), \
                patch.object(bg_sender, '_last_input_tick', return_value=11):
            self.assertTrue(watch.user_takeover)

    def test_open_chat_retries_click_when_first_row_click_is_swallowed(self):
        clicks = []
        row = SimpleNamespace(BoundingRectangle=SimpleNamespace(left=0, top=0, right=200, bottom=40))
        pending = {'nodes': [object()] * 30, 'chat': '其他会话', 'rows': [('文件传输助手', row)], 'tabs': []}
        switched = {'nodes': [object()] * 30, 'chat': '文件传输助手', 'rows': [('文件传输助手', row)], 'tabs': []}
        sender = SimpleNamespace(hwnd=42, click_screen=lambda x, y: clicks.append((x, y)))
        clock = [0.0]

        def advance(delay):
            clock[0] += max(0.5, delay)

        with patch.object(bg_sender, '_wait_mouse_idle') as wait_idle, \
                patch.object(bg_sender, '_foreground_hwnd', return_value=99), \
                patch.object(bg_sender.user32, 'IsIconic', return_value=False), \
                patch.object(bg_sender, 'read_ui', side_effect=[pending, pending, pending, switched]), \
                patch.object(bg_sender.time, 'monotonic', side_effect=lambda: clock[0]), \
                patch.object(bg_sender.time, 'sleep', side_effect=advance):
            self.assertTrue(bg_sender.open_chat(sender, ['文件传输助手'], timeout=5.0))
        self.assertEqual(clicks, [(100, 20), (100, 20)])
        self.assertEqual(wait_idle.call_count, 2)

    def test_search_chat_tolerates_non_wechat_foreground_switch(self):
        import types
        clicks = []
        search_box = SimpleNamespace(
            ClassName='mmui::XValidatorTextEdit',
            Name='搜索',
            IsOffscreen=False,
            HasKeyboardFocus=True,
            BoundingRectangle=SimpleNamespace(left=10, top=10, right=110, bottom=40),
            GetValuePattern=lambda: box_val,
        )
        box_val = SimpleNamespace(Value='')
        popup_root = SimpleNamespace(ClassName='mmui::SearchContentPopover')
        hit = SimpleNamespace(
            ClassName='mmui::SearchContentCellView',
            Name='Target',
            IsOffscreen=False,
            BoundingRectangle=SimpleNamespace(left=20, top=50, right=180, bottom=80),
        )
        popup_open = [False]
        fg = [11]

        def fake_post(msg, wp, lp):
            if msg == bg_sender.WM_CHAR:
                box_val.Value += chr(wp)

        sender = SimpleNamespace(
            hwnd=42,
            _post=fake_post,
            end_input=lambda: None,
            click_screen=lambda x, y: (clicks.append(('main', x, y)), popup_open.__setitem__(0, True)),
        )
        info = {'nodes': [search_box], 'value': '', 'ctrl': SimpleNamespace(ProcessId=99)}
        search_box.HasKeyboardFocus = False
        orig_click = sender.click_screen

        def open_popup(x, y):
            search_box.HasKeyboardFocus = True
            fg[0] = 22  # 切换到另一个非微信窗口
            orig_click(x, y)

        sender.click_screen = open_popup
        gui = types.ModuleType('win32gui')
        gui.IsWindowVisible = lambda _h: True
        gui.GetClassName = lambda _h: 'Qt51514QWindowToolSaveBits'
        gui.EnumWindows = lambda cb, _extra: cb(777, None) if popup_open[0] else None
        process = types.ModuleType('win32process')
        process.GetWindowThreadProcessId = lambda _h: (1, 99)
        fake_popup_sender = SimpleNamespace(click_screen=lambda x, y: clicks.append(('popup', x, y)))
        op = SimpleNamespace(can_continue=lambda: True)

        with patch.dict(sys.modules, {'win32gui': gui, 'win32process': process}), \
                patch.object(bg_sender.user32, 'GetForegroundWindow', side_effect=lambda: fg[0]), \
                patch.object(bg_sender.user32, 'IsIconic', return_value=False), \
                patch.object(bg_sender.user32, 'IsWindowVisible', return_value=True), \
                patch.object(bg_sender, '_running_wechat_version', return_value=(4, 2, 0)), \
                patch.object(bg_sender, '_uia', return_value=SimpleNamespace(ControlFromHandle=lambda _h: popup_root)), \
                patch.object(bg_sender, '_descendants', return_value=[hit]), \
                patch.object(bg_sender, '_wait_mouse_idle'), \
                patch.object(bg_sender, 'WeChatSender', return_value=fake_popup_sender), \
                patch.object(bg_sender.time, 'sleep'):
            self.assertTrue(bg_sender._search_chat(sender, info, 'Target', op, timeout=2.0))
        self.assertEqual(clicks, [('main', 60, 25), ('popup', 100, 65)])

    def test_search_chat_treats_newline_as_blank_and_rejects_draft_or_none(self):
        import types
        search_box = SimpleNamespace(
            ClassName='mmui::XValidatorTextEdit',
            Name='搜索',
            IsOffscreen=False,
            HasKeyboardFocus=False,
            BoundingRectangle=SimpleNamespace(left=10, top=10, right=110, bottom=40),
            GetValuePattern=lambda: box_val,
        )
        box_val = SimpleNamespace(Value='')
        popup_root = SimpleNamespace(ClassName='mmui::SearchContentPopover')
        hit = SimpleNamespace(
            ClassName='mmui::SearchContentCellView',
            Name='Target',
            IsOffscreen=False,
            BoundingRectangle=SimpleNamespace(left=20, top=50, right=180, bottom=80),
        )
        gui = types.ModuleType('win32gui')
        gui.IsWindowVisible = lambda _h: True
        gui.GetClassName = lambda _h: 'Qt51514QWindowToolSaveBits'
        process = types.ModuleType('win32process')
        process.GetWindowThreadProcessId = lambda _h: (1, 99)
        op = SimpleNamespace(can_continue=lambda: True)

        for value, expected in (('\n', True), ('草稿', False), (None, False)):
            with self.subTest(value=value):
                popup_open = [False]
                box_val.Value = ''
                search_box.HasKeyboardFocus = False
                gui.EnumWindows = lambda cb, _extra: cb(777, None) if popup_open[0] else None

                def fake_post(msg, wp, _lp):
                    if msg == bg_sender.WM_CHAR:
                        box_val.Value += chr(wp)

                def fake_click(_x, _y):
                    search_box.HasKeyboardFocus = True
                    popup_open[0] = True

                sender = SimpleNamespace(hwnd=42, _post=fake_post, end_input=lambda: None, click_screen=fake_click)
                info = {'nodes': [search_box], 'value': value, 'ctrl': SimpleNamespace(ProcessId=99)}
                with patch.dict(sys.modules, {'win32gui': gui, 'win32process': process}), \
                        patch.object(bg_sender.user32, 'GetForegroundWindow', return_value=11), \
                        patch.object(bg_sender.user32, 'IsIconic', return_value=False), \
                        patch.object(bg_sender.user32, 'IsWindowVisible', return_value=True), \
                        patch.object(bg_sender, '_running_wechat_version', return_value=(4, 2, 0)), \
                        patch.object(bg_sender, '_uia', return_value=SimpleNamespace(ControlFromHandle=lambda _h: popup_root)), \
                        patch.object(bg_sender, '_descendants', return_value=[hit]), \
                        patch.object(bg_sender, '_wait_mouse_idle'), \
                        patch.object(bg_sender, 'WeChatSender', return_value=SimpleNamespace(click_screen=lambda *_a: None)), \
                        patch.object(bg_sender.time, 'sleep'):
                    self.assertEqual(bg_sender._search_chat(sender, info, 'Target', op, timeout=2.0), expected)

    def test_passive_reveal_after_dismissing_previous_foreground_does_not_trigger_takeover(self):
        watch = bg_sender._ForegroundWatch(42)
        watch.ignore_pointer_only = True
        watch.started_input = 10
        watch.last_input = 10
        watch._last_cursor = (100, 100)
        watch._last_fg = 99
        watch._was_foreground = False

        # 前一个非微信窗口被最小化导致微信被动露到前台：切窗瞬间的鼠标抬起时间戳变化不视作接管
        with patch.object(bg_sender, '_foreground_hwnd', return_value=42), \
                patch.object(bg_sender, '_last_input_tick', return_value=11), \
                patch.object(bg_sender, '_cursor_pos', return_value=(100, 100)), \
                patch.object(bg_sender, '_any_input_key_down', return_value=False), \
                patch.object(bg_sender.user32, 'IsWindow', return_value=True), \
                patch.object(bg_sender.user32, 'IsWindowVisible', return_value=True), \
                patch.object(bg_sender.user32, 'IsIconic', side_effect=lambda h: h == 99):
            self.assertFalse(watch.active_user_takeover)

        # 微信已到前台后纯鼠标移动仍不算接管
        with patch.object(bg_sender, '_foreground_hwnd', return_value=42), \
                patch.object(bg_sender, '_last_input_tick', return_value=12), \
                patch.object(bg_sender, '_cursor_pos', return_value=(130, 140)), \
                patch.object(bg_sender, '_any_input_key_down', return_value=False):
            self.assertFalse(watch.active_user_takeover)

        # 微信已在前台后出现真实按键/点击输入，立即锁存接管
        with patch.object(bg_sender, '_foreground_hwnd', return_value=42), \
                patch.object(bg_sender, '_last_input_tick', return_value=13), \
                patch.object(bg_sender, '_cursor_pos', return_value=(130, 140)), \
                patch.object(bg_sender, '_any_input_key_down', return_value=False):
            self.assertTrue(watch.active_user_takeover)

    def test_clicking_wechat_while_previous_foreground_still_visible_triggers_takeover(self):
        watch = bg_sender._ForegroundWatch(42)
        watch.ignore_pointer_only = True
        watch.started_input = 10
        watch.last_input = 10
        watch._last_cursor = (100, 100)
        watch._last_fg = 99
        watch._was_foreground = False

        # 前一个非微信窗口仍正常可见未最小化，用户切到微信并输入应立即锁存接管
        with patch.object(bg_sender, '_foreground_hwnd', return_value=42), \
                patch.object(bg_sender, '_last_input_tick', return_value=11), \
                patch.object(bg_sender, '_cursor_pos', return_value=(100, 100)), \
                patch.object(bg_sender, '_any_input_key_down', return_value=False), \
                patch.object(bg_sender.user32, 'IsWindow', return_value=True), \
                patch.object(bg_sender.user32, 'IsWindowVisible', return_value=True), \
                patch.object(bg_sender.user32, 'IsIconic', return_value=False):
            self.assertTrue(watch.active_user_takeover)

    def test_restore_minimized_skips_reactivating_dismissed_previous_foreground(self):
        with patch.object(bg_sender, 'user32') as api, \
                patch.object(bg_sender, '_last_input_tick', return_value=10):
            api.IsIconic.side_effect = lambda h: h == 12
            api.IsWindowVisible.return_value = True
            api.IsWindow.return_value = True
            api.GetForegroundWindow.side_effect = [12, 42, 42]
            with bg_sender._restore_minimized(42) as watch:
                watch.started_input = 10
                watch.changed = True
            api.SetForegroundWindow.assert_not_called()

if __name__ == '__main__':
    unittest.main()
