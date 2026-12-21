"""Exam cheat helper.

Controls
--------
hold ` (backtick) and click two points
    capture that screen region and upload it to the server

` + 1
    fetch the stored answer from the server (GET /answer) and blink it on
    the Num Lock key

    (other backtick+number keys are reserved for future features)

Blink code
----------
Every stored answer value n is blinked as n*2 slow Num Lock blinks
(HOLD_SECONDS on, GAP_SECONDS off). When several values are stored
(for example [2, 3]) they are blinked in order with a PAUSE_BETWEEN_VALUES
pause between them.

Commands
--------
python screenshot_taker.py
    normal mode: screenshot + backtick-number blinking
python screenshot_taker.py --self-test
    offline validation of the parse/blink logic (no keys pressed)
python screenshot_taker.py --self-test --real-key
    as above, plus one real num_lock press/release pair to confirm the
    LED actually toggles (and restore it afterwards)
python screenshot_taker.py --blink-now [--api-base URL] [--dry-run]
    fetch and blink the stored answer once, then exit
"""

import argparse
import os
import threading
import time

import mss
import requests
import pyperclip
from pynput import keyboard, mouse
from pynput.keyboard import KeyCode, Key, Controller

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
API_BASE = "https://helppexamsimple-production.up.railway.app"

UPLOAD_URL = API_BASE + "/upload"
ANSWER_URL = API_BASE + "/answer"

HOLD_SECONDS = 0.25          # how long num_lock stays on per blink
GAP_SECONDS = 0.25          # off time between two blinks
PAUSE_BETWEEN_VALUES = 2.0  # pause between consecutive answer values
HTTP_TIMEOUT = 10           # seconds, for the answer request

# The option range the web app supports
MIN_VALUE, MAX_VALUE = 1, 6

# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------
key_pressed = False
click_points = []
sct = mss.MSS()
kbd = Controller()
backtick_key = KeyCode(char='`')

# Prevents two blink sequences from interleaving their key presses
_blink_lock = threading.Lock()
DRY_RUN = False


# ---------------------------------------------------------------------------
# Answer parsing (pure functions - unit tested by --self-test)
# ---------------------------------------------------------------------------
def coerce_int(item):
    """Best-effort int for one stored answer item; None when not an integer."""
    if isinstance(item, bool):
        return None
    if isinstance(item, int):
        return item
    if isinstance(item, float) and item.is_integer():
        return int(item)
    if isinstance(item, str) and item.strip().lstrip('-').isdigit():
        return int(item.strip())
    return None


def extract_answer(payload):
    """Extract blinkable option values from a /answer response.

    Returns (values, problems):
      values   - list of validated ints to blink (may be empty)
      problems - list of human-readable warning strings
    """
    if not isinstance(payload, dict):
        return [], [f"response is not a JSON object: {payload!r}"]

    raw = payload.get("answer")
    if raw is None:
        text = payload.get("text")
        if isinstance(text, str) and text.strip():
            return [], [f"text-only answer ({text!r}) has no numeric value to blink"]
        return [], ["no answer stored yet"]

    items = raw if isinstance(raw, list) else [raw]
    values, problems = [], []
    for i, item in enumerate(items):
        n = coerce_int(item)
        if n is None:
            problems.append(f"value #{i + 1} is not an integer: {item!r}")
            continue
        if n < MIN_VALUE or n > MAX_VALUE:
            problems.append(
                f"value #{i + 1} ({n}) is outside {MIN_VALUE}-{MAX_VALUE}, skipping")
            continue
        values.append(n)
    if not values and not problems and isinstance(raw, list):
        problems.append("answer list is empty")
    return values, problems


# ---------------------------------------------------------------------------
# Blinking
# ---------------------------------------------------------------------------
def press_num_lock_once():
    """One slow blink: hold num_lock on for HOLD_SECONDS, then release."""
    kbd.press(Key.num_lock)
    time.sleep(HOLD_SECONDS)
    kbd.release(Key.num_lock)


