"""模拟同一微信窗口运行时切换编码；绝不接触真实微信或输入设备。"""
import ctypes
import os
import sys
import unittest
import tempfile
import ast
import time
from types import SimpleNamespace
from contextlib import nullcontext
from unittest.mock import patch, Mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from bridge import bg_sender as bg


class LiveEncodingTests(unittest.TestCase):
    def setUp(self):
        self.state = dict(text='', actual='gbk', chat='测试群', sent=[], modes=[], clears=0,
                          unreadable=False, never_matches=False, clear_ok=True, switch_on_clear=False,
                          drop_linebreaks=False, short_first=False, stale_reads=0, replace_while_reading=False,
                          probes=[], input_tick=123, foreground=4242, manual_draft=False,
                          other_app_input=False, raise_on_clear=False, switch_on_send=False,
                          probe_lag=0, probe_lost=False, uia_ok=False, touch_during_probe=False,
                          click_lost=False, clicks=0, send_button=None, click_point_valid=True, node_count=200)
        state = self.state

        class Sender:
            def __init__(self, hwnd):
                self.hwnd = hwnd

            def type_text(self, text, char_gap=0, strip_unencodable=True, mode='gbk', should_stop=None):
                if should_stop and should_stop():
                    return False, []
                (state['probes'] if text == '鲸' else state['modes']).append(mode)
                skipped = []
                if text == '鲸' and state['probe_lost']:
                    # 探测字根本没落进输入框，但用户这时正好动了一下键鼠
                    state['input_tick'] += 1
                    return True, []
                if text == '鲸' and state['touch_during_probe']:
                    # 探测字打进去了，同时用户动了一下鼠标/键盘
                    state['input_tick'] += 1
                if mode == 'gbk':
                    payload, skipped = bg.encode_gbk(text, strip_unencodable)
                    if payload is None:
                        return False, skipped
                    text = payload.decode('gbk')
                state['text'] = text if mode == state['actual'] and not state['never_matches'] else '¾¨乱码'
                if state['drop_linebreaks']:
                    state['text'] = state['text'].replace('\r', '').replace('\n', '')
                if text != '鲸' and state['short_first'] and len(state['modes']) == 1:
                    state['text'] = state['text'][:-1]
                if state['manual_draft']:
                    state['text'] = '用户刚输入的草稿'
                    state['input_tick'] += 1
                if state['other_app_input']:
                    state['input_tick'] += 1
                return True, skipped

            def end_input(self):
                pass

            def click_screen(self, *xy):
                state['clicks'] += 1
                if state['click_lost']:
                    return
                state['sent'].append(state['text'])
                state['text'] = ''
                if state['switch_on_send']:
                    state['chat'] = '另一个群'

        def read(hwnd):
            value = None if state['unreadable'] and state['modes'] else state['text']
            if state['probe_lag'] and state['text'] == '鲸':
                # WM_CHAR 已经投出去，但 UIA 还没把字同步进控件模型
                state['probe_lag'] -= 1
                value = ''
            if state['modes'] and state['stale_reads']:
                state['stale_reads'] -= 1
                value = ''
            if state['modes'] and state['replace_while_reading']:
                state['text'] += '手动输入'
            return dict(nodes=[1] * state['node_count'], edit=object(), value=value, send_xy=(1, 2),
                        send_button=state['send_button'], chat=state['chat'])

        def clear(*args):
            if state['raise_on_clear']:
                raise RuntimeError('UIA 控件断开')
            state['clears'] += 1
            if state['clear_ok']:
                state['text'] = ''
            if state['switch_on_clear']:
                state['chat'] = '另一个群'
            return state['clear_ok']

        def uia_write(edit, text):
            if not state['uia_ok']:
                return False
            state['text'] = text
            return True

        for name, replacement in [
            ('user32', Mock(IsIconic=lambda h: False, GetForegroundWindow=lambda: state['foreground'])),
            ('WeChatSender', Sender),
            ('read_ui', read), ('_ensure_tree', lambda *a, **k: read(1)),
            ('open_chat', lambda *a, **k: True), ('_WriteGuard', nullcontext),
            ('_clear_composer', clear), ('_detect_char_mode_by_version', lambda h=0: 'utf16'),
            ('_last_input_tick', lambda: state['input_tick']),
            ('_click_point_on_window', lambda _hwnd, _xy: state['click_point_valid']),
            ('_running_wechat_version', lambda _hwnd: (4, 1, 13, 10)),
            ('_uia_write', uia_write),
        ]:
            p = patch.object(bg, name, replacement)
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(bg.time, 'sleep', lambda _: None)
        p.start()
        self.addCleanup(p.stop)
        bg._DETECTED_MODES.clear()
        bg._CONFIGURED_MODES.clear()
        p = patch.object(bg, '_MODE_STATE_FILE', None)
        p.start()
        self.addCleanup(p.stop)
        p = patch.object(bg, '_LAST_MODE_STATE', '')
        p.start()
        self.addCleanup(p.stop)
        bg._DETECT_DIRTY.clear()
        self.addCleanup(bg._DETECTED_MODES.clear)
        self.addCleanup(bg._CONFIGURED_MODES.clear)

    def send(self, **kwargs):
        return bg.send('鲸鲸测试', chat='测试群', hwnd=4242, **kwargs)

    def send_with_watch(self, watch):
        class Scope:
            def __enter__(self):
                watch.start = lambda: None
                return watch

            def __exit__(self, *_args):
                return False

        with patch.object(bg, '_restore_minimized', lambda *_args, **_kwargs: Scope()):
            return self.send()

    def test_bridge_owned_activation_continues_and_completes_send(self):
        watch = SimpleNamespace(changed=True, user_takeover=False, started_input=123)
        self.assertEqual(self.send_with_watch(watch), (True, 'sent'))
        self.assertEqual(self.state['sent'], ['鲸鲸测试'])

    def test_user_foreground_takeover_stops_before_writing_or_sending(self):
        watch = SimpleNamespace(changed=True, user_takeover=True, started_input=123)
        self.assertEqual(self.send_with_watch(watch), (False, 'foreground_changed'))
        self.assertEqual(self.state['modes'], [])
        self.assertEqual(self.state['sent'], [])
        self.assertEqual(self.state['text'], '')
    def test_minimized_after_open_chat_never_starts_input(self):
        minimized = False

        def navigate(*args, **kwargs):
            nonlocal minimized
            minimized = True
            return True

        with patch.object(bg.user32, 'IsIconic', side_effect=lambda _: minimized), \
                patch.object(bg, 'open_chat', side_effect=navigate), \
                patch.object(bg, '_type_text') as write:
            self.assertEqual(self.send(char_mode='gbk'), (False, 'minimized'))
        write.assert_not_called()
        self.assertEqual(self.state['probes'], [])
        self.assertEqual(self.state['clicks'], 0)

    def test_minimized_after_typing_preserves_draft_instead_of_invoking_send(self):
        invoke = Mock()
        self.state['send_button'] = SimpleNamespace(
            IsEnabled=True, GetInvokePattern=lambda: SimpleNamespace(Invoke=invoke))
        with patch.object(bg.user32, 'IsIconic', side_effect=lambda _: bool(self.state['modes'])):
            self.assertEqual(self.send(char_mode='gbk'), (False, 'input_dirty'))
        invoke.assert_not_called()
        self.assertEqual(self.state['clicks'], 0)
        self.assertEqual(self.state['text'], '鲸鲸测试')

    def test_ambiguous_group_navigation_is_a_terminal_identity_failure(self):
        try:
            from send_attempt import operation_for_call
        except ImportError:
            from bridge.send_attempt import operation_for_call

        def ambiguous(*args, **kwargs):
            operation_for_call().record('identity_mismatch', 'ambiguous_group_rows')
            return False

        with patch.object(bg, 'open_chat', side_effect=ambiguous):
            self.assertEqual(self.send(), (False, 'chat_mismatch'))
        self.assertEqual(self.state['modes'], [])
        self.assertEqual(self.state['clicks'], 0)

    def test_background_uses_send_button_pattern_when_posted_click_would_be_lost(self):
        self.state.update(actual='utf16', click_lost=True)

        def invoke():
            self.state['sent'].append(self.state['text'])
            self.state['text'] = ''

        activate = Mock(side_effect=invoke)
        self.state['send_button'] = SimpleNamespace(
            IsEnabled=True, GetInvokePattern=lambda: SimpleNamespace(Invoke=activate))
        self.assertEqual(self.send(), (True, 'sent'))
        self.assertEqual(self.state['sent'], ['鲸鲸测试'])
        self.assertEqual(self.state['clicks'], 0)
        activate.assert_called_once_with()

    def test_auto_legacy_route_never_navigates_or_writes_to_background(self):
        with patch.object(bg, '_running_wechat_version', return_value=(4, 1, 15, 13)), \
                patch.object(bg, '_ensure_tree') as prepare, patch.object(bg, 'open_chat') as navigate:
            self.assertEqual(self.send(allow_legacy_invoke=False), (False, 'foreground_required'))
        prepare.assert_not_called()
        navigate.assert_not_called()
        self.assertEqual(self.state['modes'], [])
        self.assertEqual(self.state['clicks'], 0)

    def test_missing_invoke_pattern_keeps_coordinate_path(self):
        self.state.update(actual='utf16', send_button=SimpleNamespace(
            IsEnabled=True, GetInvokePattern=Mock(side_effect=RuntimeError('pattern unavailable'))))
        self.assertEqual(self.send(), (True, 'sent'))
        self.assertEqual(self.state['clicks'], 1)

    def test_wechat_42_and_unreadable_versions_avoid_silent_invoke(self):
        invoke = Mock()
        self.state.update(actual='utf16', node_count=76, send_button=SimpleNamespace(
            IsEnabled=True, GetInvokePattern=lambda: SimpleNamespace(Invoke=invoke)))
        versions = ((4, 2, 0, 13), (4, 2, 0, 53), ())
        for version in versions:
            with self.subTest(version=version), patch.object(bg, '_running_wechat_version', return_value=version):
                self.state.update(clicks=0, text='', sent=[])
                self.assertEqual(self.send(), (True, 'sent'))
                self.assertEqual(self.state['sent'], ['鲸鲸测试'])
                self.assertEqual(self.state['clicks'], 1)
        invoke.assert_not_called()

    def test_offscreen_coordinate_path_stops_before_writing(self):
        self.state.update(actual='utf16', click_point_valid=False)
        self.assertEqual(self.send(), (False, 'send_point_unavailable'))
        self.assertEqual(self.state['modes'], [])
        self.assertEqual(self.state['clicks'], 0)

    def test_disabling_verification_does_not_claim_confirmation(self):
        self.state.update(actual='utf16', click_lost=True)
        self.assertEqual(self.send(verify=False), (True, 'sent_unverified'))
        self.assertEqual(self.state['clicks'], 1)

    def test_invoke_exception_preserves_draft_and_prevents_second_submission(self):
        activate = Mock(side_effect=RuntimeError('no response after invoking'))
        self.state.update(actual='utf16', send_button=SimpleNamespace(
            IsEnabled=True, GetInvokePattern=lambda: SimpleNamespace(Invoke=activate)))
        self.assertEqual(self.send(), (False, 'input_dirty'))
        self.assertEqual(self.state['text'], '鲸鲸测试')
        self.assertEqual(self.state['clicks'], 0)
        activate.assert_called_once_with()

    def test_invoke_without_clearing_input_reports_residue_without_retrying(self):
        activate = Mock()
        self.state.update(actual='utf16', send_button=SimpleNamespace(
            IsEnabled=True, GetInvokePattern=lambda: SimpleNamespace(Invoke=activate)))
        self.assertEqual(self.send(), (False, 'residue_left'))
        self.assertEqual(self.state['text'], '鲸鲸测试')
        self.assertEqual(self.state['clicks'], 0)
        activate.assert_called_once_with()

    def test_disabled_send_button_does_not_submit(self):
        lookup = Mock()
        self.state.update(actual='utf16', send_button=SimpleNamespace(
            IsEnabled=False, GetInvokePattern=lookup))
        self.assertEqual(self.send(), (False, 'input_dirty'))
        self.assertEqual(self.state['text'], '鲸鲸测试')
        self.assertEqual(self.state['clicks'], 0)
        lookup.assert_not_called()

    def test_hot_switch_both_directions_uses_content_and_updates_cache(self):
        self.assertEqual(self.send(), (True, 'sent'))
        self.assertEqual(self.state['modes'], ['utf16', 'gbk'])
        self.assertEqual(self.state['sent'], ['鲸鲸测试'])
        self.assertEqual(bg._DETECTED_MODES[4242], 'gbk')
        self.state['actual'] = 'utf16'
        self.state['modes'].clear()
        self.assertEqual(self.send(), (True, 'sent'))
        self.assertEqual(self.state['modes'], ['gbk', 'utf16'])
        self.assertEqual(self.state['sent'], ['鲸鲸测试', '鲸鲸测试'])
        self.assertEqual(bg._DETECTED_MODES[4242], 'utf16')

    def test_verified_mode_stays_fixed_despite_original_manual_setting(self):
        self.assertEqual(self.send(char_mode='utf16'), (True, 'sent'))
        self.assertEqual(self.state['modes'], ['utf16', 'gbk'])
        self.state['modes'].clear()
        self.assertEqual(self.send(char_mode='utf16'), (True, 'sent'))
        self.assertEqual(self.state['modes'], ['gbk'])
        self.state['actual'] = 'utf16'
        self.state['modes'].clear()
        self.assertEqual(self.send(char_mode='utf16'), (True, 'sent'))
        self.assertEqual(self.state['modes'], ['gbk', 'utf16'])
        self.state['modes'].clear()
        self.assertEqual(self.send(char_mode='utf16'), (True, 'sent'))
        self.assertEqual(self.state['modes'], ['utf16'])

    def test_verified_mode_survives_bridge_restart(self):
        with tempfile.TemporaryDirectory() as root:
            file = os.path.join(root, 'encoding.json')
            bg.configure({}, state_file=file)
            self.assertEqual(self.send(char_mode='utf16'), (True, 'sent'))
            bg._DETECTED_MODES.clear()
            bg._CONFIGURED_MODES.clear()
            bg._MODE_STATE_FILE = None
            bg.configure({}, state_file=file)
            self.state['modes'].clear()
            self.assertEqual(self.send(char_mode='utf16'), (True, 'sent'))
            self.assertEqual(self.state['modes'], ['gbk'])

    def test_second_failure_never_clicks_send_even_if_verify_disabled(self):
        self.state['never_matches'] = True
        self.assertEqual(self.send(verify=False), (False, 'content_mismatch'))
        self.assertEqual(self.state['modes'], ['utf16'])
        self.assertEqual(self.state['probes'], ['utf16', 'gbk'])
        self.assertEqual(self.state['sent'], [])
        self.assertEqual(self.state['text'], '')

    def test_multiline_reply_stays_readable_on_input_that_drops_linebreaks(self):
        self.state.update(actual='utf16', drop_linebreaks=True)
        self.assertEqual(bg.send('第一段\r\n\r\n第二段', chat='测试群', hwnd=4242), (True, 'sent'))
        self.assertEqual(self.state['sent'], ['第一段 第二段'])
        self.assertEqual(self.state['modes'], ['utf16'])
        self.assertEqual(self.state['probes'], [])

    def test_correct_encoding_with_a_dropped_character_does_not_retype_in_gbk(self):
        self.state.update(actual='utf16', short_first=True)
        self.assertEqual(self.send(), (True, 'sent'))
        self.assertEqual(self.state['modes'], ['utf16', 'utf16'])
        self.assertEqual(self.state['probes'], ['utf16'])
        self.assertEqual(self.state['sent'], ['鲸鲸测试'])

    def test_slow_uia_readback_does_not_clear_or_switch(self):
        self.state.update(actual='utf16', stale_reads=2)
        self.assertEqual(self.send(), (True, 'sent'))
        self.assertEqual(self.state['modes'], ['utf16'])
        self.assertEqual(self.state['clears'], 0)

    def test_background_prefers_window_messages_and_verifies_chinese_and_emoji(self):
        self.state.update(actual='utf16', foreground=9876, uia_ok=True, stale_reads=3)
        with patch.object(bg, '_uia_write', wraps=bg._uia_write) as uia:
            result = bg.send('你好🐋', chat='测试群', hwnd=4242, char_mode='utf16')
        self.assertEqual(result, (True, 'sent_partial'))
        uia.assert_not_called()
        self.assertEqual(self.state['modes'], ['utf16'])
        self.assertEqual(self.state['sent'], ['你好'])
        self.assertEqual(self.state['clicks'], 1)
        self.assertEqual(self.state['clears'], 0)

    def test_background_utf16_strips_non_bmp_emoji_and_keeps_bmp_emoji(self):
        self.state.update(actual='utf16', foreground=9876, text='', sent=[], modes=[], clicks=0)
        self.assertEqual(
            bg.send('测试 🥺', chat='测试群', hwnd=4242, char_mode='utf16', strip_unencodable=True),
            (True, 'sent_partial'),
        )
        self.assertEqual(self.state['sent'], ['测试'])
        self.assertEqual(self.state['modes'], ['utf16'])
        self.assertEqual(self.state['clicks'], 1)

        self.state.update(actual='utf16', foreground=9876, text='', sent=[], modes=[], clicks=0)
        self.assertEqual(
            bg.send('测试 ✨', chat='测试群', hwnd=4242, char_mode='utf16', strip_unencodable=True),
            (True, 'sent'),
        )
        self.assertEqual(self.state['sent'], ['测试 ✨'])
        self.assertEqual(self.state['modes'], ['utf16'])
        self.assertEqual(self.state['clicks'], 1)

    def test_background_utf16_pure_emoji_or_strip_disabled_returns_unsupported_before_input(self):
        for payload, strip_flag in (('🐋', True), ('测试 🥺', False)):
            with self.subTest(payload=payload, strip=strip_flag):
                self.state.update(actual='utf16', foreground=9876, text='', sent=[], modes=[], clicks=0)
                self.assertEqual(
                    bg.send(payload, chat='测试群', hwnd=4242, char_mode='utf16', strip_unencodable=strip_flag),
                    (False, 'utf16_emoji_unsupported'),
                )
                self.assertEqual(self.state['modes'], [])
                self.assertEqual(self.state['sent'], [])
                self.assertEqual(self.state['text'], '')
                self.assertEqual(self.state['clicks'], 0)

    def test_partial_background_write_cannot_be_replaced_by_uia(self):
        self.state.update(actual='utf16', foreground=9876, uia_ok=True)

        def partial(*args, **kwargs):
            self.state['text'] = '鲸'
            raise OSError('fixture partial post')

        with patch.object(bg.WeChatSender, 'type_text', side_effect=partial) as typed, \
                patch.object(bg, '_uia_write', wraps=bg._uia_write) as uia:
            self.assertEqual(self.send(char_mode='utf16'), (False, 'input_dirty'))
        typed.assert_called_once()
        uia.assert_not_called()
        self.assertEqual(self.state['text'], '鲸')
        self.assertEqual(self.state['clicks'], 0)
        self.assertEqual(self.state['clears'], 0)

    def test_background_partial_readback_never_overwrites_pending_characters(self):
        self.state.update(actual='utf16', foreground=9876, short_first=True)
        self.assertEqual(self.send(char_mode='utf16'), (False, 'input_dirty'))
        self.assertEqual(self.state['text'], '鲸鲸测')
        self.assertEqual(self.state['modes'], ['utf16'])
        self.assertEqual(self.state['clicks'], 0)
        self.assertEqual(self.state['clears'], 0)

    def test_delayed_background_prefix_waits_for_the_original_write(self):
        self.state.update(actual='utf16', foreground=9876, uia_ok=True)
        original = bg.read_ui
        pending_reads = 5

        def lagged_read(hwnd):
            nonlocal pending_reads
            info = original(hwnd)
            if self.state['modes'] and pending_reads:
                pending_reads -= 1
                info['value'] = '鲸鲸'
            return info

        with patch.object(bg, 'read_ui', side_effect=lagged_read):
            self.assertEqual(self.send(char_mode='utf16'), (True, 'sent'))
        self.assertEqual(self.state['modes'], ['utf16'])
        self.assertEqual(self.state['sent'], ['鲸鲸测试'])
        self.assertEqual(self.state['clicks'], 1)
        self.assertEqual(self.state['clears'], 0)

    def test_background_legacy_uses_gbk_without_typing_a_probe(self):
        self.state.update(actual='gbk', foreground=9876, uia_ok=True)
        with patch.object(bg, '_detect_char_mode_by_version', return_value='gbk'):
            self.assertEqual(self.send(), (True, 'sent'))
        self.assertEqual(self.state['modes'], ['gbk'])
        self.assertEqual(self.state['probes'], [])
        self.assertEqual(self.state['sent'], ['鲸鲸测试'])

    def test_failed_recalibration_keeps_last_proven_mode(self):
        self.assertEqual(self.send(), (True, 'sent'))
        self.state.update(never_matches=True)
        self.assertEqual(self.send(), (False, 'content_mismatch'))
        self.assertEqual(bg._DETECTED_MODES[4242], 'gbk')

    def test_changing_draft_is_never_cleared_or_sent(self):
        self.state.update(actual='utf16', short_first=True, replace_while_reading=True)
        self.assertEqual(self.send(), (False, 'input_dirty'))
        self.assertEqual(self.state['clears'], 0)
        self.assertEqual(self.state['sent'], [])

    def test_user_can_finish_typing_before_first_read_without_losing_draft(self):
        self.state.update(actual='utf16', manual_draft=True)
        self.assertEqual(self.send(), (False, 'input_dirty'))
        self.assertEqual(self.state['text'], '用户刚输入的草稿')
        self.assertEqual(self.state['clears'], 0)
        self.assertEqual(self.state['sent'], [])

    def test_other_app_input_does_not_count_as_wechat_takeover(self):
        self.state.update(foreground=9876, other_app_input=True)
        self.assertEqual(self.send(), (True, 'sent'))
        self.assertEqual(self.state['modes'], ['utf16', 'gbk'])
        self.assertEqual(self.state['sent'], ['鲸鲸测试'])

    def test_switch_after_click_does_not_treat_another_chats_empty_input_as_confirmation(self):
        self.state.update(actual='utf16', switch_on_send=True)
        self.assertEqual(self.send(), (True, 'sent_unverified'))
        self.assertEqual(self.state['sent'], ['鲸鲸测试'])

    def test_failed_initial_probe_cleanup_never_requests_foreground_fallback(self):
        self.state['raise_on_clear'] = True
        with patch.object(bg, '_detect_char_mode_by_version', return_value='gbk'):
            self.assertEqual(self.send(), (False, 'input_dirty'))
        self.assertEqual(self.state['modes'], [])
        self.assertEqual(self.state['sent'], [])

    def test_gbk_unrepresentable_message_tries_verified_utf16_before_fallback(self):
        self.state['actual'] = 'utf16'
        self.assertEqual(bg.send('😀', chat='测试群', hwnd=4242, char_mode='gbk'), (True, 'sent'))
        self.assertEqual(self.state['probes'], ['utf16'])
        self.assertEqual(self.state['sent'], ['😀'])
        self.assertEqual(bg._DETECTED_MODES[4242], 'utf16')

    def test_unreadable_after_typing_does_not_guess_encoding_or_send(self):
        self.state['unreadable'] = True
        self.assertEqual(self.send(), (False, 'input_dirty'))
        self.assertEqual(self.state['clears'], 0)
        self.assertEqual(self.state['sent'], [])

    def test_probe_char_that_lands_late_is_still_cleared(self):
        # 现场日志：探测后回读到空框，紧接着收尾时字才落进来 → 探测字残留在框里，
        # 下一次发送直接 input_not_empty，这台机器就再也发不出去。
        self.state.update(actual='utf16', probe_lag=5)
        with patch.object(bg, '_detect_char_mode_by_version', return_value='gbk'):
            self.assertEqual(self.send(), (True, 'sent'))
        self.assertEqual(self.state['probes'], ['utf16'])
        self.assertEqual(self.state['sent'], ['鲸鲸测试'])
        self.assertEqual(self.state['text'], '')

    def test_user_activity_during_probe_preserves_ambiguous_draft(self):
        # 检测到输入活动后，即使仍是探测字，也无法排除用户删掉后重打了相同文字。
        self.state.update(actual='utf16', touch_during_probe=True)
        with patch.object(bg, '_detect_char_mode_by_version', return_value='gbk'):
            self.assertEqual(self.send(), (False, 'input_dirty'))
        self.assertEqual(self.state['probes'], ['utf16'])
        self.assertEqual(self.state['modes'], [])
        self.assertEqual(self.state['clears'], 0)
        self.assertEqual(self.state['sent'], [])
        self.assertEqual(self.state['text'], '鲸')

    def test_probe_that_writes_nothing_stops_after_user_activity(self):
        # 探测字没打进输入框（WM_CHAR 没落到控件里），用户这时又动了一下键鼠：
        # 即使输入框仍为空，也要尊重用户接管，不能继续写入或发送。
        self.state.update(actual='utf16', probe_lost=True, uia_ok=True)
        with patch.object(bg, '_detect_char_mode_by_version', return_value='gbk'):
            self.assertEqual(self.send(), (False, 'input_dirty'))
        self.assertEqual(self.state['sent'], [])
        self.assertEqual(self.state['clears'], 0)

    def test_existing_draft_is_preserved(self):
        self.state['text'] = '用户正在编辑的草稿'
        self.assertEqual(self.send(), (False, 'input_not_empty'))
        self.assertEqual(self.state['modes'], [])
        self.assertEqual(self.state['clears'], 0)
        self.assertEqual(self.state['text'], '用户正在编辑的草稿')

    def test_clear_failure_stops_without_appending_another_encoding(self):
        self.state['clear_ok'] = False
        self.assertEqual(self.send(), (False, 'input_dirty'))
        self.assertEqual(self.state['modes'], ['utf16'])
        self.assertEqual(self.state['sent'], [])

    def test_chat_switch_during_clear_never_types_into_other_chat(self):
        self.state['switch_on_clear'] = True
        self.assertEqual(self.send(), (False, 'input_dirty'))
        self.assertEqual(self.state['modes'], ['utf16'])
        self.assertEqual(self.state['sent'], [])

    def test_gbk_skipped_emoji_is_compared_against_actual_payload(self):
        self.assertEqual(bg.send('鲸鲸😀', chat='测试群', hwnd=4242, char_mode='gbk'), (True, 'sent_partial'))
        self.assertEqual(self.state['sent'], ['鲸鲸'])
        self.assertEqual(self.state['clears'], 0)

    def test_correct_utf16_sends_emoji_without_switching(self):
        self.state['actual'] = 'utf16'
        self.assertEqual(bg.send('鲸鲸😀', chat='测试群', hwnd=4242), (True, 'sent'))
        self.assertEqual(self.state['sent'], ['鲸鲸😀'])
        self.assertEqual(self.state['modes'], ['utf16'])

    def test_send_continues_when_previous_foreground_minimized_reveals_wechat(self):
        self.state.update(actual='utf16', foreground=9876, uia_ok=True)
        prev_dismissed = [False]
        cursor = [(100, 100)]
        created = []
        original_watch_cls = bg._ForegroundWatch
        original_type = bg.WeChatSender.type_text

        def make_watch(*args, **kwargs):
            watch = original_watch_cls(*args, **kwargs)
            created.append(watch)
            return watch

        def type_and_reveal_wechat(sender_self, *args, **kwargs):
            result = original_type(sender_self, *args, **kwargs)
            # 模拟写字瞬间用户把原前台窗口最小化，微信被动顶到前台并伴随鼠标抬起与晃动
            prev_dismissed[0] = True
            self.state['foreground'] = 4242
            self.state['input_tick'] += 1
            cursor[0] = (120, 130)
            if created:
                created[0]._observe()
            return result

        api = SimpleNamespace(
            IsIconic=lambda h: prev_dismissed[0] if h == 9876 else False,
            IsWindow=lambda _h: True,
            IsWindowVisible=lambda _h: True,
            GetForegroundWindow=lambda: self.state['foreground'],
            ShowWindow=Mock(),
            ShowWindowAsync=Mock(),
            SetForegroundWindow=Mock(),
        )
        with patch.object(bg, 'user32', api), \
                patch.object(bg, '_ForegroundWatch', side_effect=make_watch), \
                patch.object(bg, '_cursor_pos', side_effect=lambda: cursor[0]), \
                patch.object(bg, '_any_input_key_down', return_value=False), \
                patch.object(bg.WeChatSender, 'type_text', type_and_reveal_wechat):
            self.assertEqual(self.send(char_mode='utf16'), (True, 'sent'))
        self.assertEqual(self.state['sent'], ['鲸鲸测试'])
        self.assertTrue(created and created[0].ignore_pointer_only)
        api.SetForegroundWindow.assert_not_called()

    def test_send_stops_when_user_types_after_passive_reveal(self):
        self.state.update(actual='utf16', foreground=9876, uia_ok=True)
        prev_dismissed = [False]
        cursor = [(100, 100)]
        created = []
        original_watch_cls = bg._ForegroundWatch
        original_type = bg.WeChatSender.type_text
        original_read = bg.read_ui
        typed_in_wechat = [False]

        def make_watch(*args, **kwargs):
            watch = original_watch_cls(*args, **kwargs)
            created.append(watch)
            return watch

        def type_and_reveal_wechat(sender_self, *args, **kwargs):
            result = original_type(sender_self, *args, **kwargs)
            prev_dismissed[0] = True
            self.state['foreground'] = 4242
            self.state['input_tick'] += 1
            if created:
                created[0]._observe()
            return result

        def read_with_followup_input(hwnd):
            info = original_read(hwnd)
            if prev_dismissed[0] and not typed_in_wechat[0]:
                typed_in_wechat[0] = True
                # 微信已经在前台后用户按下了键盘/点击（光标未动但输入时间戳再次推进）
                self.state['input_tick'] += 1
            return info

        api = SimpleNamespace(
            IsIconic=lambda h: prev_dismissed[0] if h == 9876 else False,
            IsWindow=lambda _h: True,
            IsWindowVisible=lambda _h: True,
            GetForegroundWindow=lambda: self.state['foreground'],
            ShowWindow=Mock(),
            ShowWindowAsync=Mock(),
            SetForegroundWindow=Mock(),
        )
        with patch.object(bg, 'user32', api), \
                patch.object(bg, '_ForegroundWatch', side_effect=make_watch), \
                patch.object(bg, '_cursor_pos', side_effect=lambda: cursor[0]), \
                patch.object(bg, '_any_input_key_down', return_value=False), \
                patch.object(bg.WeChatSender, 'type_text', type_and_reveal_wechat), \
                patch.object(bg, 'read_ui', side_effect=read_with_followup_input):
            self.assertEqual(self.send(char_mode='utf16'), (False, 'input_dirty'))
        self.assertEqual(self.state['sent'], [])
        self.assertEqual(self.state['clicks'], 0)

    def test_tree_collapse_after_typing_rematerializes_and_completes_send(self):
        # 复现 4.2.1.57 后台 WM_CHAR 写完后控件树塌缩成空壳：
        # 以前回读直接按 chat_mismatch 退出并丢下草稿，现在应静默重物化一次并完成发送。
        self.state.update(actual='utf16', foreground=9876)
        original_read = bg.read_ui
        collapsed = [False]
        post_type_ensures = []

        def fake_read(hwnd):
            if self.state['modes'] and not collapsed[0]:
                collapsed[0] = True
                return dict(nodes=[1], edit=None, value=None, send_xy=None,
                            send_button=None, chat=None)
            return original_read(hwnd)

        def fake_ensure(hwnd, *args, **kwargs):
            if self.state['modes']:
                post_type_ensures.append((hwnd, kwargs))
            return original_read(hwnd)

        with patch.object(bg, 'read_ui', side_effect=fake_read), \
                patch.object(bg, '_ensure_tree', side_effect=fake_ensure):
            self.assertEqual(self.send(char_mode='utf16'), (True, 'sent'))
        self.assertEqual(self.state['sent'], ['鲸鲸测试'])
        self.assertEqual(self.state['text'], '')
        self.assertEqual(self.state['clicks'], 1)
        self.assertEqual(len(post_type_ensures), 1)
        self.assertEqual(post_type_ensures[0][1].get('unhide'), False)
        self.assertEqual(post_type_ensures[0][1].get('want_edit'), True)
        self.assertEqual(post_type_ensures[0][1].get('wake'), False)

    def test_tree_collapse_after_typing_unrecovered_returns_input_dirty_not_chat_mismatch(self):
        self.state.update(actual='utf16', foreground=9876)
        original_read = bg.read_ui
        shell = dict(nodes=[1], edit=None, value=None, send_xy=None,
                     send_button=None, chat=None)
        post_type_ensures = []
        logs = []

        def fake_read(hwnd):
            if self.state['modes']:
                return dict(shell)
            return original_read(hwnd)

        def fake_ensure(hwnd, *args, **kwargs):
            if self.state['modes']:
                post_type_ensures.append(kwargs)
                return dict(shell)
            return original_read(hwnd)

        with patch.object(bg, 'read_ui', side_effect=fake_read), \
                patch.object(bg, '_ensure_tree', side_effect=fake_ensure):
            self.assertEqual(self.send(char_mode='utf16', log=logs.append), (False, 'input_dirty'))
        # 控件树无法恢复时最多尝试补物化一次，不能循环写 gate，也不能误报 chat_mismatch。
        self.assertEqual(len(post_type_ensures), 1)
        self.assertEqual(self.state['clicks'], 0)
        self.assertEqual(self.state['text'], '鲸鲸测试')
        self.assertTrue(any('节点数=1' in line for line in logs))

    def test_real_chat_switch_after_typing_still_returns_chat_mismatch_without_rematerialize(self):
        self.state.update(actual='utf16', foreground=9876)
        original_read = bg.read_ui
        post_type_ensures = []
        logs = []

        def fake_read(hwnd):
            info = original_read(hwnd)
            if self.state['modes']:
                info['chat'] = '另一个群'
            return info

        def fake_ensure(hwnd, *args, **kwargs):
            if self.state['modes']:
                post_type_ensures.append(kwargs)
            return original_read(hwnd)

        with patch.object(bg, 'read_ui', side_effect=fake_read), \
                patch.object(bg, '_ensure_tree', side_effect=fake_ensure):
            self.assertEqual(self.send(char_mode='utf16', log=logs.append), (False, 'chat_mismatch'))
        self.assertEqual(post_type_ensures, [])
        self.assertEqual(self.state['clicks'], 0)
        self.assertTrue(any('打字后会话变化' in line for line in logs))

    def test_tree_collapse_on_final_read_before_submit_rematerializes_and_completes_send(self):
        self.state.update(actual='utf16', foreground=9876)
        original_read = bg.read_ui
        post_reads = [0]
        post_type_ensures = []

        def fake_read(hwnd):
            if self.state['modes']:
                post_reads[0] += 1
                # 第 1 次在 _read_typed_composer 正常通过；第 2 次在提交前复核时模拟控件树塌缩。
                if post_reads[0] == 2:
                    return dict(nodes=[1], edit=None, value=None, send_xy=None,
                                send_button=None, chat=None)
            return original_read(hwnd)

        def fake_ensure(hwnd, *args, **kwargs):
            if self.state['modes']:
                post_type_ensures.append(kwargs)
            return original_read(hwnd)

        with patch.object(bg, 'read_ui', side_effect=fake_read), \
                patch.object(bg, '_ensure_tree', side_effect=fake_ensure):
            self.assertEqual(self.send(char_mode='utf16'), (True, 'sent'))
        self.assertEqual(self.state['sent'], ['鲸鲸测试'])
        self.assertEqual(self.state['clicks'], 1)
        self.assertEqual(len(post_type_ensures), 1)
        self.assertEqual(post_type_ensures[0].get('unhide'), False)
        self.assertEqual(post_type_ensures[0].get('wake'), False)

    def test_transient_missing_edit_with_live_tree_retries_without_gate_rematerialize(self):
        self.state.update(actual='utf16', foreground=9876)
        original_read = bg.read_ui
        missing_reads = [2]
        post_type_ensures = []

        def fake_read(hwnd):
            if self.state['modes'] and missing_reads[0] > 0:
                missing_reads[0] -= 1
                return dict(nodes=[1] * 80, edit=None, value=None, send_xy=None,
                            send_button=None, chat=None)
            return original_read(hwnd)

        def fake_ensure(hwnd, *args, **kwargs):
            if self.state['modes']:
                post_type_ensures.append(kwargs)
            return original_read(hwnd)

        with patch.object(bg, 'read_ui', side_effect=fake_read), \
                patch.object(bg, '_ensure_tree', side_effect=fake_ensure):
            self.assertEqual(self.send(char_mode='utf16'), (True, 'sent'))
        self.assertEqual(self.state['sent'], ['鲸鲸测试'])
        self.assertEqual(self.state['clicks'], 1)
        # 树节点仍充足（>= MIN_NODES）只是重建瞬态缺 edit，重读即可，不必写 gate 字节。
        self.assertEqual(post_type_ensures, [])

    def test_minimized_or_takeover_after_typing_never_rematerializes_and_logs_reason(self):
        # 1. 打字后窗口被最小化且树空壳：绝不补物化，直接按 input_dirty 退出并记明原因
        self.state.update(actual='utf16', foreground=9876)
        original_read = bg.read_ui
        post_type_ensures = []
        logs = []

        def fake_read(hwnd):
            if self.state['modes']:
                return dict(nodes=[1], edit=None, value=None, send_xy=None,
                            send_button=None, chat=None)
            return original_read(hwnd)

        def fake_ensure(hwnd, *args, **kwargs):
            if self.state['modes']:
                post_type_ensures.append(kwargs)
            return original_read(hwnd)

        with patch.object(bg.user32, 'IsIconic', side_effect=lambda _: bool(self.state['modes'])), \
                patch.object(bg, 'read_ui', side_effect=fake_read), \
                patch.object(bg, '_ensure_tree', side_effect=fake_ensure):
            self.assertEqual(self.send(char_mode='utf16', log=logs.append), (False, 'input_dirty'))
        self.assertEqual(post_type_ensures, [])
        self.assertEqual(self.state['clicks'], 0)
        self.assertTrue(any('最小化' in line for line in logs))

        # 2. 写完正文并在提交前触发用户接管：不点击发送，且在日志里记清接管原因
        self.state.update(actual='utf16', foreground=4242, text='', sent=[], modes=[], clicks=0)
        logs = []
        takeover = [False]
        post_reads = [0]

        def read_then_takeover(hwnd):
            info = original_read(hwnd)
            if self.state['modes']:
                post_reads[0] += 1
                if post_reads[0] >= 2:
                    takeover[0] = True
            return info

        class Watch:
            changed = True
            started_input = 123
            ignore_pointer_only = True

            def start(self):
                pass

            @property
            def active_user_takeover(self):
                return takeover[0]

            @property
            def user_takeover(self):
                return takeover[0]

        class Scope:
            def __enter__(self):
                return Watch()

            def __exit__(self, *_args):
                return False

        with patch.object(bg, '_restore_minimized', lambda *_a, **_kw: Scope()), \
                patch.object(bg, 'read_ui', side_effect=read_then_takeover):
            self.assertEqual(self.send(char_mode='utf16', log=logs.append), (False, 'input_dirty'))
        self.assertEqual(self.state['clicks'], 0)
        self.assertEqual(self.state['sent'], [])
        self.assertTrue(any('用户接管' in line for line in logs))


