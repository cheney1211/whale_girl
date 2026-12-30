"""Windows 微信后台媒体操作。只对已绑定的窗口发消息。"""
from contextlib import contextmanager
import ctypes
import time

try:
    import bg_sender as bg
except ImportError:
    from . import bg_sender as bg


class PreSubmitError(ValueError):
    """尚未向文件选择框提交确认（且已尝试关闭弹窗）的失败。"""
    before_submit = True


class PreRecordError(ValueError):
    """尚未成功打开微信录音面板（未开始录音）的失败。"""
    before_recording = True


class BackgroundGUI:
    """后台发送专用的轻量窗口句柄壳，不暴露按键或剪贴板能力。"""

    def __init__(self, hwnd):
        self.main_hwnd = int(hwnd)


class BackgroundUIA:
    """基于 bg_sender.read_ui（FindAll）的只读 UIA 适配，避免触发窗口激活。"""

    def __init__(self, hwnd, initial_info=None, ttl=0.05):
        self.hwnd = int(hwnd)
        self._ttl = max(0.0, float(ttl))
        self._last_info = initial_info if isinstance(initial_info, dict) else None
        self._last_at = time.monotonic() if self._last_info is not None else 0.0
        self._win = self._last_info.get('ctrl') if self._last_info else None

    def current_chat(self):
        info = bg.read_ui(self.hwnd)
        self._last_info = info if isinstance(info, dict) else {}
        self._last_at = time.monotonic()
        self._win = self._last_info.get('ctrl')
        return exact_chat(self._last_info) or None

    def _chat_input(self):
        now = time.monotonic()
        if self._last_info is None or (now - self._last_at) > self._ttl:
            info = bg.read_ui(self.hwnd)
            self._last_info = info if isinstance(info, dict) else {}
            self._last_at = now
            self._win = self._last_info.get('ctrl')
        return self._last_info.get('edit')


def read_quarantined_input(hwnd, aliases):
    """纯只读：通过 FindAll(Descendants) 核验被隔离目标的当前输入框内容，绝不激活或发消息。"""
    try:
        hwnd = int(hwnd or 0)
        if not hwnd or not aliases:
            return None
        info = bg.read_ui(hwnd)
        ctrl = info.get('ctrl')
        if ctrl is None or int(getattr(ctrl, 'NativeWindowHandle', 0) or 0) != hwnd:
            return None
        edit = info.get('edit')
        if (edit is None
                or getattr(edit, 'ControlTypeName', '') != 'EditControl'
                or 'chat_input_field' not in str(getattr(edit, 'AutomationId', '') or '').split('.')):
            return None
        chat = exact_chat(info)
        if not chat or not any(str(a or '').strip() == chat for a in aliases):
            return None
        value = info.get('value')
        return value if isinstance(value, str) else None
    except Exception:
        return None


def tray_icon(nodes):
    hits = [n for n in nodes if n.AutomationId == 'NotifyItemIcon'
            and n.Name.strip() in ('微信', 'WeChat', 'Weixin') and not n.IsOffscreen]
    if len(hits) > 1:
        raise ValueError('托盘存在多个微信图标')
    return hits[0] if hits else None


def taskbar_button(nodes):
    aliases = ('微信', 'WeChat', 'Weixin')
    hits = []
    for node in nodes:
        if (getattr(node, 'ClassName', '') != 'Taskbar.TaskListButtonAutomationPeer'
                or not str(getattr(node, 'AutomationId', '')).startswith('Appid:')
                or getattr(node, 'IsOffscreen', True)):
            continue
        name = str(getattr(node, 'Name', '') or '').strip()
        if any(name == alias or name.startswith(alias + ' -') or name.startswith(alias + ' —')
               for alias in aliases):
            hits.append(node)
    if len(hits) > 1:
        raise ValueError('任务栏存在多个微信窗口组')
    if hits:
        import re
        match = re.search(r'[-—]\s*(\d+)\s*(?:个)?窗口', str(hits[0].Name))
        if match and int(match.group(1)) != 1:
            raise ValueError('微信任务栏组包含多个窗口')
    return hits[0] if hits else None


def minimize_after_tray_wake(gui, hwnd, attempts=150, pause=0.01, stable_samples=10):
    """Release a tray-woken window from foreground without reactivating peers."""
    stable = 0
    for _ in range(attempts):
        visible = bool(gui.IsWindowVisible(hwnd))
        iconic = bool(gui.IsIconic(hwnd))
        if visible and not iconic:
            gui.ShowWindow(hwnd, 6)  # SW_MINIMIZE
            stable = 0
        elif visible and iconic and gui.GetForegroundWindow() != hwnd:
            stable += 1
            if stable >= stable_samples:
                return True
        else:
            stable = 0
        time.sleep(pause)
    return False