def perform_blinks(values, dry_run=False):
    """Blink each value n as n*2 num_lock presses. Returns total presses."""
    total = 0
    for idx, n in enumerate(values):
        if idx > 0:
            if dry_run:
                print(f"  [plan] pause {PAUSE_BETWEEN_VALUES:.0f}s before next value")
            else:
                time.sleep(PAUSE_BETWEEN_VALUES)
        count = n * 2
        total += count
        if dry_run:
            print(f"  [plan] value {n}: num_lock x{count} (not pressing)")
            continue
        print(f"  value {n}: num_lock x{count}")
        for _ in range(count):
            press_num_lock_once()
            time.sleep(GAP_SECONDS)
    return total


def fetch_and_blink(answer_url, dry_run=False):
    """GET the stored answer and blink it on the Num Lock key.

    Never raises: every failure mode (network, HTTP, JSON, bad values) is
    reported and the sequence is simply skipped.
    """
    if not _blink_lock.acquire(blocking=False):
        print("[blink] a blink is already in progress - request ignored")
        return
    try:
        print(f"[blink] fetching {answer_url}" + (" (dry-run)" if dry_run else ""))
        try:
            res = requests.get(answer_url, timeout=HTTP_TIMEOUT)
        except requests.RequestException as e:
            print(f"[blink] request failed: {e}")
            return

        if res.status_code != 200:
            print(f"[blink] HTTP {res.status_code} from answer endpoint: "
                  f"{res.text[:200]!r}")
            return
        try:
            payload = res.json()
        except ValueError:
            print(f"[blink] invalid JSON from answer endpoint: {res.text[:200]!r}")
            return

        values, problems = extract_answer(payload)
        for p in problems:
            print(f"[blink] warning: {p}")

        # Determine if there's text to type
        text = payload.get("text")
        has_text = text and isinstance(text, str) and text.strip()

        # Copy text to clipboard (clear previous content)
        if has_text:
            try:
                pyperclip.copy(text)
                print(f"[blink] text copied to clipboard: {text!r}")
            except Exception as e:
                print(f"[blink] failed to copy text to clipboard: {e}")

        if not values and has_text:
            # Text-only answer (no numeric values to blink)
            if dry_run:
                print(f"[blink] would type text: {text!r} (dry-run: no keys pressed)")
            else:
                try:
                    kbd.type(text)
                    print(f"[blink] typed text: {text!r}")
                except Exception as e:
                    print(f"[blink] failed to type text: {e}")
            # Still proceed below if there are also values (shouldn't normally happen
            # but handle gracefully)

        if values:
            total = sum(n * 2 for n in values)
            suffix = f", text {text!r}" if text else ""
            print(f"[blink] answer {values}{suffix} -> {total} num_lock presses")
            perform_blinks(values, dry_run=dry_run)

            # After blinking values, type the received text if present
            if has_text:
                if dry_run:
                    print(f"[blink] would type text: {text!r} after blinks (dry-run)")
                else:
                    try:
                        kbd.type(text)
                        print(f"[blink] typed text: {text!r} after blinks")
                    except Exception as e:
                        print(f"[blink] failed to type text after blinks: {e}")
        elif has_text:
            # No values but there is text - already typed above, nothing more to do
            pass
        else:
            print("[blink] nothing to blink")

    finally:
        _blink_lock.release()


def fetch_and_print_text(answer_url, dry_run=False):
    """GET the stored answer and print just the text part.

    Never raises: every failure mode (network, HTTP, JSON, bad values) is
    reported and the sequence is simply skipped.
    """
    if not _blink_lock.acquire(blocking=False):
        print("[answer] a fetch is already in progress - request ignored")
        return
    try:
        print(f"[answer] fetching {answer_url}" + (" (dry-run)" if dry_run else ""))
        try:
            res = requests.get(answer_url, timeout=HTTP_TIMEOUT)
        except requests.RequestException as e:
            print(f"[answer] request failed: {e}")
            return

        if res.status_code != 200:
            print(f"[answer] HTTP {res.status_code} from answer endpoint: "
                  f"{res.text[:200]!r}")
            return
        try:
            payload = res.json()
        except ValueError:
            print(f"[answer] invalid JSON from answer endpoint: {res.text[:200]!r}")
            return

        text = payload.get("text")
        if text:
            print(f"[answer] text: {text!r}")
        else:
            print("[answer] no text in response")
    finally:
        _blink_lock.release()