class PausedChatTests(unittest.TestCase):
    """连续发送失败只停一会儿，不再永久跳过会话。"""

    def build(self):
        from bridge_ast import init, load_function
        clock = {'now': 1000.0}
        env = dict(dead_chats=set(), dead_chat_until={}, log=Mock(),
                   safe_name=lambda v: v,
                   time=SimpleNamespace(time=lambda: clock['now']))
        init(env)
        load_function('chat_paused', env)
        load_function('pause_chat', env)
        return env, clock

    def test_failed_chat_is_retried_after_cooldown(self):
        env, clock = self.build()
        env['pause_chat']('peer', 'Peer')
        self.assertTrue(env['chat_paused']('peer'))
        clock['now'] += 299
        self.assertTrue(env['chat_paused']('peer'))
        clock['now'] += 2
        self.assertFalse(env['chat_paused']('peer'))

    def test_removed_group_stays_stopped(self):
        env, clock = self.build()
        env['dead_chats'].add('group')
        clock['now'] += 10 ** 6
        self.assertTrue(env['chat_paused']('group'))


class DirtyDraftPipelineTests(unittest.TestCase):
    def test_bridge_does_not_fall_back_or_disable_chat_after_dirty_draft(self):
        # 只提取发送闭包，避开 main 的真实微信连接；执行的仍是实际桥接代码。
        from bridge_ast import init, load_chat_name_helpers, load_function
        for reason in ('input_dirty', 'residue_left', 'input_not_empty', 'content_mismatch'):
            with self.subTest(reason=reason):
                draft_error = type('DraftDirtyError', (RuntimeError,), {})
                fallback = Mock(side_effect=AssertionError('不能进入会抢前台的下一条发送通道'))
                env = dict(time=time, BACKGROUND_SEND=True, BG_SEND={'enabled': True},
                    BG_STATS=dict(disabled=False, cooldownUntil=0, tried=0),
                    _bg_hwnd=lambda: 4242, log=Mock(), log_error=Mock(),
                    DraftDirtyError=draft_error, ChatIdentityError=type('ChatIdentityError', (RuntimeError,), {}),
                    dead_chats=set(), dead_chat_until={}, fail_streak={}, account_send_allowed=lambda *a: True,
                    chat_paused=lambda u: u in env['dead_chats'],
                    send_policy_allows=lambda *a: True,
                    sticker_quarantine_allows=lambda *a: True, send_lock=nullcontext(),
                    _SendStateScope=lambda n: nullcontext(), STICKER_TEST_ON=False,
                    SEND_STATE={}, gui=None, WeChatGUI=fallback)
                module = SimpleNamespace(configure=Mock(), send=Mock(return_value=(False, reason)))
                with patch.dict(sys.modules, {'bg_sender': module}):
                    init(env)
                    load_chat_name_helpers(env)
                    load_function('bg_send', env)
                    load_function('send_text', env)
                    self.assertFalse(env['send_text']('测试正文', '测试群'))
                fallback.assert_not_called()
                self.assertEqual(env['dead_chats'], set())
                self.assertEqual(env['fail_streak'], {})
                messages = '\n'.join(str(call.args[0]) for call in env['log_error'].call_args_list)
                self.assertNotIn('草稿或正文校验失败', messages)
                events = '\n'.join(str(call.args[0]) for call in env['log'].call_args_list)
                self.assertIn('stage=background result=failed reason=' + reason, events)

    def test_utf16_emoji_unsupported_is_safe_before_input(self):
        from bridge_ast import init, load_chat_name_helpers, load_function
        from send_attempt import logical_operation
        env = dict(time=time, BACKGROUND_SEND=True, BG_SEND={'enabled': True, 'fallback': True},
            BG_STATS=dict(disabled=False, cooldownUntil=0, tried=0, ok=0, treeFails=0),
            _bg_hwnd=lambda: 4242, log=Mock(), log_warn=Mock(), log_error=Mock(),
            log_throttled=Mock(),
            DraftDirtyError=type('DraftDirtyError', (RuntimeError,), {}),
            ChatIdentityError=type('ChatIdentityError', (RuntimeError,), {}),
            aliases_for=lambda _u, d: [d], db=SimpleNamespace(account='acc', wxid='wxid_me'),
            sessions=None)
        module = SimpleNamespace(configure=Mock(), send=Mock(return_value=(False, 'utf16_emoji_unsupported')))
        with patch.dict(sys.modules, {'bg_sender': module}):
            init(env)
            load_chat_name_helpers(env)
            load_function('bg_send', env)
            with logical_operation(1) as op:
                self.assertFalse(env['bg_send']('🐋', '测试群'))
                self.assertEqual(op.result.status, 'not_sent')
                self.assertEqual(op.result.reason, 'utf16_emoji_unsupported')
                self.assertFalse(op.effect_started)


