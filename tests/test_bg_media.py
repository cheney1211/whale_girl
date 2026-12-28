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

    def test_transient_activation_prevents_submission_even_after_focus_returns(self):
        with patch.object(media.bg, 'user32') as u:
            u.GetForegroundWindow.return_value = 11
            u.IsIconic.return_value = False
            sender = Mock(hwnd=42, original_fg=11)
            sender.watch.changed = True
            with patch.object(media.bg, 'read_ui', return_value=dict(edit=Node(Name='A'), value='\ufffc', send_xy=(1,2))):
                with self.assertRaises(ValueError):
                    media.submit_image(sender, 'A')
            sender.click_screen.assert_not_called()

    def test_changed_attachment_never_clicked(self):
        sender = Mock()
        with patch.object(media.bg, 'read_ui', return_value=dict(edit=Node(Name='A'), value='text', send_xy=(1,2))):
            with self.assertRaises(ValueError):
                media.submit_image(sender, 'A')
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