# ---------------------------------------------------------------------------
# Keyboard / mouse handlers
# ---------------------------------------------------------------------------
def on_key_press(key):
    global key_pressed
    try:
        if key == backtick_key:
            key_pressed = True
        elif key_pressed:
            # backtick + 1: fetch the answer and blink it.
            # Other backtick+number keys are reserved for future features
            try:
                key_char = key.char
                if key_char == '1':
                    key_pressed = False
                    print("[blink] `+1 received")
                    # Run in a background thread so the HTTP fetch and the
                    # key presses never block the global listeners
                    threading.Thread(
                        target=fetch_and_blink,
                        args=(ANSWER_URL,),
                        kwargs={"dry_run": DRY_RUN},
                        daemon=True,
                    ).start()
                elif key_char == '2':
                    key_pressed = False
                    print("[answer] `+2 received - fetching text")
                    # Run in a background thread so the HTTP fetch and the
                    # key presses never block the global listeners
                    threading.Thread(
                        target=fetch_and_print_text,
                        args=(ANSWER_URL,),
                        kwargs={"dry_run": DRY_RUN},
                        daemon=True,
                    ).start()
            except AttributeError:
                pass
    except AttributeError:
        pass


def on_key_release(key):
    global key_pressed
    try:
        if key == backtick_key:
            key_pressed = False
            if click_points:
                click_points.clear()
    except AttributeError:
        pass


def on_click(x, y, button, pressed):
    if pressed:
        return

    # Add click point if ` key is held
    if key_pressed:
        click_points.append((x, y))

        # If we have 2 points, take and send screenshot
        if len(click_points) >= 2:
            take_and_send_screenshot()
            click_points.clear()


def take_and_send_screenshot():
    if len(click_points) < 2:
        return

    # Determine bounding box from the two points
    x1, y1 = click_points[0]
    x2, y2 = click_points[1]

    # Normalize coordinates (ensure x1 < x2, y1 < y2)
    left = min(x1, x2)
    top = min(y1, y2)
    width = abs(x1 - x2)
    height = abs(y1 - y2)

    # Skip if region has zero size (same or too-close click points)
    if width == 0 or height == 0:
        print("Click points too close together - screenshot skipped")
        click_points.clear()
        return

    # Capture region
    monitor = {
        "left": left,
        "top": top,
        "width": width,
        "height": height
    }

    img = sct.grab(monitor)

    # Convert to PNG bytes in memory using temp file approach
    import tempfile
    with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as tmp:
        tmp_path = tmp.name
        mss.tools.to_png(img.rgb, img.size, output=tmp_path)

    with open(tmp_path, 'rb') as f:
        img_bytes = f.read()
    os.unlink(tmp_path)  # clean up temp file

    # Send to the upload API
    try:
        files = {'image': ('screenshot.png', img_bytes, 'image/png')}
        res = requests.post(UPLOAD_URL, files=files)
        if res.status_code == 200:
            data = res.json()
            print(f"Image uploaded successfully! Filename: {data.get('filename')}, URL: {data.get('url')}")
        else:
            print(f"Failed to upload: Status {res.status_code}, Response: {res.text}")
    except Exception as e:
        print(f"Error sending to API: {e}")


# ---------------------------------------------------------------------------
# Self test / validation
# ---------------------------------------------------------------------------
def num_lock_state():
    """Current Num Lock LED state (0 or 1); None when not on Windows."""
    if os.name != 'nt':
        return None
    import ctypes
    return ctypes.windll.user32.GetKeyState(0x90) & 1


def real_key_check():
    """Press num_lock once and confirm the LED actually toggled, then restore
    it. Returns an error string, or None on success."""
    before = num_lock_state()
    if before is None:
        return "num_lock state cannot be read on this platform"
    press_num_lock_once()
    time.sleep(0.1)
    after = num_lock_state()
    if after == before:
        return f"num_lock LED did not toggle (state {before} before and after)"
    press_num_lock_once()
    time.sleep(0.1)
    restored = num_lock_state()
    if restored != before:
        return "num_lock LED not restored to its original state"
    return None