def restore_tray(hwnd):
    import win32gui as gui
    from win32process import GetWindowThreadProcessId as owner
    task = gui.FindWindow('Shell_TrayWnd', None)
    if gui.IsWindowVisible(hwnd):
        return False
    before = gui.GetForegroundWindow()
    if not task or before == hwnd:
        return False
    pid = owner(hwnd)[1]
    shell = {task}
    expanded = False
    overflow = None

    def nodes(h):
        return bg._descendants(bg._uia().ControlFromHandle(h))

    def minimize_and_release():
        # The tray UIA Invoke may activate WeChat. Minimize immediately and let
        # Windows restore the previous foreground window; SetForegroundWindow
        # here is both policy-restricted and can re-activate WeChat indirectly.
        minimize_after_tray_wake(gui, hwnd)

    try:
        bar = nodes(task)
        # Prefer the named notification icon when Windows exposes it. Some
        # tray layouts expose only the app's taskbar group, whose title remains
        # tied to one WeChat window by the checks below.
        icon = tray_icon(bar) or taskbar_button(bar)
        if not icon:
            expand, = [n for n in bar if n.AutomationId == 'SystemTrayIcon'
                       and ('隐藏的图标' in n.Name or 'hidden icons' in str(n.Name).lower())
                       and not n.IsOffscreen]
            expand.GetInvokePattern().Invoke()
            expanded = True
            for _ in range(15):
                time.sleep(.04)
                overflow = gui.FindWindow('TopLevelWindowForOverflowXamlIsland', None)
                if overflow and gui.IsWindowVisible(overflow) and owner(overflow)[1] == owner(task)[1]:
                    shell.add(overflow)
                    icon = tray_icon(nodes(overflow))
                    if icon:
                        break
        if not icon or gui.GetForegroundWindow() == hwnd or gui.IsWindowVisible(hwnd):
            return False
        # 托盘图标不提供账号 ID，多主窗时无法把唯一图标归到绑定账号。
        others = []
        def collect(h, _):
            if (h != hwnd and gui.GetClassName(h) == gui.GetClassName(hwnd)
                    and gui.GetWindowText(h) in ('微信', 'WeChat', 'Weixin')):
                others.append(h)
        gui.EnumWindows(collect, None)
        if others or owner(hwnd)[1] != pid:
            return False
        icon.GetInvokePattern().Invoke()
        for _ in range(100):
            time.sleep(.015)
            if owner(hwnd)[1] != pid:
                return False
            if gui.IsWindowVisible(hwnd):
                minimize_and_release()
                break
        return bool(gui.IsWindowVisible(hwnd) and gui.IsIconic(hwnd)
                    and gui.GetForegroundWindow() != hwnd and owner(hwnd)[1] == pid)
    except Exception:
        return False
    finally:
        if expanded and gui.GetForegroundWindow() in shell:
            try:
                if overflow and gui.IsWindowVisible(overflow):
                    expand.GetInvokePattern().Invoke()
            except Exception:
                pass
        # If tray invocation partially succeeded and then raised, still release
        # WeChat from the foreground. Never force-focus another process here.
        try:
            minimize_and_release()
        except Exception:
            pass


