import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace as Node
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'bridge'))
import bg_media as media


class BackgroundMedia(unittest.TestCase):
    def test_timing_overrides_apply_and_removed_values_return_to_defaults(self):
        defaults = dict(media.bg.TIMING)
        try:
            media.bg.configure({'timing': {'clickSettle': 0.25, 'unhide': 0.7}})
            self.assertEqual(media.bg.TIMING['clickSettle'], 0.25)
            self.assertEqual(media.bg.TIMING['unhide'], 0.7)
            media.bg.configure({'timing': {'clickSettle': 0.3}})
            self.assertEqual(media.bg.TIMING['clickSettle'], 0.3)
            self.assertEqual(media.bg.TIMING['unhide'], media.bg.DEFAULT_TIMING['unhide'])
        finally:
            media.bg.TIMING = defaults

    def test_ambiguous_tray_does_not_invoke(self):
        icons = [Node(Name=' 微信 ', AutomationId='NotifyItemIcon', IsOffscreen=False) for _ in range(2)]
        with self.assertRaises(ValueError):
            media.tray_icon(icons)
        self.assertIs(media.tray_icon(icons[:1]), icons[0])

    def test_taskbar_button_requires_one_wechat_window(self):
        wechat = Node(ClassName='Taskbar.TaskListButtonAutomationPeer',
                      AutomationId='Appid:wechat', Name='微信 - 1 个窗口', IsOffscreen=False)
        other = Node(ClassName='Taskbar.TaskListButtonAutomationPeer',
                     AutomationId='Appid:other', Name='QQ - 1 个窗口', IsOffscreen=False)
        self.assertIs(media.taskbar_button([other, wechat]), wechat)
        with self.assertRaises(ValueError):
            media.taskbar_button([wechat, wechat])
        with self.assertRaises(ValueError):
            media.taskbar_button([Node(ClassName=wechat.ClassName, AutomationId=wechat.AutomationId,
                                       Name='微信 - 2 个窗口', IsOffscreen=False)])

    def test_tray_wake_minimizes_and_only_requires_wechat_to_leave_foreground(self):
        state = {'visible': True, 'iconic': False, 'foreground': 42}
        gui = Mock()
        gui.IsWindowVisible.side_effect = lambda _hwnd: state['visible']
        gui.IsIconic.side_effect = lambda _hwnd: state['iconic']
        gui.GetForegroundWindow.side_effect = lambda: state['foreground']

        def show(_hwnd, command):
            self.assertEqual(command, 6)
            state.update(visible=True, iconic=True, foreground=11)
            return True

        gui.ShowWindow.side_effect = show
        self.assertTrue(media.minimize_after_tray_wake(gui, 42, attempts=11, pause=0))
        gui.ShowWindow.assert_called_once_with(42, 6)
        self.assertEqual(state, {'visible': True, 'iconic': True, 'foreground': 11})

    def test_tray_wake_fails_if_wechat_keeps_foreground(self):
        gui = Mock()
        gui.IsWindowVisible.return_value = True
        gui.IsIconic.return_value = False
        gui.GetForegroundWindow.return_value = 42
        gui.ShowWindow.side_effect = lambda _hwnd, _command: gui.IsIconic.configure_mock(return_value=True)
        with patch.object(media.time, 'sleep'):
            self.assertFalse(media.minimize_after_tray_wake(gui, 42, attempts=2))
        gui.ShowWindow.assert_called_once_with(42, 6)

    def test_restore_tray_minimizes_immediately_then_releases_foreground(self):
        state = {'visible': False, 'iconic': False, 'foreground': 99}

        class Icon:
            AutomationId = 'NotifyItemIcon'
            Name = '微信'
            IsOffscreen = False

            def GetInvokePattern(self):
                return Node(Invoke=lambda: state.update(visible=True, iconic=False, foreground=42))

        gui = types.ModuleType('win32gui')
        gui.FindWindow = lambda cls, title: 10
        gui.IsWindowVisible = lambda hwnd: state['visible'] if hwnd == 42 else True
        gui.IsIconic = lambda hwnd: state['iconic']
        gui.GetForegroundWindow = lambda: state['foreground']
        gui.ShowWindow = lambda hwnd, command: state.update(iconic=True, foreground=99)
        gui.EnumWindows = lambda callback, extra: None
        gui.GetClassName = lambda hwnd: 'Qt51514QWindowIcon'
        gui.GetWindowText = lambda hwnd: '微信'
        process = types.ModuleType('win32process')
        process.GetWindowThreadProcessId = lambda hwnd: (1, 44 if hwnd == 42 else 55)
        shell = types.SimpleNamespace(ControlFromHandle=lambda hwnd: [Icon()])

        with patch.dict(sys.modules, {'win32gui': gui, 'win32process': process}), \
                patch.object(media.bg, '_uia', return_value=shell), \
                patch.object(media.bg, '_descendants', side_effect=lambda nodes: nodes), \
                patch.object(media.time, 'sleep'):
            self.assertTrue(media.restore_tray(42))
        self.assertEqual(state, {'visible': True, 'iconic': True, 'foreground': 99})

    def test_restore_tray_works_on_empty_desktop_with_zero_foreground(self):
        state = {'visible': False, 'iconic': False, 'foreground': 0}

        class Icon:
            AutomationId = 'NotifyItemIcon'
            Name = '微信'
            IsOffscreen = False

            def GetInvokePattern(self):
                return Node(Invoke=lambda: state.update(visible=True, iconic=False, foreground=42))

        gui = types.ModuleType('win32gui')
        gui.FindWindow = lambda cls, title: 10
        gui.IsWindowVisible = lambda hwnd: state['visible'] if hwnd == 42 else True
        gui.IsIconic = lambda hwnd: state['iconic']
        gui.GetForegroundWindow = lambda: state['foreground']
        gui.ShowWindow = lambda hwnd, command: state.update(iconic=True, foreground=0)
        gui.EnumWindows = lambda callback, extra: None
        gui.GetClassName = lambda hwnd: 'Qt51514QWindowIcon'
        gui.GetWindowText = lambda hwnd: '微信'
        process = types.ModuleType('win32process')
        process.GetWindowThreadProcessId = lambda hwnd: (1, 44 if hwnd == 42 else 55)
        shell = types.SimpleNamespace(ControlFromHandle=lambda hwnd: [Icon()])

        with patch.dict(sys.modules, {'win32gui': gui, 'win32process': process}), \
                patch.object(media.bg, '_uia', return_value=shell), \
                patch.object(media.bg, '_descendants', side_effect=lambda nodes: nodes), \
                patch.object(media.time, 'sleep'):
            self.assertTrue(media.restore_tray(42))
        self.assertEqual(state, {'visible': True, 'iconic': True, 'foreground': 0})

    def test_recording_uses_only_inner_send_and_cancels_on_failure(self):
        def node(cls, left, width, name=''):
            return Node(ClassName='mmui::'+cls, Name=name, BoundingRectangle=Node(
                left=left, right=left+width, top=10, bottom=50))
        panel = node('ChatVoiceRecordView', 10, 350)
        cancel = node('XButton', 10, 42, '取消')
        hit = node('XMouseEventView', 310, 42)
        nodes = [panel, cancel, hit, node('XMouseEventView', 60, 300)]
        self.assertEqual(media.record_buttons(nodes), ((31, 30), (331, 30)))
        with self.assertRaises(ValueError):
            media.record_buttons(nodes+[hit])
        sender = Mock()
        with patch.object(media, 'record_state', return_value=((31,30),(331,30))), \
                patch.object(media.time, 'sleep'):
            with self.assertRaises(TimeoutError):
                media.record(sender, 'A', (22,33), Mock(side_effect=TimeoutError), lambda: False)
        self.assertEqual([call.args for call in sender.click_screen.call_args_list], [(22,33),(31,30)])

    def test_active_foreground_wechat_prevents_submission(self):
        with patch.object(media.bg, 'user32') as u:
            u.GetForegroundWindow.return_value = 42
            u.IsWindowVisible.return_value = True
            u.IsIconic.return_value = False
            sender = Mock(hwnd=42, original_fg=11)
            sender.watch.changed = True
            with patch.object(media.bg, 'read_ui', return_value=dict(edit=Node(Name='A'), value='\ufffc', send_xy=(1, 2))):
                with self.assertRaises(ValueError):
                    media.submit_image(sender, 'A')
            sender._post.assert_not_called()
            sender.click_screen.assert_not_called()

    def test_transient_activation_blocks_pre_paste_but_allows_post_paste_submit_when_focus_left(self):
        with patch.object(media.bg, 'user32') as u:
            u.GetForegroundWindow.return_value = 11
            u.IsWindowVisible.return_value = True
            u.IsIconic.return_value = False
            sender = Mock(hwnd=42, original_fg=11)
            sender.watch.changed = True
            # 粘贴前仍严格拦截历史 changed=True
            with self.assertRaises(ValueError):
                media.check_window(sender)
            # 粘贴落框后，当前微信已不在前台且单附件未变时允许后台回车提交
            ready = dict(edit=Node(Name='A'), value='\ufffc', send_xy=(1, 2), send_button=Node(IsEnabled=True))
            cleared = dict(edit=Node(Name='A'), value='', send_xy=(1, 2), send_button=Node(IsEnabled=False))
            with patch.object(media.bg, 'read_ui', side_effect=[ready, cleared]), \
                    patch.object(media.time, 'sleep'):
                media.submit_image(sender, 'A')
            self.assertEqual(
                [c.args for c in sender._post.call_args_list],
                [
                    (media.bg.WM_SETFOCUS, 0, 0),
                    (0x0100, 0x0D, 0x001C0001),
                    (0x0101, 0x0D, 0xC01C0001),
                    (media.bg.WM_KILLFOCUS, 0, 0),
                ],
            )
            sender.click_screen.assert_not_called()

    def test_foreground_watch_debounces_brief_popup_flash(self):
        clock = [10.0]
        watch = media.bg._ForegroundWatch(100, changed_debounce=0.04)
        watch.started_input = 100
        watch.last_input = 100
        with patch.object(media.bg.time, 'monotonic', side_effect=lambda: clock[0]), \
                patch.object(media.bg, '_last_input_tick', return_value=100):
            # 闪焦 15ms 后离开前台，不应锁存 changed
            with patch.object(media.bg, '_foreground_hwnd', return_value=100):
                watch._observe()
                clock[0] = 10.015
                watch._observe()
            self.assertFalse(watch.changed)
            with patch.object(media.bg, '_foreground_hwnd', return_value=200):
                watch._observe()
            # 持续停在前台达到 40ms 后应锁存 changed=True
            clock[0] = 10.020
            with patch.object(media.bg, '_foreground_hwnd', return_value=100):
                watch._observe()
                self.assertFalse(watch.changed)
                clock[0] = 10.065
                watch._observe()
            self.assertTrue(watch.changed)

    def test_changed_attachment_never_clicked(self):
        sender = Mock()
        with patch.object(media.bg, 'read_ui', return_value=dict(edit=Node(Name='A'), value='text', send_xy=(1,2))):
            with self.assertRaises(ValueError):
                media.submit_image(sender, 'A')
        sender._post.assert_not_called()
        sender.click_screen.assert_not_called()

    def test_exact_recipient_preserves_numeric_suffix(self):
        self.assertEqual(media.exact_chat(dict(edit=Node(Name='A (2)长按鼠标 语音输入'))), 'A (2)')

    def test_click_holds_and_spaces_background_mouse_messages(self):
        sender = media.bg.WeChatSender(42)
        sleeps = []
        with patch.object(media.bg, '_click_point_on_window', return_value=True), \
                patch.object(media.bg, 'DPI_AWARE', True), \
                patch.object(media.bg.user32, 'ScreenToClient',
                             side_effect=lambda _hwnd, point: (
                                 setattr(media.bg.ctypes.cast(point, media.bg.ctypes.POINTER(
                                     media.bg.wintypes.POINT)).contents, 'x', 5),
                                 setattr(media.bg.ctypes.cast(point, media.bg.ctypes.POINTER(
                                     media.bg.wintypes.POINT)).contents, 'y', 7), True)[-1]), \
                patch.object(media.bg.user32, 'PostMessageW', return_value=True), \
                patch.object(media.bg.time, 'sleep', side_effect=sleeps.append):
            sender.click_screen(105, 207, settle=0.01)
        self.assertEqual(sleeps, [0.1, 0.1])

    def test_button_matches_half_and_full_width_shortcuts_only(self):
        def btn(name, offscreen=False):
            return Node(ClassName='mmui::XButton', Name=name, IsOffscreen=offscreen,
                        BoundingRectangle=Node(left=10, right=30, top=20, bottom=40))

        for name in ('发语音', '发语音 (Ctrl+Alt)', '发语音 ( 按住 Alt + Ctrl )',
                     '发语音（按住 Ctrl+Alt）', '发语音(Ctrl+Alt)'):
            with self.subTest(name=name):
                info = {'nodes': [btn('发语音助手'), btn(name)]}
                self.assertEqual(media.button(info, '发语音'), (20, 30))

        with self.assertRaises(ValueError):
            media.button({'nodes': [btn('发语音助手')]}, '发语音')

    def test_navigate_materializes_tree_when_nodes_are_sparse(self):
        sender = Mock(hwnd=42)
        sparse = {'nodes': [Node()], 'edit': None, 'value': ''}
        ready = {'nodes': [Node() for _ in range(media.bg.MIN_NODES)],
                 'edit': Node(Name='文件传输助手长按鼠标 语音输入'), 'value': ''}
        with patch.object(media, 'check_window'), \
                patch.object(media.bg, 'read_ui', side_effect=[sparse, ready]), \
                patch.object(media.bg, '_ensure_tree', return_value=ready) as ensure, \
                patch.object(media.bg, 'open_chat', return_value=True):
            result = media.navigate(sender, ['文件传输助手'])
        ensure.assert_called_once_with(42, unhide=False, wake=False)
        self.assertEqual(media.exact_chat(result), '文件传输助手')

    def test_record_retries_panel_appearance_and_throttles_full_uia_checks(self):
        sender = Mock(hwnd=42)
        buttons = ((31, 30), (331, 30))
        clock = [0.0]
        record_calls = [0]

        def fake_record_state(_sender, _chat, cleanup=False):
            record_calls[0] += 1
            if record_calls[0] == 1:
                raise ValueError('not enough values to unpack')
            return buttons

        checks_done = []

        def fake_play(check):
            for step in (0.05, 0.1, 0.2, 0.5, 0.6):
                clock[0] = step
                check()
                checks_done.append(step)

        with patch.object(media, 'record_state', side_effect=fake_record_state), \
                patch.object(media, 'check_window') as check_win, \
                patch.object(media.time, 'monotonic', side_effect=lambda: clock[0]), \
                patch.object(media.time, 'sleep'):
            media.record(sender, '文件传输助手', (22, 33), fake_play, lambda: False)

        # 1 次未渲染 + 1 次重试拿到 buttons + 1 次起播前 force + 1 次 0.5s 节流到期 + 1 次提交前 force
        self.assertEqual(record_calls[0], 5)
        self.assertEqual(len(checks_done), 5)
        # 1 次重试 + 4 次节流（0.05, 0.1, 0.2, 0.6）轻量校验窗口状态。
        self.assertEqual(check_win.call_count, 5)
        self.assertEqual([call.args for call in sender.click_screen.call_args_list], [(22, 33), (331, 30)])

    def test_background_uia_caches_chat_input_within_ttl_and_refreshes_on_chat_read(self):
        first = {'ctrl': Node(Name='win'), 'edit': Node(Name='Peer长按鼠标 语音输入'), 'value': ''}
        second = {'ctrl': Node(Name='win2'), 'edit': Node(Name='Other长按鼠标 语音输入'), 'value': ''}
        with patch.object(media.bg, 'read_ui', side_effect=[first, second]) as read_ui:
            uia = media.BackgroundUIA(42, initial_info=first, ttl=1.0)
            self.assertIs(uia._chat_input(), first['edit'])
            self.assertEqual(read_ui.call_count, 0)
            self.assertEqual(uia.current_chat(), 'Peer')
            self.assertEqual(read_ui.call_count, 1)
            self.assertIs(uia._chat_input(), first['edit'])
            self.assertEqual(read_ui.call_count, 1)
            self.assertEqual(uia.current_chat(), 'Other')
            self.assertIs(uia._win, second['ctrl'])
            self.assertIs(uia._chat_input(), second['edit'])
            self.assertEqual(read_ui.call_count, 2)

    def test_choose_image_full_path_supports_open_title_and_combo_edit_disambiguation(self):
        import ctypes
        sender = Mock(hwnd=42)
        state = {'dialog_open': False, 'text': '', 'posted': []}
        dialog = 500
        combo = 501
        edit_combo = 502
        edit_other = 503
        send_btn = Node(ClassName='mmui::XButton', Name='发送文件', IsOffscreen=False,
                        BoundingRectangle=Node(left=10, right=50, top=10, bottom=30))
        info = {'nodes': [send_btn], 'edit': Node(Name='Peer'), 'value': ''}

        def fake_click(_x, _y):
            state['dialog_open'] = True

        sender.click_screen.side_effect = fake_click

        gui = types.ModuleType('win32gui')
        gui.IsWindowVisible = lambda h: True
        gui.GetClassName = lambda h: {
            dialog: '#32770', combo: 'ComboBox', edit_combo: 'Edit', edit_other: 'Edit'
        }.get(h, 'Other')
        gui.GetWindow = lambda h, cmd: 42 if h == dialog else 0
        gui.GetWindowText = lambda h: '打开' if h == dialog else ''
        gui.GetParent = lambda h: combo if h == edit_combo else dialog
        gui.IsChild = lambda parent, child: parent == dialog and child in (edit_combo, edit_other)
        gui.GetDlgItem = lambda h, cid: 601 if (h == dialog and cid == 1) else 0
        gui.EnumWindows = lambda cb, _extra: cb(dialog, None) if state['dialog_open'] else None

        def enum_children(h, cb, _extra):
            if h == dialog:
                cb(edit_other, None)
                cb(edit_combo, None)

        gui.EnumChildWindows = enum_children
        gui.PostMessage = lambda h, msg, wp, lp: state['posted'].append((h, msg, wp, lp))
        process = types.ModuleType('win32process')
        process.GetWindowThreadProcessId = lambda h: (1, 99)

        def fake_send_msg(hwnd, msg, wparam, lparam, _flags, _timeout, res_ptr):
            self.assertEqual(hwnd.value, edit_combo)
            res = ctypes.cast(res_ptr, ctypes.POINTER(ctypes.c_size_t))
            if msg.value == 13:  # WM_GETTEXT
                buf = ctypes.cast(lparam, ctypes.c_wchar_p)
                ctypes.memmove(buf, ctypes.create_unicode_buffer(state['text']), (len(state['text']) + 1) * 2)
                res.contents.value = len(state['text'])
                return 1
            if msg.value == 12:  # WM_SETTEXT
                state['text'] = lparam.value
                res.contents.value = 1
                return 1
            return 0

        with patch.dict(sys.modules, {'win32gui': gui, 'win32process': process}), \
                patch.object(media, 'check_window'), \
                patch.object(media.bg.user32, 'SendMessageTimeoutW', side_effect=fake_send_msg), \
                patch.object(media.time, 'sleep'):
            media._choose_image_via_file_dialog(sender, r'C:\stickers\a.png', lambda: info)

        self.assertEqual(state['text'], r'C:\stickers\a.png')
        self.assertEqual(state['posted'], [(dialog, 273, 1, 601)])

    def test_choose_image_pre_submit_failure_closes_dialog_and_marks_before_submit(self):
        import ctypes
        sender = Mock(hwnd=42)
        state = {'dialog_open': False, 'text': 'existing.png', 'posted': []}
        dialog = 500
        edit = 502
        send_btn = Node(ClassName='mmui::XButton', Name='发送文件', IsOffscreen=False,
                        BoundingRectangle=Node(left=10, right=50, top=10, bottom=30))
        info = {'nodes': [send_btn], 'edit': Node(Name='Peer'), 'value': ''}
        sender.click_screen.side_effect = lambda _x, _y: state.update(dialog_open=True)

        gui = types.ModuleType('win32gui')
        gui.IsWindowVisible = lambda h: True
        gui.GetClassName = lambda h: '#32770' if h == dialog else 'Edit'
        gui.GetWindow = lambda h, cmd: 42 if h == dialog else 0
        gui.GetWindowText = lambda h: '选择文件' if h == dialog else ''
        gui.GetParent = lambda h: dialog
        gui.IsChild = lambda parent, child: True
        gui.GetDlgItem = lambda h, cid: 601
        gui.EnumWindows = lambda cb, _extra: cb(dialog, None) if state['dialog_open'] else None
        gui.EnumChildWindows = lambda h, cb, _extra: cb(edit, None)
        gui.PostMessage = lambda h, msg, wp, lp: state['posted'].append((h, msg, wp, lp))
        process = types.ModuleType('win32process')
        process.GetWindowThreadProcessId = lambda h: (1, 99)

        def fake_send_msg(hwnd, msg, wparam, lparam, _flags, _timeout, res_ptr):
            res = ctypes.cast(res_ptr, ctypes.POINTER(ctypes.c_size_t))
            if msg.value == 13:
                buf = ctypes.cast(lparam, ctypes.c_wchar_p)
                ctypes.memmove(buf, ctypes.create_unicode_buffer(state['text']), (len(state['text']) + 1) * 2)
                res.contents.value = len(state['text'])
                return 1
            return 0

        with patch.dict(sys.modules, {'win32gui': gui, 'win32process': process}), \
                patch.object(media, 'check_window'), \
                patch.object(media.bg.user32, 'SendMessageTimeoutW', side_effect=fake_send_msg), \
                patch.object(media.time, 'sleep'):
            with self.assertRaises(media.PreSubmitError) as ctx:
                media._choose_image_via_file_dialog(sender, r'C:\stickers\a.png', lambda: info)

        self.assertTrue(getattr(ctx.exception, 'before_submit', False))
        # 提交前失败必须发送 WM_CLOSE (16) 关闭已弹出的文件选择框。
        self.assertEqual(state['posted'], [(dialog, 16, 0, 0)])

    def test_submit_image_waits_until_send_button_enabled(self):
        sender = Mock(hwnd=42)
        disabled = dict(edit=Node(Name='A'), value='\ufffc', send_xy=(10, 20),
                        send_button=Node(IsEnabled=False))
        enabled = dict(edit=Node(Name='A'), value='\ufffc', send_xy=(10, 20),
                       send_button=Node(IsEnabled=True))
        cleared = dict(edit=Node(Name='A'), value='', send_xy=(10, 20),
                       send_button=Node(IsEnabled=False))
        clock = [0.0]

        def advance(delay):
            clock[0] += delay

        with patch.object(media, 'check_window'), \
                patch.object(media.bg, 'read_ui', side_effect=[disabled, enabled, cleared]), \
                patch.object(media.time, 'monotonic', side_effect=lambda: clock[0]), \
                patch.object(media.time, 'sleep', side_effect=advance):
            media.submit_image(sender, 'A')

        self.assertEqual(
            [c.args for c in sender._post.call_args_list],
            [
                (media.bg.WM_SETFOCUS, 0, 0),
                (0x0100, 0x0D, 0x001C0001),
                (0x0101, 0x0D, 0xC01C0001),
                (media.bg.WM_KILLFOCUS, 0, 0),
            ],
        )
        sender.click_screen.assert_not_called()

    def test_submit_image_falls_back_to_click_only_when_attachment_still_remains(self):
        sender = Mock(hwnd=42)
        ready = dict(edit=Node(Name='A'), value='\ufffc', send_xy=(10, 20),
                     send_button=Node(IsEnabled=True))
        still_there = dict(edit=Node(Name='A'), value='\ufffc\n', send_xy=(10, 20),
                           send_button=Node(IsEnabled=True))
        with patch.object(media, 'check_window'), \
                patch.object(media, '_wait_mouse_released') as wait_mouse, \
                patch.object(media.bg, 'read_ui', side_effect=[ready, still_there]), \
                patch.object(media.time, 'sleep'):
            media.submit_image(sender, 'A')

        self.assertEqual(
            [c.args for c in sender._post.call_args_list],
            [
                (media.bg.WM_SETFOCUS, 0, 0),
                (0x0100, 0x0D, 0x001C0001),
                (0x0101, 0x0D, 0xC01C0001),
                (media.bg.WM_KILLFOCUS, 0, 0),
            ],
        )
        wait_mouse.assert_called_once_with(sender, allow_transient=True)
        sender.click_screen.assert_called_once_with(10, 20)

    def test_wait_mouse_released_waits_until_buttons_up(self):
        sender = Mock(hwnd=42)
        # 第一轮左键按下，第二轮已松开
        seq = iter([0x8000, 0, 0, 0])
        sleeps = []
        with patch.object(media.bg, 'user32', Node(GetAsyncKeyState=lambda _vk: next(seq))), \
                patch.object(media, 'check_window') as check_win, \
                patch.object(media.time, 'sleep', side_effect=sleeps.append):
            media._wait_mouse_released(sender, timeout=0.5)

        self.assertEqual(sleeps, [0.03])
        check_win.assert_called_once_with(sender)

        seq_transient = iter([0x8000, 0, 0, 0])
        sleeps_transient = []
        with patch.object(media.bg, 'user32', Node(GetAsyncKeyState=lambda _vk: next(seq_transient))), \
                patch.object(media, 'check_window') as check_win, \
                patch.object(media.time, 'sleep', side_effect=sleeps_transient.append):
            media._wait_mouse_released(sender, timeout=0.5, allow_transient=True)

        self.assertEqual(sleeps_transient, [0.03])
        check_win.assert_called_once_with(sender, allow_transient=True)

    def test_navigate_distinguishes_draft_and_target_mismatch(self):
        sender = Mock(hwnd=42)
        ready_base = {'nodes': [Node() for _ in range(media.bg.MIN_NODES)]}
        draft_info = {**ready_base, 'edit': Node(Name='Peer'), 'value': '草稿'}
        wrong_chat = {**ready_base, 'edit': Node(Name='Other'), 'value': ''}
        with patch.object(media, 'check_window'), \
                patch.object(media.bg, 'open_chat', return_value=True):
            with patch.object(media.bg, 'read_ui', return_value=draft_info):
                with self.assertRaisesRegex(ValueError, '已有草稿'):
                    media.navigate(sender, ['Peer'])
            with patch.object(media.bg, 'read_ui', side_effect=[{**ready_base, 'edit': Node(Name='Peer'), 'value': ''}, wrong_chat]):
                with self.assertRaisesRegex(ValueError, '目标会话校验失败'):
                    media.navigate(sender, ['Peer'])

    def test_navigate_switches_away_from_another_chat_with_draft(self):
        sender = Mock(hwnd=42)
        ready_base = {'nodes': [Node() for _ in range(media.bg.MIN_NODES)]}
        other_draft = {**ready_base, 'edit': Node(Name='Other长按鼠标 语音输入'), 'value': '别的会话草稿'}
        peer_empty = {**ready_base, 'edit': Node(Name='Peer长按鼠标 语音输入'), 'value': '\n'}
        peer_draft = {**ready_base, 'edit': Node(Name='Peer长按鼠标 语音输入'), 'value': '目标草稿'}
        with patch.object(media, 'check_window'):
            # 其他会话有草稿时仍应切到目标会话；切完目标为空即可继续
            with patch.object(media.bg, 'open_chat', return_value=True) as open_chat, \
                    patch.object(media.bg, 'read_ui', side_effect=[other_draft, peer_empty]):
                out = media.navigate(sender, ['Peer'])
            open_chat.assert_called_once_with(sender, ['Peer'])
            self.assertEqual(media.exact_chat(out), 'Peer')
            # 当前已经在目标会话且有草稿时仍立即拦截，不额外切换会话
            with patch.object(media.bg, 'open_chat') as open_chat, \
                    patch.object(media.bg, 'read_ui', return_value=peer_draft):
                with self.assertRaisesRegex(ValueError, '已有草稿'):
                    media.navigate(sender, ['Peer'])
            open_chat.assert_not_called()
            # 切完目标会话若仍是错误会话（哪怕带草稿），优先报目标会话校验失败
            with patch.object(media.bg, 'open_chat', return_value=True), \
                    patch.object(media.bg, 'read_ui', side_effect=[other_draft, other_draft]):
                with self.assertRaisesRegex(ValueError, '目标会话校验失败'):
                    media.navigate(sender, ['Peer'])

    def test_choose_image_wait_dialog_window_change_raises_pre_submit_and_closes_dialog(self):
        sender = Mock(hwnd=42)
        state = {'dialog_open': False, 'posted': []}
        dialog = 500
        send_btn = Node(ClassName='mmui::XButton', Name='发送文件', IsOffscreen=False,
                        BoundingRectangle=Node(left=10, right=50, top=10, bottom=30))
        info = {'nodes': [send_btn], 'edit': Node(Name='Peer'), 'value': ''}
        sender.click_screen.side_effect = lambda _x, _y: state.update(dialog_open=True)

        gui = types.ModuleType('win32gui')
        gui.IsWindowVisible = lambda h: True
        gui.GetClassName = lambda h: '#32770' if h == dialog else 'Edit'
        gui.GetWindow = lambda h, cmd: 42 if h == dialog else 0
        gui.GetWindowText = lambda h: '选择文件' if h == dialog else ''
        gui.EnumWindows = lambda cb, _extra: cb(dialog, None) if state['dialog_open'] else None
        gui.PostMessage = lambda h, msg, wp, lp: state['posted'].append((h, msg, wp, lp))
        process = types.ModuleType('win32process')
        process.GetWindowThreadProcessId = lambda h: (1, 99)

        with patch.dict(sys.modules, {'win32gui': gui, 'win32process': process}), \
                patch.object(media, 'check_window', side_effect=[None, ValueError('后台窗口状态发生变化')]), \
                patch.object(media.time, 'sleep'):
            with self.assertRaises(media.PreSubmitError) as ctx:
                media._choose_image_via_file_dialog(sender, r'C:\stickers\a.png', lambda: info)

        self.assertTrue(getattr(ctx.exception, 'before_submit', False))
        self.assertEqual(state['posted'], [(dialog, 16, 0, 0)])

    def test_paste_image_via_context_menu_clicks_paste_without_foreground(self):
        import ctypes
        sender = Mock(hwnd=42)
        sender._lparam.side_effect = lambda x, y: (y << 16) | (x & 0xFFFF)
        state = {'menu_open': False, 'posted': []}
        menu_h = 777
        edit = Node(BoundingRectangle=Node(left=100, right=300, top=200, bottom=280))
        info = {'edit': edit, 'value': ''}
        paste_item = Node(
            ClassName='mmui::XMenuView', Name='粘贴', IsOffscreen=False, IsEnabled=True,
            BoundingRectangle=Node(left=150, right=230, top=220, bottom=250),
        )

        def fake_post(msg, wp, lp):
            state['posted'].append((msg, wp, lp))
            if msg == 0x0205:  # WM_RBUTTONUP
                state['menu_open'] = True

        sender._post.side_effect = fake_post
        gui = types.ModuleType('win32gui')
        gui.IsWindow = lambda h: h in (42, menu_h)
        gui.IsWindowVisible = lambda h: True
        gui.GetClassName = lambda h: 'Qt51514QWindowToolSaveBits' if h == menu_h else 'mmui::MainWindow'
        gui.EnumWindows = lambda cb, _extra: cb(menu_h, None) if state['menu_open'] else None
        gui.PostMessage = lambda h, msg, wp, lp: state['posted'].append(('post', h, msg))
        process = types.ModuleType('win32process')
        process.GetWindowThreadProcessId = lambda h: (1, 99)
        fake_menu_sender = Mock()
        shell = types.SimpleNamespace(ControlFromHandle=lambda h: paste_item)

        with patch.dict(sys.modules, {'win32gui': gui, 'win32process': process}), \
                patch.object(media, 'check_window'), \
                patch.object(media, '_copy_file_to_clipboard', return_value=True), \
                patch.object(media, '_clipboard_matches_file', return_value=True), \
                patch.object(media.bg, 'ensure_dpi_aware'), \
                patch.object(media.bg, 'DPI_AWARE', True), \
                patch.object(media.bg, '_click_point_on_window', return_value=True), \
                patch.object(media.bg, '_uia', return_value=shell), \
                patch.object(media.bg, '_descendants', return_value=[paste_item]), \
                patch.object(media.bg, 'WeChatSender', return_value=fake_menu_sender) as sender_cls, \
                patch.object(media.bg.user32, 'ScreenToClient',
                             side_effect=lambda _h, pt: (
                                 setattr(ctypes.cast(pt, ctypes.POINTER(media.bg.wintypes.POINT)).contents, 'x', 20),
                                 setattr(ctypes.cast(pt, ctypes.POINTER(media.bg.wintypes.POINT)).contents, 'y', 40),
                                 True)[-1]), \
                patch.object(media.time, 'sleep'):
            media._paste_image_via_context_menu(sender, r'C:\stickers\a.png', lambda: info)

        sender_cls.assert_called_once_with(menu_h)
        fake_menu_sender.click_screen.assert_called_once_with(190, 235)
        self.assertIn(media.bg.WM_SETFOCUS, [p[0] for p in state['posted']])
        self.assertIn(0x0204, [p[0] for p in state['posted']])
        self.assertIn(0x0205, [p[0] for p in state['posted']])
        self.assertEqual(state['posted'][-1][0], media.bg.WM_KILLFOCUS)

    def test_choose_image_falls_back_to_file_dialog_only_on_pre_submit_error(self):
        sender = Mock(hwnd=42)
        with patch.object(media, '_paste_image_via_context_menu', side_effect=media.PreSubmitError('no menu')), \
                patch.object(media, '_choose_image_via_file_dialog') as dialog_fn:
            media.choose_image(sender, r'C:\stickers\a.png', lambda: {})
        dialog_fn.assert_called_once()

        with patch.object(media, '_paste_image_via_context_menu', side_effect=RuntimeError('post-submit boom')), \
                patch.object(media, '_choose_image_via_file_dialog') as dialog_fn:
            with self.assertRaises(RuntimeError):
                media.choose_image(sender, r'C:\stickers\a.png', lambda: {})
        dialog_fn.assert_not_called()

    def test_session_restores_minimize_for_minimized_and_tray_restored(self):
        from contextlib import contextmanager
        watches = []

        @contextmanager
        def fake_restore(_hwnd):
            w = Node(minimize_on_exit=True, ignore_pointer_only=False, start=Mock())
            watches.append(w)
            yield w

        fake_u = Mock()
        fake_u.GetForegroundWindow.return_value = 99
        fake_u.IsWindowVisible.return_value = True
        fake_u.IsIconic.return_value = True
        with patch.object(media.bg, '_WriteGuard', side_effect=lambda: fake_restore(0)), \
                patch.object(media.bg, '_restore_minimized', side_effect=fake_restore), \
                patch.object(media.bg, 'user32', fake_u), \
                patch.object(media.bg, 'WeChatSender', return_value=Mock(hwnd=42)), \
                patch.object(media, '_is_empty_desktop_foreground', return_value=False), \
                patch.object(media, 'check_window'), \
                patch.object(media.time, 'sleep'):
            with media.session(42, unhide=True):
                pass
        self.assertTrue(watches[-1].minimize_on_exit)
        self.assertFalse(watches[-1].ignore_pointer_only)

        watches.clear()
        fake_u.IsWindowVisible.return_value = False
        fake_u.GetForegroundWindow.return_value = 0
        with patch.object(media.bg, '_WriteGuard', side_effect=lambda: fake_restore(0)), \
                patch.object(media.bg, '_restore_minimized', side_effect=fake_restore), \
                patch.object(media.bg, 'user32', fake_u), \
                patch.object(media.bg, 'WeChatSender', return_value=Mock(hwnd=42)), \
                patch.object(media, '_is_empty_desktop_foreground', return_value=True), \
                patch.object(media, 'restore_tray', return_value=True), \
                patch.object(media, 'check_window'), \
                patch.object(media.time, 'sleep'):
            with media.session(42, unhide=True):
                pass
        # 托盘唤醒后也自动最小化回任务栏，且空桌面下忽略纯鼠标晃动
        self.assertTrue(watches[-1].minimize_on_exit)
        self.assertTrue(watches[-1].ignore_pointer_only)

    def test_empty_desktop_passive_foreground_allows_submit_only_without_user_input(self):
        import ctypes

        def make_get_cls(mapping):
            def _get_cls(hwnd, buf, size):
                name = mapping.get(int(hwnd), '')
                if not name:
                    return 0
                raw = name[: size - 1]
                ctypes.memmove(buf, ctypes.create_unicode_buffer(raw), (len(raw) + 1) * 2)
                return len(raw)

            return _get_cls

        cls_map = {
            10: 'Progman',
            11: 'Shell_TrayWnd',
            12: 'Chrome_WidgetWin_1',
            13: 'WallpaperChildWindow',
        }
        ancestor_map = {13: 10}
        with patch.object(media.bg.user32, 'GetClassNameW', side_effect=make_get_cls(cls_map)), \
                patch.object(media.bg.user32, 'GetAncestor', side_effect=lambda h, f: ancestor_map.get(int(h), int(h))):
            self.assertTrue(media._is_empty_desktop_foreground(0))
            self.assertTrue(media._is_empty_desktop_foreground(10))
            self.assertTrue(media._is_empty_desktop_foreground(11))
            self.assertTrue(media._is_empty_desktop_foreground(13))
            self.assertFalse(media._is_empty_desktop_foreground(12))

        ready = dict(edit=Node(Name='A'), value='\ufffc', send_xy=(1, 2), send_button=Node(IsEnabled=True))
        cleared = dict(edit=Node(Name='A'), value='', send_xy=(1, 2), send_button=Node(IsEnabled=False))
        with patch.object(media.bg, 'user32') as u:
            u.GetForegroundWindow.return_value = 42
            u.IsWindowVisible.return_value = True
            u.IsIconic.return_value = False
            sender = Mock(hwnd=42, original_fg=10, empty_desktop=True)
            sender.watch = Node(
                changed=True,
                started_input=10,
                user_takeover=True,
                user_input=True,
                active_user_takeover=False,
                active_input=False,
            )
            media.check_window(sender)
            with patch.object(media.bg, 'read_ui', side_effect=[ready, cleared]), \
                    patch.object(media.time, 'sleep'):
                media.submit_image(sender, 'A')
            self.assertEqual(
                [c.args for c in sender._post.call_args_list],
                [
                    (media.bg.WM_SETFOCUS, 0, 0),
                    (0x0100, 0x0D, 0x001C0001),
                    (0x0101, 0x0D, 0xC01C0001),
                    (media.bg.WM_KILLFOCUS, 0, 0),
                ],
            )

            for bad_watch in (
                Node(changed=True, started_input=10, active_user_takeover=False, active_input=True),
                Node(changed=True, started_input=10, active_user_takeover=True, active_input=False),
                Node(changed=True, started_input=10, user_takeover=False, user_input=True),
                Node(changed=True, started_input=10, user_takeover=True, user_input=False),
                Node(changed=True, started_input=None, user_takeover=False, user_input=False),
            ):
                blocked = Mock(hwnd=42, original_fg=10, empty_desktop=True, watch=bad_watch)
                with self.assertRaises(ValueError):
                    media.check_window(blocked)
                with patch.object(media.bg, 'read_ui', return_value=ready):
                    with self.assertRaises(ValueError):
                        media.submit_image(blocked, 'A')
                blocked._post.assert_not_called()

            non_empty = Mock(
                hwnd=42,
                original_fg=12,
                empty_desktop=False,
                watch=Node(changed=True, started_input=10, user_takeover=False, user_input=False),
            )
            with self.assertRaises(ValueError):
                media.check_window(non_empty)

    def test_foreground_is_fullscreen_ignores_explorer_desktop_shell_windows(self):
        import ctypes
        import window_mixin

        state = {'hwnd': 10, 'proc': 'explorer.exe', 'cls': 'Progman', 'style': 0, 'ex_style': 0, 'root': 10}
        cls_by_hwnd = {10: 'Progman', 20: 'Progman'}

        win32gui = types.ModuleType('win32gui')
        win32gui.GetForegroundWindow = lambda: state['hwnd']
        win32gui.GetClassName = lambda h: state['cls'] if h == state['hwnd'] else cls_by_hwnd.get(h, '')
        win32gui.GetWindowLong = lambda _h, idx: state['ex_style'] if idx == -20 else state['style']
        win32gui.GetWindowRect = lambda _h: (0, 0, 1920, 1080)

        win32con = types.ModuleType('win32con')
        win32con.GWL_STYLE = -16
        win32con.GWL_EXSTYLE = -20
        win32con.WS_CAPTION = 0x00C00000
        win32con.WS_THICKFRAME = 0x00040000

        win32process = types.ModuleType('win32process')
        win32process.GetWindowThreadProcessId = lambda _h: (1, 100)

        psutil = types.ModuleType('psutil')
        psutil.Process = lambda _pid: Node(name=lambda: state['proc'])

        def fake_get_mon_info(_hmon, mi_ptr):
            mi = ctypes.cast(mi_ptr, ctypes.POINTER(ctypes.c_long * 10)).contents
            # cbSize(0), rcMonitor(1..4), rcWork(5..8), dwFlags(9)
            mi[1], mi[2], mi[3], mi[4] = 0, 0, 1920, 1080
            return 1

        fake_u32 = Node(
            MonitorFromWindow=lambda _h, _f: 1,
            GetMonitorInfoW=fake_get_mon_info,
            GetAncestor=lambda h, _f: state['root'],
        )
        fake_windll = Node(user32=fake_u32)
        mixin = window_mixin.WindowMixin()

        with patch.dict(sys.modules, {
            'win32gui': win32gui,
            'win32con': win32con,
            'win32process': win32process,
            'psutil': psutil,
        }), patch.object(ctypes, 'windll', fake_windll, create=True):
            for cls in ('Progman', 'WorkerW', 'Shell_TrayWnd', 'Shell_SecondaryTrayWnd'):
                state.update(proc='explorer.exe', cls=cls, style=0, ex_style=0, root=10)
                self.assertFalse(mixin.foreground_is_fullscreen())
            # Wallpaper Engine 动态壁纸窗口
            state.update(proc='wallpaper64.exe', cls='WPEDesktopDX11Window', style=0, ex_style=0, root=10)
            self.assertFalse(mixin.foreground_is_fullscreen())
            # 未知进程但挂在桌面壳下的子窗口
            state.update(proc='custombg.exe', cls='RenderView', style=0, ex_style=0, root=20)
            self.assertFalse(mixin.foreground_is_fullscreen())
            # WS_EX_TOOLWINDOW / WS_EX_NOACTIVATE 全屏浮层
            for ex in (0x00000080, 0x08000000):
                state.update(proc='overlay.exe', cls='FloatingOverlay', style=0, ex_style=ex, root=10)
                self.assertFalse(mixin.foreground_is_fullscreen())
            # 真正的无边框全屏游戏仍判为 True
            state.update(proc='game.exe', cls='UnityWndClass', style=0, ex_style=0, root=10)
            self.assertTrue(mixin.foreground_is_fullscreen())

    def test_click_screen_reanchors_mouse_move_before_button_up(self):
        sender = media.bg.WeChatSender(42)
        posted = []
        sleeps = []
        with patch.object(media.bg, '_click_point_on_window', return_value=True), \
                patch.object(media.bg, 'DPI_AWARE', True), \
                patch.object(media.bg.user32, 'ScreenToClient',
                             side_effect=lambda _hwnd, point: (
                                 setattr(media.bg.ctypes.cast(point, media.bg.ctypes.POINTER(
                                     media.bg.wintypes.POINT)).contents, 'x', 5),
                                 setattr(media.bg.ctypes.cast(point, media.bg.ctypes.POINTER(
                                     media.bg.wintypes.POINT)).contents, 'y', 7), True)[-1]), \
                patch.object(media.bg.user32, 'PostMessageW',
                             side_effect=lambda _h, msg, wp, lp: (posted.append((msg, wp, lp)), True)[-1]), \
                patch.object(media.bg.time, 'sleep', side_effect=sleeps.append):
            sender.click_screen(105, 207, settle=0.01)
        lp = (7 << 16) | 5
        self.assertEqual(posted, [
            (media.bg.WM_MOUSEMOVE, 0, lp),
            (media.bg.WM_LBUTTONDOWN, 1, lp),
            (media.bg.WM_MOUSEMOVE, 1, lp),
            (media.bg.WM_LBUTTONUP, 0, lp),
        ])
        self.assertEqual(sleeps, [0.1, 0.1])

    def test_record_retries_start_click_when_panel_does_not_open_and_raises_pre_record_error(self):
        sender = Mock(hwnd=42)
        buttons = ((31, 30), (331, 30))
        record_calls = [0]

        def flaky_record_state(_sender, _chat, cleanup=False):
            record_calls[0] += 1
            if record_calls[0] <= 3:
                raise ValueError('not enough values to unpack')
            return buttons

        with patch.object(media, '_wait_mouse_released') as wait_mouse, \
                patch.object(media, 'record_state', side_effect=flaky_record_state), \
                patch.object(media, '_reclick_start_point', return_value=(25, 35)) as reclick, \
                patch.object(media, '_panel_buttons', return_value=(False, None)), \
                patch.object(media, 'check_window'), \
                patch.object(media.time, 'sleep'):
            media.record(sender, '文件传输助手', (22, 33), lambda check: check(force=True), lambda: False)

        self.assertEqual([c.args for c in sender.click_screen.call_args_list], [(22, 33), (25, 35), (331, 30)])
        reclick.assert_called_once_with(sender, '文件传输助手', (22, 33))
        self.assertGreaterEqual(wait_mouse.call_count, 3)

        # 连续 6 轮都无法打开录音面板时抛 PreRecordError（before_recording=True）。
        sender.reset_mock()
        with patch.object(media, '_wait_mouse_released'), \
                patch.object(media, 'record_state', side_effect=ValueError('not enough values to unpack')), \
                patch.object(media, '_reclick_start_point', return_value=(22, 33)), \
                patch.object(media, 'check_window'), \
                patch.object(media.time, 'sleep'):
            with self.assertRaises(media.PreRecordError) as ctx:
                media.record(sender, '文件传输助手', (22, 33), Mock(), lambda: False)
        self.assertTrue(getattr(ctx.exception, 'before_recording', False))
        # 6 轮开始点击，最后进入 finally 再查一次无面板即退出，不误点取消。
        self.assertEqual([c.args for c in sender.click_screen.call_args_list], [(22, 33)] * 6)

    def test_record_retries_send_click_until_panel_closes_and_cancels_if_stuck(self):
        sender = Mock(hwnd=42)
        buttons = ((31, 30), (331, 30))
        with patch.object(media, '_wait_mouse_released'), \
                patch.object(media, 'record_state', return_value=buttons), \
                patch.object(media, '_panel_buttons', side_effect=[(True, buttons), (True, buttons), (False, None)]), \
                patch.object(media, 'check_window'), \
                patch.object(media.time, 'sleep'):
            media.record(sender, '文件传输助手', (22, 33), lambda check: None, lambda: False)
        self.assertEqual([c.args for c in sender.click_screen.call_args_list], [(22, 33), (331, 30), (331, 30)])

        sender.reset_mock()
        with patch.object(media, '_wait_mouse_released'), \
                patch.object(media, 'record_state', return_value=buttons), \
                patch.object(media, '_panel_buttons', return_value=(True, buttons)), \
                patch.object(media, 'check_window'), \
                patch.object(media.time, 'sleep'):
            with self.assertRaisesRegex(RuntimeError, '录音发送按钮未响应'):
                media.record(sender, '文件传输助手', (22, 33), lambda check: None, lambda: False)
        # 1 次开始 + 8 次发送 + 3 次取消兜底。
        self.assertEqual(
            [c.args for c in sender.click_screen.call_args_list],
            [(22, 33)] + [(331, 30)] * 8 + [(31, 30)] * 3,
        )

    def test_record_retries_cancel_click_until_panel_closes(self):
        sender = Mock(hwnd=42)
        buttons = ((31, 30), (331, 30))
        with patch.object(media, '_wait_mouse_released'), \
                patch.object(media, 'record_state', return_value=buttons), \
                patch.object(media, '_panel_buttons', side_effect=[(True, buttons), (False, None)]), \
                patch.object(media, 'check_window'), \
                patch.object(media.time, 'sleep'):
            with self.assertRaises(TimeoutError):
                media.record(sender, '文件传输助手', (22, 33), Mock(side_effect=TimeoutError), lambda: False)
        self.assertEqual([c.args for c in sender.click_screen.call_args_list], [(22, 33), (31, 30), (31, 30)])

    def test_record_tolerates_transient_changed_when_not_foreground_but_aborts_on_real_foreground(self):
        def node(cls, left, width, name=''):
            return Node(ClassName='mmui::' + cls, Name=name, BoundingRectangle=Node(
                left=left, right=left + width, top=10, bottom=50))

        panel = node('ChatVoiceRecordView', 10, 350)
        cancel = node('XButton', 10, 42, '取消')
        send = node('XMouseEventView', 310, 42)
        ui_open = {'nodes': [panel, cancel, send], 'edit': Node(Name='A长按鼠标 语音输入'), 'value': ''}
        ui_closed = {'nodes': [Node()], 'edit': Node(Name='A长按鼠标 语音输入'), 'value': ''}

        # 历史 watch.changed=True 但当前不在前台（fg=99）：不应误杀录音。
        sender = Mock(hwnd=42, original_fg=99, watch=Node(changed=True))
        with patch.object(media.bg, 'user32') as u, \
                patch.object(media, '_wait_mouse_released'), \
                patch.object(media.bg, 'read_ui', side_effect=[ui_open, ui_open, ui_open, ui_closed]), \
                patch.object(media.time, 'sleep'):
            u.GetForegroundWindow.return_value = 99
            u.IsWindowVisible.return_value = True
            u.IsIconic.return_value = False
            media.record(sender, 'A', (22, 33), lambda check: check(force=False), lambda: False)
        self.assertEqual([c.args for c in sender.click_screen.call_args_list], [(22, 33), (331, 30)])

        # 微信真实切到前台（fg=42）：立即中止并点击取消。
        sender.reset_mock()
        with patch.object(media.bg, 'user32') as u, \
                patch.object(media, '_wait_mouse_released'), \
                patch.object(media.bg, 'read_ui', side_effect=[ui_open, ui_open, ui_closed]), \
                patch.object(media.time, 'sleep'):
            u.GetForegroundWindow.return_value = 42
            u.IsWindowVisible.return_value = True
            u.IsIconic.return_value = False
            with self.assertRaisesRegex(ValueError, '后台窗口状态发生变化'):
                media.record(sender, 'A', (22, 33), Mock(), lambda: False)
        self.assertEqual([c.args for c in sender.click_screen.call_args_list], [(22, 33), (31, 30)])

    def test_record_tolerates_single_transient_uia_glitch_during_playback_and_retries_empty_panel_read(self):
        sender = Mock(hwnd=42)
        buttons = ((31, 30), (331, 30))
        jittered = ((32, 31), (330, 29))

        def play_single_glitch(check):
            # 第 1 次单次瞬态读失败被容忍，随后恢复并允许 ≤2px 坐标微抖。
            check(force=True)
            check(force=True)

        with patch.object(media, '_wait_mouse_released'), \
                patch.object(media, 'record_state', side_effect=[
                    buttons,
                    buttons,
                    ValueError('not enough values to unpack'),
                    jittered,
                    jittered,
                ]), \
                patch.object(media, '_panel_buttons', return_value=(False, None)), \
                patch.object(media, 'check_window'), \
                patch.object(media.time, 'sleep'):
            media.record(sender, '文件传输助手', (22, 33), play_single_glitch, lambda: False)
        self.assertEqual([c.args for c in sender.click_screen.call_args_list], [(22, 33), (330, 29)])

        # 播放期间连续 2 次瞬态失败必须中止并取消。
        sender.reset_mock()

        def play_two_glitches(check):
            check(force=True)
            check(force=True)

        with patch.object(media, '_wait_mouse_released'), \
                patch.object(media, 'record_state', side_effect=[
                    buttons,
                    buttons,
                    ValueError('not enough values to unpack'),
                    ValueError('not enough values to unpack'),
                    buttons,
                ]), \
                patch.object(media, '_panel_buttons', return_value=(False, None)), \
                patch.object(media, 'check_window'), \
                patch.object(media.time, 'sleep'):
            with self.assertRaisesRegex(RuntimeError, '录音取消或控件变化'):
                media.record(sender, '文件传输助手', (22, 33), play_two_glitches, lambda: False)
        self.assertEqual([c.args for c in sender.click_screen.call_args_list], [(22, 33), (31, 30)])

        # 提交后 _panel_buttons 遇到单次读空会复读，发现面板仍在则返回打开态。
        def node(cls, left, width, name=''):
            return Node(ClassName='mmui::' + cls, Name=name, BoundingRectangle=Node(
                left=left, right=left + width, top=10, bottom=50))

        ui_open = {
            'nodes': [
                node('ChatVoiceRecordView', 10, 350),
                node('XButton', 10, 42, '取消'),
                node('XMouseEventView', 310, 42),
            ],
            'edit': Node(Name='文件传输助手长按鼠标 语音输入'),
            'value': '',
        }
        with patch.object(media.bg, 'read_ui', side_effect=[{'nodes': []}, ui_open]), \
                patch.object(media.time, 'sleep'):
            self.assertEqual(media._panel_buttons(sender, '文件传输助手'), (True, ((31, 30), (331, 30))))

    def test_restore_tray_allows_empty_desktop_and_non_wechat_foreground_switch(self):
        class Icon:
            AutomationId = 'NotifyItemIcon'
            Name = '微信'
            IsOffscreen = False

            def GetInvokePattern(self):
                return Node(Invoke=lambda: state.update(visible=True, iconic=False, foreground=42))

        for start_fg, switch_fg, expected in ((0, 88, True), (99, 88, True), (99, 42, False)):
            with self.subTest(start_fg=start_fg, switch_fg=switch_fg):
                state = {'visible': False, 'iconic': False, 'foreground': start_fg}
                gui = types.ModuleType('win32gui')
                gui.FindWindow = lambda cls, title: 10
                gui.IsWindowVisible = lambda hwnd: state['visible'] if hwnd == 42 else True
                gui.IsIconic = lambda hwnd: state['iconic']
                gui.GetForegroundWindow = lambda: state['foreground']
                gui.ShowWindow = lambda hwnd, command: state.update(iconic=True, foreground=switch_fg)
                gui.EnumWindows = lambda callback, extra: None
                gui.GetClassName = lambda hwnd: 'Qt51514QWindowIcon'
                gui.GetWindowText = lambda hwnd: '微信'
                process = types.ModuleType('win32process')
                process.GetWindowThreadProcessId = lambda hwnd: (1, 44 if hwnd == 42 else 55)

                def fake_descendants(_node):
                    # 模拟扫描托盘时用户点击状态栏或其他窗口切换了前台。
                    state['foreground'] = switch_fg
                    return [Icon()]

                shell = types.SimpleNamespace(ControlFromHandle=lambda hwnd: [Icon()])
                with patch.dict(sys.modules, {'win32gui': gui, 'win32process': process}), \
                        patch.object(media.bg, '_uia', return_value=shell), \
                        patch.object(media.bg, '_descendants', side_effect=fake_descendants), \
                        patch.object(media.time, 'sleep'):
                    self.assertEqual(media.restore_tray(42), expected)