def self_test():
    """Offline validation of parsing, blink math and (optionally) the key."""
    failed = []

    def check(name, payload, expected_values, expect_problem=False):
        values, problems = extract_answer(payload)
        ok = (values == expected_values
              and (bool(problems) == expect_problem))
        print(f"  {'PASS' if ok else 'FAIL'} {name}: values={values!r} "
              f"problems={problems!r}")
        if not ok:
            failed.append(name)

    print("Self-test: answer parsing")
    check("single value", {"answer": 1, "text": "abe chal ne"}, [1])
    check("list with one", {"answer": [1], "text": "abe chal ne"}, [1])
    check("multiple values", {"answer": [2, 3], "text": "abe chal ne"}, [2, 3])
    check("all four", {"answer": [2, 3, 1, 4]}, [2, 3, 1, 4])
    check("text-only", {"answer": None, "text": "notes"}, [], expect_problem=True)
    check("nothing stored", {"answer": None, "text": None}, [], expect_problem=True)
    check("out of range", {"answer": 5}, [], expect_problem=True)
    check("bad item in list", {"answer": [2, "x"]}, [2], expect_problem=True)
    check("mixed in/out of range", {"answer": [1, 0, 9, 2]}, [1, 2], expect_problem=True)
    check("string value tolerated", {"answer": "3"}, [3])
    check("float integral tolerated", {"answer": 2.0}, [2])
    check("bool rejected", {"answer": True}, [], expect_problem=True)
    check("empty list", {"answer": []}, [], expect_problem=True)
    check("non-object payload", "garbage", [], expect_problem=True)

    print("Self-test: blink math")
    expected = sum(n * 2 for n in [2, 3])
    if expected != 10:
        failed.append("blink-math")
        print(f"  FAIL expected 10 total presses for [2,3], got {expected}")
    else:
        print(f"  PASS [2,3] -> {expected} total presses "
              f"(2*2 then 3*2), one {PAUSE_BETWEEN_VALUES:.0f}s pause")

    args = getattr(self_test, "args", None)
    if args is not None and args.real_key:
        print("Self-test: real num_lock key press")
        err = real_key_check()
        if err:
            failed.append("real-key")
            print(f"  FAIL {err}")
        else:
            print("  PASS num_lock LED toggled and was restored")

    if failed:
        print(f"SELF-TEST FAILED: {failed}")
        return 1
    print("SELF-TEST PASSED")
    return 0


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def run_listeners():
    key_listener = keyboard.Listener(
        on_press=on_key_press,
        on_release=on_key_release
    )
    mouse_listener = mouse.Listener(
        on_click=on_click
    )

    key_listener.start()
    mouse_listener.start()

    print("Screenshot taker active - hold ` (backtick) and click 2 points on screen")
    print(f"` + 1 fetches the answer and blinks it on Num Lock"
          f"{' (dry-run: no keys pressed)' if DRY_RUN else ''}")
    print("Press Ctrl+C to exit")

    try:
        key_listener.join()
        mouse_listener.join()
    except KeyboardInterrupt:
        print("\nCtrl+C detected - stopping listeners...")
        key_listener.stop()
        mouse_listener.stop()
        key_listener.join()
        mouse_listener.join()
        print("Program terminated.")


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Exam cheat screenshot/answer helper")
    parser.add_argument('--api-base',
                        help=f"override the API base URL (default: {API_BASE})")
    parser.add_argument('--dry-run', action='store_true',
                        help='plan the blinks without pressing num_lock')
    parser.add_argument('--self-test', action='store_true',
                        help='run offline validation and exit')
    parser.add_argument('--real-key', action='store_true',
                        help='with --self-test: also verify a real num_lock '
                             'press toggles the LED')
    parser.add_argument('--blink-now', action='store_true',
                        help='fetch and blink the stored answer once, then '
                             'exit (no global listeners)')
    return parser.parse_args(argv)


def main(argv=None):
    global ANSWER_URL, DRY_RUN
    args = parse_args(argv)
    if args.api_base:
        ANSWER_URL = args.api_base.rstrip('/') + '/answer'
    DRY_RUN = args.dry_run

    if args.self_test:
        self_test.args = args
        return self_test()
    if args.blink_now:
        fetch_and_blink(ANSWER_URL, dry_run=DRY_RUN)
        return 0
    run_listeners()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
