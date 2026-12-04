// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include <algorithm>
#include <cstdint>

namespace veyra::engine {
// Which presented frames the virtual camera takes, and the time it stamps them
// with (2026-11-17). Veyra presents 60-240 frames a second (frame generation
// 2X-4X); the camera takes the frame nearest each point of its own even grid at
// the consumer's rate and stamps it with that grid point, so the camera module
// can hand frames out evenly whatever the presentation jitter.
//
// A frame counts for the next grid point from `edge` before it, where edge is
// 45 % of the shorter of the camera interval and the presented-frame interval:
// the frame before is then always outside, even at 240 presented frames a second
// (a fixed quarter of the camera interval sat exactly on that frame there). A
// frame nearer a later point moves the grid on; a long gap starts it again. The
// grid follows the presentation timing slowly (1/16 per frame), so drift between
// the display's rhythm and the clock never walks frames onto the edge. Simulated
// over 60 s with +-1 ms presentation jitter, every integer ratio (60-240 frames
// into 60 or 120) takes exactly every n-th frame. Times: 100 ns, one clock
// (video_queue_now_100ns).
//
// One point later instead of a drop (2026-12-04). take(..., later = true) is for a
// presented rhythm about as fast as the camera's (`matched`: frame generation 2X at
// 60 into a 60 fps consumer). When display times move by a few ms (the presentation
// timeline changing its phase, a frame shown late), two frames fall on one grid
// point and the point after it stays empty: the camera dropped one and repeated
// the other, a skip and a repeat in its stream. Now the second frame takes the next
// point instead, and the empty point after a pair is where it gets back to its own
// point: no drop, no repeat, a frame at most one point late. Only a frame that would
// land two points after its own is dropped (more frames than points). Above the
// camera's rate (3X, 4X) frames are dropped as before: there `later` is not used.
// A frame moved one point later is stamped one interval later, so the camera's own
// delay has to cover it: VirtualCamera stamps these frames bufferDelay after their
// point, and the camera module's adaptive delay then never has to rise.
struct CameraGrid {
    int64_t next = 0;   // the next grid point; 0 = none yet
    int64_t last = 0;   // the previous presented frame
    int64_t period = 0; // presented-frame interval, smoothed
    int64_t rhythm = 0; // the same over about a second (1/64 a frame): what `matched` looks at
    // Counts for the log: frames placed one point after their own, frames dropped because
    // their point was taken, grid points left without a frame (the camera repeats there).
    uint64_t movedLater = 0, pointTaken = 0, emptyPoints = 0;
    // The presented rhythm is about as fast as the camera's, and not faster: its interval is
    // at least 90 % of the camera's (2X at 60 into 60, with or without the game missing
    // frames). Over a second, so display times moving by a few ms do not switch it.
    bool matched(int64_t interval) const { return rhythm > 0 && rhythm * 10 >= interval * 9; }
    // How long after its grid point a buffered frame is stamped: the latest a frame's display
    // time can trail the point it is placed on (half an interval), plus 20 ms for a generated
    // frame presented up to the late-frame grace after its display time, its readback and its
    // write into the queue; at most 2.5 intervals, so the queue's six slots hold what waits.
    static int64_t bufferDelay(int64_t interval) { return std::min<int64_t>(interval / 2 + 200000, interval * 5 / 2); }
    // The grid time for a frame presented at `now`, or -1: skip it.
    int64_t take(int64_t now, int64_t interval, bool later = false) {
        if (interval <= 0) return -1;
        const bool same = last && now == last; // the same display time again: the same frame
        if (last && now > last && now - last < interval * 4) {
            period = period ? period + (now - last - period) / 8 : now - last;
            rhythm = rhythm ? rhythm + (now - last - rhythm) / 64 : now - last;
        }
        last = now;
        // Buffered, a frame belongs to the nearest point (half an interval either side): a phase
        // moving later then leaves a point empty as surely as one moving earlier fills one twice,
        // and the empty one takes the moved frames back to their own points.
        const int64_t edge = later ? interval / 2 : period ? std::min(interval, period) * 9 / 20 : interval / 4;
        if (next && (now - next > interval * 4 || next - now > interval * 4)) next = 0; // a pause or a stall
        if (!next) next = now;
        if (now >= next + interval - edge) {
            const int64_t skip = (now - next + edge) / interval;
            emptyPoints += uint64_t(skip);
            next += skip * interval;
        }
        int64_t own = next; // the point this frame belongs to
        if (now + edge < next) { // this frame's grid point is already taken
            if (!later || same || now + edge < next - interval) { ++pointTaken; return -1; }
            own = next - interval;
            ++movedLater;
        }
        const int64_t at = next;
        next = at + interval + (now - own) / 16;
        return at;
    }
    void reset() { next = last = period = rhythm = 0; movedLater = pointTaken = emptyPoints = 0; }
};
}