class InputChannelTests(unittest.TestCase):
    def test_uia_value_pattern_is_preferred_when_wechat_already_has_focus(self):
        edit = Mock()
        sender = SimpleNamespace(hwnd=4242, type_text=Mock())
        bg._UIA_WRITE_LOGGED.clear()
        with patch.object(bg.user32, 'GetForegroundWindow', return_value=4242):
            ok, skipped = bg._type_text(sender, edit, '鲸鲸测试', mode='utf16', log=Mock())
        self.assertTrue(ok)
        self.assertEqual(skipped, [])
        edit.GetValuePattern.return_value.SetValue.assert_called_once_with('鲸鲸测试')
        sender.type_text.assert_not_called()

    def test_wm_char_is_used_when_value_pattern_fails(self):
        edit = Mock()
        edit.GetValuePattern.side_effect = RuntimeError('no ValuePattern')
        sender = SimpleNamespace(hwnd=4242, type_text=Mock(return_value=(True, [])))
        bg._UIA_WRITE_LOGGED.clear()
        with patch.object(bg.user32, 'GetForegroundWindow', return_value=4242):
            ok, _skipped = bg._type_text(sender, edit, '鲸鲸测试', mode='utf16', log=Mock())
        self.assertTrue(ok)
        sender.type_text.assert_called_once()

    def test_unknown_foreground_does_not_attempt_setvalue_or_clear(self):
        sender = SimpleNamespace(hwnd=4242, type_text=Mock(return_value=(True, [])))
        edit = Mock()
        with patch.object(bg.user32, 'GetForegroundWindow', return_value=0), \
                patch.object(bg, '_composer_value', return_value='部分内容'), patch.object(bg.time, 'sleep'):
            self.assertEqual(bg._type_text(sender, edit, '中文', mode='utf16'), (True, []))
            self.assertFalse(bg._clear_composer(4242, edit))
        edit.GetValuePattern.assert_not_called()
        sender.type_text.assert_called_once()

    def test_foreground_setvalue_exception_does_not_append_wm_char(self):
        sender = SimpleNamespace(hwnd=4242, type_text=Mock(return_value=(True, [])))
        edit = Mock()
        edit.GetValuePattern.return_value.SetValue.side_effect = OSError('unknown write result')
        with patch.object(bg.user32, 'GetForegroundWindow', return_value=4242):
            with self.assertRaises(OSError):
                bg._type_text(sender, edit, '中文', mode='utf16')
        sender.type_text.assert_not_called()

    def test_open_chat_refuses_fuzzy_row_and_lets_search_channel_handle_it(self):
        clicked = []
        sender = SimpleNamespace(hwnd=4242, click_screen=lambda *xy: clicked.append(xy))
        ctrl = SimpleNamespace(BoundingRectangle=SimpleNamespace(left=0, top=0, right=200, bottom=40))
        info = dict(nodes=[1] * 200, edit=object(), value='', send_xy=(1, 2),
                    chat='另一个群', rows=[('群A2', ctrl)], tabs=[])
        with patch.object(bg, 'read_ui', return_value=info):
            self.assertFalse(bg.open_chat(sender, ['群A'], log=Mock()))
        self.assertEqual(clicked, [])

    def test_default_group_row_accepts_full_member_set_in_wechat_order(self):
        try:
            from send_attempt import logical_operation
        except ImportError:
            from bridge.send_attempt import logical_operation
        sender = SimpleNamespace(hwnd=4242, click_screen=Mock())
        ctrl = SimpleNamespace(BoundingRectangle=SimpleNamespace(left=0, top=0, right=200, bottom=40))
        info = dict(nodes=[1] * 200, edit=object(), value='', send_xy=(1, 2),
                    chat='别的群', rows=[('小雨、小林', ctrl), ('小雨、小林、小文', ctrl)], tabs=[])
        with logical_operation() as operation:
            operation.bind_identity('12345@chatroom')
            with patch.object(bg, 'read_ui', side_effect=[info, dict(info, chat='小雨、小林')]), \
                    patch.object(bg.time, 'sleep'):
                self.assertTrue(bg.open_chat(sender, ['小林、小雨'], log=Mock()))
        sender.click_screen.assert_called_once_with(100, 20)

    def test_default_group_row_rejects_two_matching_rows(self):
        try:
            from send_attempt import logical_operation
        except ImportError:
            from bridge.send_attempt import logical_operation
        sender = SimpleNamespace(hwnd=4242, click_screen=Mock())
        info = dict(nodes=[1] * 200, edit=object(), value='', send_xy=(1, 2),
                    chat='小雨、小林', rows=[('小雨、小林', Mock()), ('小林、小雨', Mock())], tabs=[])
        with logical_operation() as operation:
            operation.bind_identity('12345@chatroom')
            with patch.object(bg, 'read_ui', return_value=info):
                self.assertFalse(bg.open_chat(sender, ['小林、小雨'], log=Mock()))
            self.assertEqual(operation.result.status, 'identity_mismatch')
        sender.click_screen.assert_not_called()

    def test_tree_shell_wakes_before_running_spi_or_gate(self):
        shell = dict(nodes=[1], edit=None, value=None, send_xy=None, chat=None, rows=[], tabs=[])
        healthy = dict(nodes=[1] * 200, edit=object(), value='', send_xy=(1, 2),
                       chat='测试群', rows=[], tabs=[])
        with patch.object(bg, 'read_ui', side_effect=[shell, healthy]), \
                patch.object(bg, '_wake_with_hotkey', return_value=True) as wake, \
                patch.object(bg._ScreenReader, 'enable') as enable:
            info = bg._ensure_tree(4242, wake=True)
        self.assertEqual(len(info['nodes']), 200)
        wake.assert_called_once()
        enable.assert_not_called()

    def test_readable_minimized_tree_is_restored_before_return(self):
        healthy = dict(nodes=[1] * 76, edit=object(), value='', send_xy=(1, 2),
                       chat='测试群', rows=[], tabs=[])
        with patch.object(bg, 'read_ui', return_value=healthy), \
                patch.object(bg.user32, 'IsIconic', return_value=True), \
                patch.object(bg.user32, 'IsWindowVisible', return_value=True), \
                patch.object(bg.user32, 'GetForegroundWindow', return_value=123), \
                patch.object(bg.user32, 'ShowWindow') as show, \
                patch.object(bg.time, 'sleep'):
            self.assertIs(bg._ensure_tree(4242), healthy)
        show.assert_called_once_with(4242, bg.SW_SHOWNOACTIVATE)

    def test_missing_native_value_is_not_an_empty_input(self):
        edit = SimpleNamespace(AutomationId=bg.CHAT_INPUT_AID, Name='测试群',
                               GetValuePattern=lambda: SimpleNamespace(Value=None))
        with patch.object(bg, '_uia', return_value=SimpleNamespace(ControlFromHandle=lambda _hwnd: object())), \
                patch.object(bg, '_descendants', return_value=[edit]):
            self.assertIsNone(bg.read_ui(4242)['value'])

    def test_tree_shell_stays_quiet_when_wake_is_disabled(self):
        shell = dict(nodes=[1], edit=None, value=None, send_xy=None, chat=None, rows=[], tabs=[])
        with patch.object(bg, 'read_ui', return_value=shell), \
                patch.object(bg, '_wake_with_hotkey') as wake, \
                patch.object(bg.user32, 'IsWindowVisible', return_value=True), \
                patch.object(bg.user32, 'IsIconic', return_value=False), \
                patch.object(bg._ScreenReader, 'enable', return_value=True), \
                patch.object(bg, '_gate_pulse', return_value=False), \
                patch.object(bg.time, 'sleep', lambda _s: None):
            bg._ensure_tree(4242, wake=False)
        wake.assert_not_called()

    def test_screen_reader_write_checks_flags_and_readback(self):
        calls = []
        state = {'value': 0, 'set_ok': True, 'get_ok': True, 'last_error': 0}

        def spi(action, ui, param, flags):
            calls.append((action, ui, param.value if hasattr(param, 'value') else param, flags))
            if action == bg.SPI_SETSCREENREADER:
                if state['set_ok']:
                    # Win32 SPI_SETSCREENREADER 通过 uiParam 生效，pvParam 应为 NULL
                    state['value'] = 1 if ui else 0
                return state['set_ok']
            if action == bg.SPI_GETSCREENREADER:
                if not state['get_ok']:
                    return False
                ctypes.cast(param, ctypes.POINTER(ctypes.c_uint))[0] = state['value']
                return True
            return False

        with patch.object(bg.user32, 'SystemParametersInfoW', side_effect=spi), \
                patch.object(bg.ctypes, 'get_last_error', side_effect=lambda: state['last_error']), \
                patch.object(bg._ScreenReader, '_on', False), \
                patch.object(bg._ScreenReader, '_prev', 0), \
                patch.object(bg._ScreenReader, '_verified', False), \
                patch.object(bg._ScreenReader, '_last_error', 'stale error'):
            self.assertTrue(bg._ScreenReader._set(True))
            self.assertEqual(bg._ScreenReader._last_error, '')
            set_call = [c for c in calls if c[0] == bg.SPI_SETSCREENREADER][-1]
            self.assertEqual(set_call[1], 1)
            self.assertIsNone(set_call[2])
            self.assertEqual(set_call[3], bg.SPIF_UPDATEINIFILE | bg.SPIF_SENDCHANGE)

            # _set(False) 同样通过 uiParam=0, pvParam=None 还原
            self.assertTrue(bg._ScreenReader._set(False))
            off_call = [c for c in calls if c[0] == bg.SPI_SETSCREENREADER][-1]
            self.assertEqual(off_call[1], 0)
            self.assertIsNone(off_call[2])
            self.assertEqual(off_call[3], bg.SPIF_UPDATEINIFILE | bg.SPIF_SENDCHANGE)

            # SPI_GETSCREENREADER 返回 False 时不可把未核验的读回当成成功
            state['get_ok'] = False
            self.assertFalse(bg._ScreenReader._set(True))
            self.assertTrue(bg._ScreenReader._last_error)

    def test_screen_reader_enable_retries_after_failure_and_skips_restore(self):
        calls = []
        state = {'value': 0, 'allow_write': False}

        def spi(action, ui, param, flags):
            calls.append((action, ui, param.value if hasattr(param, 'value') else param, flags))
            if action == bg.SPI_SETSCREENREADER:
                if state['allow_write']:
                    state['value'] = 1 if ui else 0
                return True
            if action == bg.SPI_GETSCREENREADER:
                ctypes.cast(param, ctypes.POINTER(ctypes.c_uint))[0] = state['value']
                return True
            return False

        with patch.object(bg.user32, 'SystemParametersInfoW', side_effect=spi), \
                patch.object(bg._ScreenReader, '_on', False), \
                patch.object(bg._ScreenReader, '_prev', 0), \
                patch.object(bg._ScreenReader, '_verified', False), \
                patch.object(bg._ScreenReader, '_last_error', ''):
            # 第一次开启失败（读回仍为 0）：不置 _on，restore 不写回系统参数
            self.assertFalse(bg._ScreenReader.enable())
            self.assertFalse(bg._ScreenReader._on)
            self.assertEqual(bg._ScreenReader._last_error, '读回值=0')
            calls.clear()
            bg._ScreenReader.restore()
            self.assertEqual(calls, [])

            # 第二次允许生效后应重新尝试而非永久复用失败缓存
            state['allow_write'] = True
            self.assertTrue(bg._ScreenReader.enable())
            self.assertTrue(bg._ScreenReader._on)
            self.assertEqual(bg._ScreenReader._last_error, '')
            set_calls = [c for c in calls if c[0] == bg.SPI_SETSCREENREADER]
            self.assertEqual(len(set_calls), 1)
            self.assertEqual(set_calls[0][1], 1)
            self.assertIsNone(set_calls[0][2])

            # 成功开启后再调用 enable 复用缓存；restore 按 _prev=0 还原
            calls.clear()
            self.assertTrue(bg._ScreenReader.enable())
            self.assertEqual(calls, [])
            bg._ScreenReader.restore()
            self.assertFalse(bg._ScreenReader._on)
            self.assertEqual(state['value'], 0)
            off_calls = [c for c in calls if c[0] == bg.SPI_SETSCREENREADER]
            self.assertEqual(len(off_calls), 1)
            self.assertEqual(off_calls[0][1], 0)
            self.assertIsNone(off_calls[0][2])

    def test_screen_reader_restore_preserves_existing_enabled_state(self):
        state = {'value': 1}
        calls = []

        def spi(action, ui, param, _flags):
            calls.append((action, ui))
            if action == bg.SPI_SETSCREENREADER:
                state['value'] = 1 if ui else 0
                return True
            if action == bg.SPI_GETSCREENREADER:
                ctypes.cast(param, ctypes.POINTER(ctypes.c_uint))[0] = state['value']
                return True
            return False

        with patch.object(bg.user32, 'SystemParametersInfoW', side_effect=spi), \
                patch.object(bg._ScreenReader, '_on', False), \
                patch.object(bg._ScreenReader, '_prev', 0), \
                patch.object(bg._ScreenReader, '_verified', False), \
                patch.object(bg._ScreenReader, '_last_error', ''):
            self.assertTrue(bg._ScreenReader.enable())
            self.assertEqual(bg._ScreenReader._prev, 1)
            bg._ScreenReader.restore()
            self.assertEqual(state['value'], 1)
            self.assertEqual([c for c in calls if c[0] == bg.SPI_SETSCREENREADER][-1][1], 1)

    def test_enable_screen_reader_helper_delegates_to_screen_reader(self):
        logs = []
        self.assertIn('enable_screen_reader', bg.__all__)
        with patch.object(bg._ScreenReader, 'enable', return_value=False) as enable, \
                patch.object(bg._ScreenReader, '_last_error', '读回值=0'):
            self.assertFalse(bg.enable_screen_reader(log=logs.append))
        enable.assert_called_once_with()
        self.assertTrue(any('SPI_SETSCREENREADER 未生效（读回值=0）' in line for line in logs))

    def test_screen_reader_unknown_prev_skips_restore_write(self):
        calls = []
        state = {'value': 1, 'get_count': 0}

        def spi(action, ui, param, _flags):
            calls.append((action, ui))
            if action == bg.SPI_SETSCREENREADER:
                state['value'] = 1 if ui else 0
                return True
            if action == bg.SPI_GETSCREENREADER:
                state['get_count'] += 1
                # 第 1 次读取原状态失败，第 2 次 _set(True) 读回校验成功
                if state['get_count'] == 1:
                    return False
                ctypes.cast(param, ctypes.POINTER(ctypes.c_uint))[0] = state['value']
                return True
            return False

        with patch.object(bg.user32, 'SystemParametersInfoW', side_effect=spi), \
                patch.object(bg._ScreenReader, '_on', False), \
                patch.object(bg._ScreenReader, '_prev', 0), \
                patch.object(bg._ScreenReader, '_verified', False), \
                patch.object(bg._ScreenReader, '_last_error', ''):
            self.assertTrue(bg._ScreenReader.enable())
            self.assertTrue(bg._ScreenReader._on)
            self.assertIsNone(bg._ScreenReader._prev)
            calls.clear()
            bg._ScreenReader.restore()
            self.assertFalse(bg._ScreenReader._on)
            # 原状态未知时退出不得盲目写回 0，避免误关用户已有读屏软件
            self.assertEqual([c for c in calls if c[0] == bg.SPI_SETSCREENREADER], [])

    def test_shell_tree_controlled_wake_respects_allow_wake_and_watch_order(self):
        shell = dict(nodes=[1], edit=None, value=None, send_xy=None, chat=None, rows=[], tabs=[])
        healthy = dict(nodes=[1] * 200, edit=object(), value='', send_xy=(1, 2),
                       chat='测试群', rows=[], tabs=[])
        for label, ensure_results, allow_wake, takeover, expect_wakes, expect_events, expect_reason in [
            ('silent_success_no_wake', [healthy], True, False, [False], ['watch', 'ensure:False'], 'chat_not_found'),
            ('shell_allow_wake', [shell, shell], True, False, [False, True],
             ['watch', 'ensure:False', 'close', 'ensure:True', 'restart'], 'tree_not_ready'),
            ('shell_takeover_skips_wake', [shell], True, True, [False],
             ['watch', 'ensure:False'], 'foreground_changed'),
            ('shell_no_wake', [shell], False, False, [False],
             ['watch', 'ensure:False'], 'tree_not_ready'),
        ]:
            with self.subTest(label=label):
                events = []
                wakes = []
                it = iter(ensure_results)
                watch = SimpleNamespace(
                    ignore_pointer_only=False,
                    minimize_on_exit=True,
                    changed=False,
                    user_takeover=takeover,
                    active_user_takeover=takeover,
                    start=lambda: events.append('watch'),
                    close=lambda: events.append('close'),
                    restart=lambda: events.append('restart'),
                )

                def fake_ensure(hwnd, log=None, unhide=True, want_edit=False, wake=True):
                    events.append(f'ensure:{wake}')
                    wakes.append(wake)
                    return next(it)

                class FakeRestore:
                    def __enter__(self):
                        return watch

                    def __exit__(self, *args):
                        return False

                with patch.object(bg, '_WriteGuard', return_value=nullcontext()), \
                        patch.object(bg, '_restore_minimized', return_value=FakeRestore()), \
                        patch.object(bg, '_running_wechat_version', return_value=(4, 2, 1, 57)), \
                        patch.object(bg, 'read_ui', return_value=shell), \
                        patch.object(bg, '_ensure_tree', side_effect=fake_ensure), \
                        patch.object(bg, 'open_chat', return_value=False), \
                        patch.object(bg.user32, 'IsIconic', return_value=False), \
                        patch.object(bg.user32, 'IsWindowVisible', return_value=True):
                    ok, reason = bg.send('你好', chat=['测试群'], hwnd=4242, unhide=True,
                                         allow_legacy_invoke=not allow_wake, allow_wake=allow_wake)
                self.assertEqual((ok, reason), (False, expect_reason))
                self.assertEqual(wakes, expect_wakes)
                self.assertEqual(events, expect_events)

    def test_foreground_watch_restart_preserves_changed_and_resamples_input(self):
        tick = {'val': 10}
        fg = {'val': 100}
        with patch.object(bg, '_last_input_tick', side_effect=lambda: tick['val']), \
                patch.object(bg, '_foreground_hwnd', side_effect=lambda: fg['val']), \
                patch.object(bg, '_cursor_pos', return_value=(1, 1)):
            watch = bg._ForegroundWatch(4242)
            watch.start()
            watch.changed = True
            watch.user_input = True
            watch.takeover = True
            watch.active_input = True
            watch.active_takeover = True
            # 模拟热键唤醒产生输入并切到微信前台
            tick['val'] = 25
            fg['val'] = 4242
            watch.restart()
            try:
                self.assertFalse(watch.stop.is_set())
                self.assertTrue(watch.changed)
                self.assertEqual(watch.started_input, 25)
                self.assertFalse(watch.user_input)
                self.assertFalse(watch.takeover)
                self.assertFalse(watch.active_input)
                self.assertFalse(watch.active_takeover)
            finally:
                watch.close()

    def test_wake_with_hotkey_prefers_top_level_uia_boot(self):
        top_boot = SimpleNamespace(wake_by_hotkey=Mock(return_value=True))
        pkg_boot = SimpleNamespace(wake_by_hotkey=Mock(return_value=False))
        with patch.dict(sys.modules, {'uia_boot': top_boot, 'bridge.uia_boot': pkg_boot}):
            self.assertTrue(bg._wake_with_hotkey(4242))
        top_boot.wake_by_hotkey.assert_called_once()
        pkg_boot.wake_by_hotkey.assert_not_called()


    def test_type_text_logs_background_wm_char_separately_from_setvalue_failure(self):
        sender = SimpleNamespace(hwnd=4242, type_text=Mock(return_value=(True, [])))
        edit = object()
        bg._UIA_WRITE_LOGGED.discard(4242)
        self.addCleanup(bg._UIA_WRITE_LOGGED.discard, 4242)

        # 1. 微信在后台：不尝试 SetValue，也不报“不可用”
        logs = []
        with patch.object(bg, '_has_foreground', return_value=False), \
                patch.object(bg, '_uia_write') as uia_write:
            self.assertEqual(bg._type_text(sender, edit, '测试', mode='utf16', log=logs.append), (True, []))
        uia_write.assert_not_called()
        self.assertTrue(any('当前微信在后台，使用 WM_CHAR 发送' in line for line in logs))
        self.assertFalse(any('UIA SetValue 不可用' in line for line in logs))

        # 2. 微信在前台且 SetValue 成功
        logs = []
        with patch.object(bg, '_has_foreground', return_value=True), \
                patch.object(bg, '_uia_write', return_value=True):
            self.assertEqual(bg._type_text(sender, edit, '测试', mode='utf16', log=logs.append), (True, []))
        self.assertTrue(any('打字通道 = UIA SetValue' in line for line in logs))

        # 3. 微信在前台但 SetValue 真失败：保留回退警告并走 WM_CHAR
        logs = []
        with patch.object(bg, '_has_foreground', return_value=True), \
                patch.object(bg, '_uia_write', return_value=False):
            self.assertEqual(bg._type_text(sender, edit, '测试', mode='utf16', log=logs.append), (True, []))
        self.assertTrue(any('UIA SetValue 不可用，回退 WM_CHAR' in line for line in logs))
        self.assertEqual(sender.type_text.call_count, 2)


if __name__ == '__main__':
    unittest.main()
