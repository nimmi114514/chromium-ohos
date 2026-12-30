"""Exercise the shared OHOS selection callbacks in a prepared source tree."""
from pathlib import Path
import subprocess
import tempfile
import unittest


HOST = Path(__file__).resolve().parents[1] / 'src/content/browser/renderer_host'


class TouchSelectionTest(unittest.TestCase):
    def test_selection_consumes_only_its_own_gesture_stream(self):
        handler = (HOST / 'render_widget_host_view_event_handler.cc').read_text()
        touch = handler.split('->WillHandleTouchEvent(pointer_state_);', 1)[1].split(
            '  if (handled) {', 1)[0]
        end = handler.index('  HandleGestureForTouchSelection(event);')
        gestures = handler[handler.rindex('#if BUILDFLAG(IS_OHOS)', 0, end):end]

        code = r"""
#include <cassert>
#define BUILDFLAG(x) 1
namespace ui {
enum class EventType { kGestureScrollBegin, kGestureScrollUpdate, kGestureScrollEnd,
                       kScrollFlingStart, kGestureLongPress };
enum class GestureDeviceType { DEVICE_TOUCHSCREEN, DEVICE_TOUCHPAD };
}
using E = ui::EventType;
struct Event {
    E type_;
    bool handled = false;
    ui::GestureDeviceType device = ui::GestureDeviceType::DEVICE_TOUCHSCREEN;
    E type() const { return type_; }
    auto& details() { return *this; }
    auto device_type() { return device; }
    void SetHandled() { handled = true; }
};
struct Handler {
    int scrolls = 0;
    bool selection_owns_touch_ = false;
    Handler* delegate_ = this;
    Handler* selection_controller() { return this; }
    void OnScrollBeginEvent() { ++scrolls; }
    void touch(bool had_no_pointer, bool handled) {
""" + touch + """
    }
    void gesture(Event* event) {
""" + gestures + """
    }
    bool consumed(E type) {
        Event ev{type};
        gesture(&ev);
        return ev.handled;
    }
};
int main() {
    Handler h;
    h.touch(true, false);
    assert(!h.consumed(E::kGestureLongPress));
    h.touch(false, true); // The long press selector has now claimed a MOVE.
    assert(h.consumed(E::kGestureScrollBegin));
    assert(h.consumed(E::kGestureScrollUpdate));
    h.touch(false, false); // UP can reach Blink before the trailing fling.
    assert(h.consumed(E::kScrollFlingStart));
    assert(h.consumed(E::kGestureScrollEnd));
    assert(!h.scrolls);
    h.touch(true, true); // A handle claims DOWN immediately.
    assert(h.consumed(E::kGestureScrollBegin));
    Event pad{E::kGestureScrollBegin, false, ui::GestureDeviceType::DEVICE_TOUCHPAD};
    h.gesture(&pad);
    assert(!pad.handled && !h.scrolls);
    h.touch(true, false); // The next finger is free to pan the document.
    assert(!h.consumed(E::kGestureScrollBegin) && h.scrolls == 1);
    assert(!h.consumed(E::kGestureScrollUpdate));
    assert(!h.consumed(E::kScrollFlingStart));
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'selection'
            subprocess.run(['c++', '-std=c++20', '-x', 'c++', '-', '-o', exe],
                           input=code, text=True, check=True)
            subprocess.run([exe], check=True)

    def test_hold_at_edge_and_cancel(self):
        client = (HOST / 'input/touch_selection_controller_client_aura.cc').read_text()
        belt = next(line for line in client.splitlines()
                    if line.startswith('constexpr int kSelectionEdgeBelt'))
        start = client.index('void TouchSelectionControllerClientAura::MoveRangeSelectionExtent(')
        end = client.index('void TouchSelectionControllerClientAura::InternalClient::', start)
        callbacks = client[start:end]
        code = r"""
#include <algorithm>
#include <cassert>
#define BUILDFLAG(x) 1
#define FROM_HERE 0
namespace base { int Milliseconds(int ms) { return ms; } }
namespace gfx {
struct PointF {
    float X = 0, Y = 0;
    float x() const { return X; }
};
}
struct Surface {
    int fingers = 1;
    float finger_y = 400;
    bool focused = true;
    bool IsShowing() { return true; }
    bool HasFocus() { return focused; }
    Surface* event_handler() { return this; }
    Surface& pointer_state() { return *this; }
    int GetPointerCount() const { return fingers; }
    float GetY(int) const { return finger_y; }
    Surface& GetVisibleViewportSize() { return *this; }
    int height() const { return 800; }
    gfx::PointF last;
    int calls = 0;
    void MoveRangeSelectionExtent(gfx::PointF p) { ++calls; last = p; }
};
struct TouchSelectionControllerClientAura {
    Surface surface;
    Surface *rwhva_ = &surface, *active_client_ = &surface;
    bool handle_drag_in_progress_ = true;
    gfx::PointF edge_extent_;
    struct {
        bool running = false;
        bool IsRunning() { return running; }
        void Start(int, int, auto*, auto) { running = true; }
        void Stop() { running = false; }
    } edge_timer_;
    void MoveRangeSelectionExtent(const gfx::PointF&);
    void ExtendAtViewportEdge();
};
""" + belt + '\n' + callbacks + """
int main() {
    TouchSelectionControllerClientAura a;
    auto& s = a.surface;
    s.finger_y = 780;
    a.MoveRangeSelectionExtent({75, 755});
    assert(!a.edge_timer_.running && s.last.Y == 755);
    s.finger_y = 797;
    a.MoveRangeSelectionExtent({80, 756});
    assert(a.edge_timer_.running);
    a.ExtendAtViewportEdge();
    a.ExtendAtViewportEdge();
    assert(s.calls == 3 && s.last.X == 80 && s.last.Y > 800 && s.last.Y <= 812);
    s.finger_y = 5;
    a.ExtendAtViewportEdge();
    assert(s.last.Y < 0 && s.last.Y >= -12);
    s.finger_y = 350;
    a.ExtendAtViewportEdge();
    assert(!a.edge_timer_.running && s.calls == 4);
    for (int reason = 0; reason < 3; ++reason) {
        s.finger_y = 795;
        a.MoveRangeSelectionExtent({80, 774});
        assert(a.edge_timer_.running);
        s.focused = reason != 0;
        s.fingers = reason == 1 ? 0 : reason == 2 ? 2 : 1;
        a.ExtendAtViewportEdge();
        assert(!a.edge_timer_.running && s.calls == 4);
        s.focused = true;
        s.fingers = 1;
    }
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'edge'
            subprocess.run(['c++', '-std=c++20', '-x', 'c++', '-', '-o', exe],
                           input=code, text=True, check=True)
            subprocess.run([exe], check=True)


if __name__ == '__main__':
    unittest.main()