def center(node):
    r = node.BoundingRectangle
    if r.right <= r.left or r.bottom <= r.top:
        raise ValueError('empty control')
    return ((r.left+r.right)//2, (r.top+r.bottom)//2)


def button(info, label):
    import re
    pattern = re.compile(r'^' + re.escape(label) + r'(?:\s*[(\uff08].*)?$')
    control, = [n for n in info['nodes'] if n.ClassName == 'mmui::XButton'
                and pattern.match(str(getattr(n, 'Name', '') or '').strip())
                and not n.IsOffscreen]
    return center(control)


def record_buttons(nodes):
    panel, = [n.BoundingRectangle for n in nodes if n.ClassName == 'mmui::ChatVoiceRecordView']

    def inside(n):
        r = n.BoundingRectangle
        return (panel.left <= r.left < r.right <= panel.right
                and panel.top <= r.top < r.bottom <= panel.bottom)

    cancel, = [n for n in nodes if n.ClassName == 'mmui::XButton' and n.Name == '取消' and inside(n)]
    # 外层 MouseEventView 包住整条音轨，只有最右边和取消同宽的小按钮可以发送。
    width = cancel.BoundingRectangle.right - cancel.BoundingRectangle.left
    send, = [n for n in nodes if n.ClassName == 'mmui::XMouseEventView' and inside(n)
             and abs(n.BoundingRectangle.right-n.BoundingRectangle.left-width) <= 2
             and panel.right-n.BoundingRectangle.right < width//2]
    return center(cancel), center(send)


def exact_chat(info):
    # 不能把联系人名称末尾的数字括号当成未读数去掉。
    import re
    raw = str(getattr(info.get('edit'), 'Name', '') or '').strip()
    return re.sub(r'(?:(?:长按|按住)鼠标\s*)?语音输入(?:文字)?$', '', raw).strip()


def _panel_buttons(sender, chat):
    """只读检查目标会话的录音面板是否仍处于打开态；单次读空或异常会短暂复读一次。"""
    def read_once():
        try:
            info = bg.read_ui(sender.hwnd)
        except Exception:
            return None
        return info if isinstance(info, dict) and info.get('nodes') else None

    info = read_once()
    if info is None:
        time.sleep(0.1)
        info = read_once()
    if info is None or exact_chat(info) != chat:
        return False, None
    try:
        return True, record_buttons(info['nodes'])
    except ValueError:
        return False, None
    except Exception:
        return False, None


def _reclick_start_point(sender, chat, fallback_start):
    """补点「发语音」前复核会话并尽量刷新按钮坐标。"""
    try:
        info = bg.read_ui(sender.hwnd)
    except Exception:
        return fallback_start
    if info.get('nodes'):
        if exact_chat(info) != chat or not bg._is_blank(info.get('value')):
            raise ValueError('录音目标发生变化')
        try:
            return button(info, '发语音')
        except Exception:
            pass
    return fallback_start


def record_state(sender, chat, cleanup=False):
    info = bg.read_ui(sender.hwnd)
    if exact_chat(info) != chat or not bg._is_blank(info['value']):
        raise ValueError('录音目标发生变化')
    if not cleanup:
        # 实时核验可见/未最小化/不在前台，避免点击按钮引发的历史瞬时闪焦误杀正在进行的录音。
        check_window(sender, allow_transient=True)
    return record_buttons(info['nodes'])


def record(sender, chat, start, play, cancelled):
    committed = False
    try:
        start_xy = start
        buttons = None
        for click_round in range(6):
            if cancelled():
                raise PreRecordError('语音发送已取消')
            _wait_mouse_released(sender, timeout=0.8, allow_transient=True, poll=0.005)
            sender.click_screen(*start_xy)
            time.sleep(.5)
            for poll in range(3):
                try:
                    buttons = record_state(sender, chat)
                    break
                except ValueError as exc:
                    detail = str(exc)
                    if ('录音目标发生变化' in detail
                            or '后台窗口状态发生变化' in detail
                            or cancelled()):
                        raise
                    if click_round == 5 and poll == 2:
                        raise PreRecordError('未能打开微信录音面板，请避开鼠标连点后重试') from exc
                    if poll < 2:
                        check_window(sender, allow_transient=True)
                        time.sleep(.15)
            if buttons is not None:
                break
            check_window(sender, allow_transient=True)
            start_xy = _reclick_start_point(sender, chat, start_xy)

        current_buttons = [buttons]
        transient_errors = [0]
        last_full_check = [time.monotonic()]

        def buttons_close(observed, expected):
            try:
                return all(
                    abs(o[0] - e[0]) <= 2 and abs(o[1] - e[1]) <= 2
                    for o, e in zip(observed, expected)
                )
            except Exception:
                return False

        def check(force=False):
            if cancelled():
                raise RuntimeError('录音取消或控件变化')
            now = time.monotonic()
            if force or now - last_full_check[0] >= 0.4:
                try:
                    observed = record_state(sender, chat)
                except ValueError as exc:
                    detail = str(exc)
                    if '录音目标发生变化' in detail or '后台窗口状态发生变化' in detail:
                        raise
                    check_window(sender, allow_transient=True)
                    if transient_errors[0] < 1:
                        transient_errors[0] += 1
                        return
                    raise RuntimeError('录音取消或控件变化') from exc
                except OSError as exc:
                    check_window(sender, allow_transient=True)
                    if transient_errors[0] < 1:
                        transient_errors[0] += 1
                        return
                    raise RuntimeError('录音取消或控件变化') from exc
                transient_errors[0] = 0
                if not buttons_close(observed, current_buttons[0]):
                    raise RuntimeError('录音取消或控件变化')
                current_buttons[0] = observed
                last_full_check[0] = now
            else:
                check_window(sender, allow_transient=True)

        check(force=True)
        play(check)
        time.sleep(.35)
        check(force=True)
        committed = True
        send_xy = current_buttons[0][1]
        closed = False
        for send_round in range(8):
            if send_round > 0:
                check_window(sender, allow_transient=True)
            _wait_mouse_released(sender, timeout=0.8, allow_transient=True, poll=0.005)
            sender.click_screen(*send_xy)
            time.sleep(0.25)
            still_open, latest = _panel_buttons(sender, chat)
            if not still_open:
                closed = True
                break
            # 二次复查，避免微信仍在处理发送动画时误补点。
            time.sleep(0.15)
            still_open, latest = _panel_buttons(sender, chat)
            if not still_open:
                closed = True
                break
            send_xy = latest[1]
        if not closed:
            committed = False
            raise RuntimeError('录音发送按钮未响应，请避开鼠标连点后重试')
    finally:
        if not committed:
            for _ in range(3):
                try:
                    cancel, _ = record_state(sender, chat, cleanup=True)
                except Exception:
                    break
                try:
                    _wait_mouse_released(sender, timeout=0.4, allow_transient=True, poll=0.005)
                    sender.click_screen(*cancel)
                except Exception:
                    break
                time.sleep(0.25)
                still_open, _ = _panel_buttons(sender, chat)
                if not still_open:
                    break


_DESKTOP_SHELL_CLASSES = frozenset({
    'Progman',
    'WorkerW',
    'Shell_TrayWnd',
    'Shell_SecondaryTrayWnd',
    'WPEDesktopDX11Window',
})


def _window_class_name(hwnd):
    hwnd = int(hwnd or 0)
    if not hwnd:
        return ''
    try:
        get_cls = getattr(bg.user32, 'GetClassNameW', None)
        if get_cls is None:
            return ''
        buf = ctypes.create_unicode_buffer(128)
        n = get_cls(hwnd, buf, 128)
        if isinstance(n, int) and n > 0:
            return buf.value
    except Exception:
        pass
    return ''


def _is_empty_desktop_foreground(fg_hwnd):
    """桌面无其他打开窗口时，GetForegroundWindow() 为 0、桌面/任务栏壳窗口或挂在桌面下的壁纸窗口。"""
    fg_hwnd = int(fg_hwnd or 0)
    if not fg_hwnd:
        return True
    if _window_class_name(fg_hwnd) in _DESKTOP_SHELL_CLASSES:
        return True
    try:
        get_ancestor = getattr(bg.user32, 'GetAncestor', None)
        if get_ancestor is not None:
            root = get_ancestor(fg_hwnd, 2)
            if isinstance(root, int) and root and root != fg_hwnd:
                if _window_class_name(root) in _DESKTOP_SHELL_CLASSES:
                    return True
    except Exception:
        pass
    return False


def _passive_empty_desktop_foreground(sender):
    """空桌面下系统可能被动把刚恢复的微信置为唯一前台；仅在确认全程零主动用户输入时放行（忽略纯晃鼠标）。"""
    if not getattr(sender, 'empty_desktop', False):
        return False
    watch = getattr(sender, 'watch', None)
    if watch is None or getattr(watch, 'started_input', None) is None:
        return False
    if hasattr(watch, 'active_user_takeover') and hasattr(watch, 'active_input'):
        # 访问 active_user_takeover 会同步采样一次 _observe()，消除最后一刻点击/按键竞态。
        if getattr(watch, 'active_user_takeover', True):
            return False
        return not bool(getattr(watch, 'active_input', True))
    # 兼容仅提供 user_takeover / user_input 的测试替身。
    if getattr(watch, 'user_takeover', True):
        return False
    return not bool(getattr(watch, 'user_input', True))


def check_window(sender, *, allow_transient=False):
    u = bg.user32
    changed = bool(sender.watch.changed)
    visible = bool(u.IsWindowVisible(sender.hwnd))
    iconic = bool(u.IsIconic(sender.hwnd))
    fg_self = bool(u.GetForegroundWindow() == sender.hwnd)
    passive_empty_fg = _passive_empty_desktop_foreground(sender) if (fg_self or (not allow_transient and changed)) else False
    if (not visible or iconic
            or (fg_self and not passive_empty_fg)
            or (not allow_transient and changed and not passive_empty_fg)):
        raise ValueError(
            '后台窗口状态发生变化(changed=%s,visible=%s,iconic=%s,fg=%s)'
            % (changed, visible, iconic, fg_self)
        )


@contextmanager
def session(hwnd, unhide=True):
    with bg._WriteGuard(), bg._restore_minimized(hwnd) as watch:
        u = bg.user32
        sender = bg.WeChatSender(hwnd)
        sender.original_fg = u.GetForegroundWindow()
        if sender.original_fg == hwnd:
            raise ValueError('需要后台窗口')
        sender.empty_desktop = _is_empty_desktop_foreground(sender.original_fg)
        if sender.empty_desktop:
            watch.ignore_pointer_only = True
        if not u.IsWindowVisible(hwnd):
            if not (unhide and restore_tray(hwnd)):
                raise ValueError('无法从托盘恢复')
        # 托盘唤醒的窗口发完后也自动最小化回任务栏，避免留在空桌面，同时后续发送免再闪屏。
        sender.watch = watch
        watch.start()
        if unhide and u.IsIconic(hwnd):
            u.ShowWindow(hwnd, bg.SW_SHOWNOACTIVATE)
            time.sleep(bg.TIMING['unhide'])
        check_window(sender, allow_transient=True)
        yield sender


def navigate(sender, aliases):
    check_window(sender, allow_transient=True)
    info = bg.read_ui(sender.hwnd)
    if len(info['nodes']) < bg.MIN_NODES:
        info = bg._ensure_tree(sender.hwnd, unhide=False, wake=False)
        check_window(sender, allow_transient=True)
        if len(info['nodes']) < bg.MIN_NODES:
            raise ValueError('控件树未就绪')
    # 只在已经停在目标会话时才提前拦草稿；其他会话的草稿不应阻断切到目标会话。
    if info['edit'] and exact_chat(info) in aliases and not bg._is_blank(info['value']):
        raise ValueError('已有草稿')
    if not bg.open_chat(sender, aliases):
        raise ValueError('会话切换失败')
    info = bg.read_ui(sender.hwnd)
    if info['edit'] is None and len(info['nodes']) < bg.MIN_NODES:
        info = bg._ensure_tree(sender.hwnd, unhide=False, wake=False)
    check_window(sender, allow_transient=True)
    chat = exact_chat(info)
    if info['edit'] is None or not chat:
        raise ValueError('输入框或会话名不可读')
    if chat not in aliases:
        raise ValueError('目标会话校验失败')
    if not bg._is_blank(info['value']):
        raise ValueError('已有草稿')
    return info


_PICKER_TITLES = ('选择文件', '打开', '選擇檔案', '開啟', 'Select File', 'Open')
_PASTE_MENU_LABELS = ('粘贴', '粘貼', 'Paste')
_CF_HDROP = 15
_GMEM_MOVEABLE_ZEROINIT = 0x0042


def _wait_mouse_released(sender, timeout=0.8, *, allow_transient=False, poll=0.03):
    """避开用户正在按住鼠标左右键的瞬间，减少 WM_CANCELMODE 打断后台菜单/点击。"""
    try:
        get_key = bg.user32.GetAsyncKeyState
    except AttributeError:
        return
    deadline = time.monotonic() + max(0.0, float(timeout))
    while True:
        try:
            left_down = bool(get_key(0x01) & 0x8000)
            right_down = bool(get_key(0x02) & 0x8000)
        except Exception:
            return
        if not left_down and not right_down:
            return
        if time.monotonic() >= deadline:
            return
        time.sleep(max(0.005, float(poll)))
        if allow_transient:
            check_window(sender, allow_transient=True)
        else:
            check_window(sender)


def _copy_file_to_clipboard(path):
    """写入单个文件路径到剪贴板（CF_HDROP），避免依赖 wechatauto.guia。"""
    import os
    full = os.path.abspath(str(path))

    class _DROPFILES(ctypes.Structure):
        _fields_ = [
            ('pFiles', ctypes.c_uint),
            ('pt_x', ctypes.c_long),
            ('pt_y', ctypes.c_long),
            ('fNC', ctypes.c_int),
            ('fWide', ctypes.c_int),
        ]

    u32 = ctypes.windll.user32
    k32 = ctypes.windll.kernel32
    u32.OpenClipboard.argtypes = [ctypes.c_void_p]
    u32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    k32.GlobalAlloc.restype = ctypes.c_void_p
    k32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalLock.argtypes = [ctypes.c_void_p]
    k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    k32.GlobalFree.argtypes = [ctypes.c_void_p]
    if not u32.OpenClipboard(None):
        return False
    handle = None
    try:
        u32.EmptyClipboard()
        df = _DROPFILES()
        df.pFiles = ctypes.sizeof(_DROPFILES)
        df.fWide = 1
        raw = (ctypes.string_at(ctypes.byref(df), ctypes.sizeof(_DROPFILES))
               + (full + '\0').encode('utf-16-le') + b'\0\0')
        handle = k32.GlobalAlloc(_GMEM_MOVEABLE_ZEROINIT, len(raw))
        if not handle:
            return False
        dst = k32.GlobalLock(handle)
        if not dst:
            return False
        try:
            ctypes.memmove(dst, raw, len(raw))
        finally:
            k32.GlobalUnlock(handle)
        if not u32.SetClipboardData(_CF_HDROP, handle):
            return False
        handle = None  # 成功后内存所有权交给系统剪贴板
        return True
    finally:
        if handle:
            k32.GlobalFree(handle)
        u32.CloseClipboard()


def _clipboard_matches_file(path):
    """回读剪贴板确认 CF_HDROP 只包含目标单个文件。"""
    import os
    import win32clipboard
    target = os.path.normcase(os.path.abspath(str(path)))
    win32clipboard.OpenClipboard()
    try:
        files = win32clipboard.GetClipboardData(_CF_HDROP)
        return (len(files) == 1
                and os.path.normcase(os.path.abspath(files[0])) == target)
    except Exception:
        return False
    finally:
        win32clipboard.CloseClipboard()


def _paste_image_via_context_menu(sender, path, verify):
    """微信 4.2+ 后台右键输入框 → Qt 浮层菜单「粘贴」，全程不弹系统文件框、不抢前台。"""
    import win32gui as gui
    from ctypes import wintypes
    from win32process import GetWindowThreadProcessId as owner

    hwnd = sender.hwnd
    pid = owner(hwnd)[1]
    menu_windows = []
    submitted = False

    def list_popups():
        hits = []

        def collect(h, _):
            if (h != hwnd and gui.IsWindowVisible(h)
                    and owner(h)[1] == pid
                    and gui.GetClassName(h).endswith('QWindowToolSaveBits')):
                hits.append(h)

        gui.EnumWindows(collect, None)
        return hits

    def close_menus(handles):
        for h in handles:
            try:
                if gui.IsWindow(h) and owner(h)[1] == pid:
                    gui.PostMessage(h, 0x0010, 0, 0)
            except Exception:
                pass

    try:
        bg.ensure_dpi_aware()
        info = verify()
        check_window(sender)
        edit = info.get('edit')
        if edit is None:
            raise PreSubmitError('未找到聊天输入框')
        rect = edit.BoundingRectangle
        if rect.right <= rect.left or rect.bottom <= rect.top:
            raise PreSubmitError('聊天输入框矩形无效')
        sx, sy = (rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2
        if not bg._click_point_on_window(hwnd, (sx, sy)):
            raise PreSubmitError('聊天输入框中心不在窗口范围内')

        existing = set(list_popups())
        if not _copy_file_to_clipboard(path) or not _clipboard_matches_file(path):
            raise PreSubmitError('无法写入或校验附件剪贴板')

        verify()
        check_window(sender)
        _wait_mouse_released(sender)
        pt = wintypes.POINT(int(sx), int(sy))
        if not bg.DPI_AWARE:
            try:
                bg.user32.PhysicalToLogicalPointForPerMonitorDPI(hwnd, ctypes.byref(pt))
            except Exception:
                pass
        if not bg.user32.ScreenToClient(hwnd, ctypes.byref(pt)):
            raise PreSubmitError('输入框坐标转换失败')
        lp = sender._lparam(pt.x, pt.y)
        sender._post(bg.WM_SETFOCUS, 0, 0)
        time.sleep(max(0.05, float(bg.TIMING.get('focusGap', 0.10))))
        sender._post(bg.WM_MOUSEMOVE, 0, lp)
        sender._post(0x0204, 2, lp)  # WM_RBUTTONDOWN (MK_RBUTTON)
        time.sleep(max(0.10, float(bg.TIMING.get('clickSettle', 0.10))))
        sender._post(0x0205, 0, lp)  # WM_RBUTTONUP

        chosen = None
        for _ in range(20):
            time.sleep(0.05)
            check_window(sender)
            fresh = [h for h in list_popups() if h not in existing]
            menu_windows = fresh
            candidates = []
            for h in fresh:
                try:
                    root = bg._uia().ControlFromHandle(h)
                    for node in bg._descendants(root):
                        if (getattr(node, 'ClassName', '') == 'mmui::XMenuView'
                                and str(getattr(node, 'Name', '') or '').strip() in _PASTE_MENU_LABELS
                                and not getattr(node, 'IsOffscreen', False)
                                and getattr(node, 'IsEnabled', True) is not False):
                            candidates.append((h, center(node)))
                except Exception:
                    continue
            if len(candidates) == 1:
                chosen = candidates[0]
                break
            if len(candidates) > 1:
                raise PreSubmitError('检测到多个粘贴菜单项')

        if chosen is None:
            raise PreSubmitError('未检测到唯一粘贴菜单项')
        menu_h, paste_xy = chosen
        verify()
        check_window(sender)
        if not _clipboard_matches_file(path):
            raise PreSubmitError('点击粘贴前剪贴板发生变化')
        if (not gui.IsWindow(menu_h) or not gui.IsWindowVisible(menu_h)
                or owner(menu_h)[1] != pid):
            raise PreSubmitError('粘贴菜单窗口已变化')
        _wait_mouse_released(sender)
        bg.WeChatSender(menu_h).click_screen(*paste_xy)
        submitted = True
    except PreSubmitError:
        raise
    except Exception as exc:
        raise PreSubmitError('右键菜单粘贴提交前失败: %s(%s)' % (type(exc).__name__, exc)) from exc
    finally:
        if not submitted:
            close_menus(menu_windows)
        try:
            sender._post(bg.WM_KILLFOCUS, 0, 0)
        except Exception:
            pass


def _choose_image_via_file_dialog(sender, path, verify):
    import win32gui as gui
    from win32process import GetWindowThreadProcessId as owner
    hwnd = sender.hwnd
    pid = owner(hwnd)[1]

    def dialogs():
        hits = []

        def collect(h, _):
            if (gui.IsWindowVisible(h) and gui.GetClassName(h) == '#32770'
                    and gui.GetWindow(h, 4) == hwnd and owner(h)[1] == pid
                    and gui.GetWindowText(h) in _PICKER_TITLES):
                hits.append(h)

        gui.EnumWindows(collect, None)
        return hits

    def close_open_dialogs():
        try:
            for handle in dialogs():
                gui.PostMessage(handle, 16, 0, 0)
        except Exception:
            pass

    if dialogs():
        raise PreSubmitError('已有文件选择窗口')
    try:
        info = verify()
        check_window(sender)
        try:
            target_xy = button(info, '发送文件')
        except Exception as exc:
            raise PreSubmitError('未找到发送文件按钮') from exc
        sender.click_screen(*target_xy)
        hits = []
        for _ in range(50):
            time.sleep(.05)
            check_window(sender)
            hits = dialogs()
            if hits:
                break
        if len(hits) != 1:
            raise PreSubmitError('未检测到唯一文件选择窗口')
        dialog = hits[0]
    except PreSubmitError:
        close_open_dialogs()
        raise
    except Exception as exc:
        close_open_dialogs()
        raise PreSubmitError('文件选择打开前失败: %s(%s)' % (type(exc).__name__, exc)) from exc
    submitted = False
    try:
        def find_edit():
            edits = []

            def collect(h, _):
                if gui.GetClassName(h) == 'Edit' and gui.IsWindowVisible(h):
                    edits.append(h)

            gui.EnumChildWindows(dialog, collect, None)
            if len(edits) > 1:
                combo_edits = [h for h in edits if gui.GetClassName(gui.GetParent(h)) == 'ComboBox']
                if combo_edits:
                    edits = combo_edits
            return edits

        edits = []
        for _ in range(20):
            check_window(sender)
            if dialogs() != [dialog]:
                raise PreSubmitError('文件选择窗口发生变化')
            edits = find_edit()
            if len(edits) == 1:
                break
            time.sleep(.05)
        if len(edits) != 1:
            raise PreSubmitError('无法定位文件选择器的路径输入框')
        edit = edits[0]
        # 跨进程 GetWindowText 无法读取 Edit 的内容。
        from ctypes import wintypes
        send = bg.user32.SendMessageTimeoutW

        def message(msg, count, data):
            result = ctypes.c_size_t()
            if not send(wintypes.HWND(edit), wintypes.UINT(msg), wintypes.WPARAM(count),
                        data, wintypes.UINT(2), wintypes.UINT(500), ctypes.byref(result)):
                raise PreSubmitError('文件选择窗口未响应')
            return result.value

        buf = ctypes.create_unicode_buffer(len(path) + 2)
        if message(13, len(buf), buf) or not message(12, 0, ctypes.c_wchar_p(path)):
            raise PreSubmitError('文件名输入框不为空或不可写')
        verify()
        check_window(sender)
        if (dialogs() != [dialog] or not gui.IsChild(dialog, edit)
                or not message(13, len(buf), buf) or buf.value != path):
            raise PreSubmitError('附件路径回读不符')
        ok_btn = gui.GetDlgItem(dialog, 1)
        if not ok_btn:
            raise PreSubmitError('文件选择窗口缺少确定按钮')
        gui.PostMessage(dialog, 273, 1, ok_btn)
        submitted = True
    except PreSubmitError:
        raise
    except Exception as exc:
        raise PreSubmitError('文件选择提交前失败: %s' % (exc,)) from exc
    finally:
        if not submitted and dialogs() == [dialog]:
            gui.PostMessage(dialog, 16, 0, 0)


def choose_image(sender, path, verify):
    """优先使用后台右键菜单「粘贴」（零抢前台、不弹系统框）；仅在提交前失败时回退文件选择框。"""
    try:
        _paste_image_via_context_menu(sender, path, verify)
    except PreSubmitError:
        _choose_image_via_file_dialog(sender, path, verify)


def submit_image(sender, chat):
    # 图片已落框后只按实时窗口状态校验：当前微信不在前台、未最小化且会话/单附件未变时继续提交，
    # 避免关闭右键浮层瞬间的历史闪焦（watch.changed=True, fg=False）把图片晾在输入框里。
    info = bg.read_ui(sender.hwnd)
    send_btn = info.get('send_button')
    if send_btn is not None and getattr(send_btn, 'IsEnabled', True) is False:
        wait_sec = max(0.05, float(bg.TIMING.get('sendEnabled', 0.35)))
        deadline = time.monotonic() + wait_sec
        while time.monotonic() < deadline:
            check_window(sender, allow_transient=True)
            time.sleep(.05)
            info = bg.read_ui(sender.hwnd)
            send_btn = info.get('send_button')
            if send_btn is None or getattr(send_btn, 'IsEnabled', True) is not False:
                break
    if (exact_chat(info) != chat or str(info['value']).strip() != '\ufffc'
            or not info['send_xy']
            or (send_btn is not None and getattr(send_btn, 'IsEnabled', True) is False)):
        raise ValueError('附件或目标已变化')
    check_window(sender, allow_transient=True)
    # 优先走纯键盘窗口消息提交，彻底避开用户真实鼠标点击对按下/抬起状态机的干扰。
    sender._post(bg.WM_SETFOCUS, 0, 0)
    try:
        time.sleep(max(0.05, float(bg.TIMING.get('focusGap', 0.10))))
        check_window(sender, allow_transient=True)
        sender._post(0x0100, 0x0D, 0x001C0001)  # WM_KEYDOWN VK_RETURN
        time.sleep(0.05)
        sender._post(0x0101, 0x0D, 0xC01C0001)  # WM_KEYUP   VK_RETURN
    finally:
        try:
            sender._post(bg.WM_KILLFOCUS, 0, 0)
        except Exception:
            pass
    # PostMessage 返回时微信尚未消费回车事件，先等待再决定是否需要兜底点击。
    after_wait = max(0.4, float(bg.TIMING.get('afterClick', 0.4)))
    time.sleep(after_wait)
    after = bg.read_ui(sender.hwnd)
    after_btn = after.get('send_button')
    # 仅在明确确认原会话输入框仍残留单个附件占位符时（如设为 Ctrl+Enter 发送）才补点一次。
    if (exact_chat(after) == chat
            and str(after.get('value')).strip() == '\ufffc'
            and after.get('send_xy')
            and (after_btn is None or getattr(after_btn, 'IsEnabled', True) is not False)):
        check_window(sender, allow_transient=True)
        _wait_mouse_released(sender, allow_transient=True)
        sender.click_screen(*after['send_xy'])
        time.sleep(after_wait)
