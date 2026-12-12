"""Verify keyboard routing for a WeChat-style XWayland utility popup."""

import ctypes as C
import os
from pathlib import Path
import subprocess
import time


class ClassHint(C.Structure):
    _fields_ = [("res_name", C.c_char_p), ("res_class", C.c_char_p)]


DISPLAY, WINDOW = C.c_void_p, C.c_ulong
X11 = C.CDLL("libX11.so.6")
X_EVENT = C.c_long * 24
STRUCTURE_NOTIFY_MASK = 1 << 17
KEY_PRESS_MASK = 1
MAP_NOTIFY = 19
KEY_PRESS = 2


def x11(name, result_type, *param_types):
    function = getattr(X11, name)
    function.restype = result_type
    function.argtypes = param_types
    return function


open_display = x11("XOpenDisplay", DISPLAY, C.c_char_p)
close_display = x11("XCloseDisplay", C.c_int, DISPLAY)
root_window = x11("XDefaultRootWindow", WINDOW, DISPLAY)
create_window = x11("XCreateSimpleWindow", WINDOW, DISPLAY, WINDOW, C.c_int, C.c_int,
                    C.c_uint, C.c_uint, C.c_uint, C.c_ulong, C.c_ulong)
set_class = x11("XSetClassHint", C.c_int, DISPLAY, WINDOW, C.POINTER(ClassHint))
set_title = x11("XStoreName", C.c_int, DISPLAY, WINDOW, C.c_char_p)
select_input = x11("XSelectInput", C.c_int, DISPLAY, WINDOW, C.c_long)
intern_atom = x11("XInternAtom", C.c_ulong, DISPLAY, C.c_char_p, C.c_int)
change_property = x11("XChangeProperty", C.c_int, DISPLAY, WINDOW, C.c_ulong, C.c_ulong,
                      C.c_int, C.c_int, C.c_void_p, C.c_int)
map_window = x11("XMapWindow", C.c_int, DISPLAY, WINDOW)
flush = x11("XFlush", C.c_int, DISPLAY)
check_event = x11("XCheckTypedWindowEvent", C.c_int, DISPLAY, WINDOW, C.c_int, C.POINTER(X_EVENT))
get_focus = x11("XGetInputFocus", C.c_int, DISPLAY, C.POINTER(WINDOW), C.POINTER(C.c_int))


def map_wechat_window(display, title, utility=False):
    window = create_window(display, root_window(display), 30, 30, 160, 100, 0, 0, 0)
    set_class(display, window, C.byref(ClassHint(b"wechat", b"wechat")))
    set_title(display, window, title)
    select_input(display, window, STRUCTURE_NOTIFY_MASK | KEY_PRESS_MASK)
    if utility:
        window_type = intern_atom(display, b"_NET_WM_WINDOW_TYPE", 0)
        atom_type = intern_atom(display, b"ATOM", 0)
        utility_atom = C.c_ulong(intern_atom(display, b"_NET_WM_WINDOW_TYPE_UTILITY", 0))
        change_property(display, window, window_type, atom_type, 32, 0, C.byref(utility_atom), 1)
    map_window(display, window)
    flush(display)
    wait_for(lambda: saw_event(display, window, MAP_NOTIFY), f"{title!r} to map")
    return window


def saw_event(display, window, event_type):
    return check_event(display, window, event_type, C.byref(X_EVENT()))


def focused_window(display):
    window = WINDOW()
    revert_to = C.c_int()
    get_focus(display, C.byref(window), C.byref(revert_to))
    return window.value


def wait_for(condition, description):
    deadline = time.monotonic() + 5
    while not condition():
        if time.monotonic() >= deadline:
            raise RuntimeError(f"Timed out waiting for {description}")
        time.sleep(0.05)


def main():
    # The smoke test runs in a disposable container with one display server.
    sockets = [path for path in Path("/tmp/.X11-unix").glob("X[0-9]*") if path.is_socket()]
    if len(sockets) != 1:
        raise RuntimeError(f"Expected one XWayland socket, found {sockets}")
    os.environ["DISPLAY"] = f":{sockets[0].name[1:]}"
    display = open_display(None)
    if not display:
        raise RuntimeError("Could not connect to WeChat's XWayland display")

    try:
        control = map_wechat_window(display, b"Other utility window", utility=True)
        wait_for(lambda: focused_window(display) == control, "an unmatched utility window to receive focus")
        main_window = map_wechat_window(display, b"WeChat focus test")
        wait_for(lambda: focused_window(display) == main_window, "the main window to receive focus")
        popup = map_wechat_window(display, b"wechat", utility=True)

        # XWayland can deliver MapNotify before the compositor's map policy runs.
        # Watch focus across several render cycles, then exercise XTest key routing.
        for _ in range(10):
            if focused_window(display) != main_window:
                raise RuntimeError("The search popup stole focus from the main window")
            time.sleep(0.05)
        subprocess.run(["xdotool", "key", "F8"], check=True, timeout=5)
        wait_for(lambda: saw_event(display, main_window, KEY_PRESS), "the keypress on the main window")
        if saw_event(display, popup, KEY_PRESS):
            raise RuntimeError("The search popup received the keypress")
    finally:
        close_display(display)

    print("The WeChat utility popup kept keyboard input in the main window")


if __name__ == "__main__":
    main()
