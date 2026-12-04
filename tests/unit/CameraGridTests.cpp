// SPDX-License-Identifier: GPL-3.0-only
// Which presented frames the virtual camera takes (CameraGrid.h), by the time it
// picks them by (2026-12-03). VirtualCamera::record() feeds the grid each frame's
// display time (PresentCapture::Frame::due100ns) when it is known, else the time
// the frame is recorded; VEYRA_VIRTUALCAM_PICK=present keeps the record time.
//
// A paced capture frame is recorded when it is presented: a real frame at its
// deadline, a generated one (frame generation 2X) only once frame generation
// finishes, which can be up to the late-frame grace (10 ms or more) after its
// deadline. By record time the pair then sits a few ms apart and the grid keeps one
// of each: half the presented rate.
#include "veyra/engine/CameraGrid.h"
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <random>
#include <utility>
#include <vector>

namespace {
constexpr int64_t ms=10000; // 100 ns units
struct Shown {int64_t due,recorded;bool generated;};
struct Result {unsigned presented=0,taken=0,doubled=0,skipped=0;int64_t stampError=0;};

// `fps` frames a second shown evenly; every `ratio`-th one real, the others generated.
// Real frames are recorded `realEarly` before their display time, generated ones
// `generatedLate` after it; `jitter` (100 ns) moves both times of a frame together.
std::vector<Shown> shown(double fps,unsigned ratio,int64_t realEarly,int64_t generatedLate,int64_t jitter,unsigned seconds,unsigned seed){
    std::mt19937 random(seed);std::uniform_int_distribution<int64_t> spread(-jitter,jitter);
    std::vector<Shown> out;const double period=1e7/fps;int64_t last=0;
    for(unsigned n=0;n<unsigned(fps*seconds);++n){
        const bool generated=n%ratio!=0;
        const int64_t due=10000000+int64_t(double(n)*period)+(jitter?spread(random):0);
        // Frames are recorded in presentation order.
        const int64_t recorded=std::max(last,generated?due+generatedLate:due-realEarly);
        out.push_back({due,recorded,generated});last=recorded;
    }
    return out;
}
// What VirtualCamera::record() asks the grid; the first second is warm-up.
Result pick(const std::vector<Shown>& frames,int64_t interval,bool byDue){
    veyra::engine::CameraGrid grid;Result r;int64_t previous=-1;
    for(const auto& f:frames){
        const int64_t stamp=grid.take(byDue&&f.due>0?f.due:f.recorded,interval);
        if(f.due<20000000)continue;
        ++r.presented;if(stamp<0)continue;
        ++r.taken;
        if(previous>=0){
            const int64_t step=stamp-previous;
            if(step<interval/2)++r.doubled;
            if(step>interval*3/2)++r.skipped;
            r.stampError=std::max<int64_t>(r.stampError,std::llabs(step-interval*((step+interval/2)/interval)));
        }
        previous=stamp;
    }
    return r;
}
// The game misses a frame: 30 fps content captured at 60 shown with 2X, each real frame 33 ms
// after the last except after every `every`-th, 50 ms. Real frames are recorded when shown, the
// generated one between two real ones (their midpoint) `generatedLate` after it.
std::vector<Shown> missed(unsigned seconds,unsigned every,int64_t generatedLate,int64_t jitter,unsigned seed){
    std::mt19937 random(seed);std::uniform_int_distribution<int64_t> spread(-jitter,jitter);
    std::vector<Shown> out;int64_t t=10000000,last=0;
    for(unsigned n=0;t<10000000+int64_t(seconds)*10000000;++n){
        const int64_t step=n%every==every-1?500000:333333;
        const int64_t real=t+(jitter?spread(random):0),mid=t+step/2+(jitter?spread(random):0);
        out.push_back({real,std::max(last,real),false});last=std::max(last,real);
        out.push_back({mid,std::max(last,mid+generatedLate),true});last=std::max(last,mid+generatedLate);
        t+=step;
    }
    return out;
}
// 2X at `fps`, the display timeline moving `step` earlier for `every` seconds, then back.
std::vector<Shown> phaseSteps(double fps,int64_t step,unsigned every,unsigned seconds,unsigned seed){
    std::mt19937 random(seed);std::uniform_int_distribution<int64_t> spread(-2000,2000);
    std::vector<Shown> out;const double period=1e7/fps;int64_t last=0;
    for(unsigned n=0;n<unsigned(fps*seconds);++n){
        const int64_t base=int64_t(double(n)*period);
        const int64_t due=10000000+base-((base/10000000/every)%2?step:0)+spread(random);
        const int64_t recorded=std::max(last,due);
        out.push_back({due,recorded,n%2!=0});last=recorded;
    }
    return out;
}
// What VirtualCamera::record() does when buffering (later) or by display time alone; the first
// second is warm-up. Also how far each taken frame's point is after its display time, and how
// far its write (recorded + 3 ms readback) is after its stamp: the camera module's delay rises
// above its 3 ms floor whenever that is positive.
struct Buffered {unsigned presented=0,taken=0,moved=0,empty=0,doubled=0;int64_t maxLate=0,writeAfterStamp=-1000000000,writeAfterStampAtDue=-1000000000;};
Buffered buffered(const std::vector<Shown>& frames,int64_t interval,bool later){
    veyra::engine::CameraGrid grid;Buffered r;int64_t previous=-1;
    const int64_t delay=veyra::engine::CameraGrid::bufferDelay(interval);
    for(const auto& f:frames){
        const uint64_t moved=grid.movedLater;
        const int64_t point=grid.take(f.due>0?f.due:f.recorded,interval,later&&f.due>0&&grid.matched(interval));
        if(f.due<20000000){if(point>=0)previous=point;continue;}
        ++r.presented;if(point<0)continue;
        ++r.taken;r.moved+=unsigned(grid.movedLater-moved);
        r.maxLate=std::max(r.maxLate,point-f.due);
        r.writeAfterStamp=std::max(r.writeAfterStamp,f.recorded+30000-(point+delay));
        r.writeAfterStampAtDue=std::max(r.writeAfterStampAtDue,f.recorded+30000-point);
        if(previous>=0){
            const int64_t step=point-previous;
            if(step<interval/2)++r.doubled;
            if(step>interval*3/2)r.empty+=unsigned((step+interval/2)/interval-1);
        }
        previous=point;
    }
    return r;
}
std::vector<int64_t> stamps(const std::vector<Shown>& frames,int64_t interval,bool later){
    veyra::engine::CameraGrid grid;std::vector<int64_t> out;
    for(const auto& f:frames)out.push_back(grid.take(f.due,interval,later&&grid.matched(interval)));
    return out;
}
}

int main(){
    int failed=0;
    auto check=[&](bool ok,const char* label){std::printf("%s %s\n",ok?"PASS":"FAIL",label);if(!ok)++failed;};
    constexpr int64_t camera60=10000000/60,camera120=10000000/120;

    // 30 real + 30 generated shown at 60, a 60 fps consumer: every frame by display time,
    // however early the real frames were recorded or late the generated ones arrived.
    {
        bool all=true,even=true;unsigned worstByRecord=1000000,cases=0;
        for(int64_t early=0;early<=16*ms;early+=ms)for(int64_t late=0;late<=105000;late+=5000){
            if(early+late>16*ms)continue; // recording stays in presentation order
            const auto frames=shown(60,2,early,late,2000,20,unsigned(early+late));
            const auto byDue=pick(frames,camera60,true),byRecord=pick(frames,camera60,false);
            all=all&&byDue.taken==byDue.presented&&byDue.doubled==0;
            even=even&&byDue.stampError<=ms/10;
            worstByRecord=std::min(worstByRecord,byRecord.taken*100/byRecord.presented);++cases;
        }
        std::printf("INFO 30+30 at 60 into 60: %u timing cases, by record time the worst kept %u%% of the frames\n",cases,worstByRecord);
        check(all,"2X at 60 into 60 by display time: every frame taken once, real 0-16 ms early, generated 0-10.5 ms late");
        check(even,"2X at 60 into 60 by display time: stamps one camera interval apart (within 0.1 ms)");
        check(worstByRecord<=55,"2X at 60 into 60 by record time (as before): some timings keep only about half the frames");
    }
    // Real frames recorded 12 ms before they are shown, generated ones on time.
    {
        const auto frames=shown(60,2,12*ms,0,2000,20,7);
        const auto byDue=pick(frames,camera60,true),byRecord=pick(frames,camera60,false);
        std::printf("INFO real 12 ms early, generated on time: by display time %u/%u, by record time %u/%u\n",byDue.taken,byDue.presented,byRecord.taken,byRecord.presented);
        check(byDue.taken==byDue.presented,"real frames recorded 12 ms ahead: all 60 a second taken by display time");
        check(byRecord.taken*2<=byRecord.presented+2,"real frames recorded 12 ms ahead: by record time only one of each pair (30 a second)");
    }
    // Real frames presented on time, generated ones late by most of the late-frame grace
    // (frame generation finishing after its deadline).
    {
        const auto frames=shown(60,2,0,100000,2000,20,13);
        const auto byDue=pick(frames,camera60,true),byRecord=pick(frames,camera60,false);
        std::printf("INFO real on time, generated 10 ms late: by display time %u/%u, by record time %u/%u\n",byDue.taken,byDue.presented,byRecord.taken,byRecord.presented);
        check(byDue.taken==byDue.presented,"generated frames 10 ms late: all 60 a second taken by display time");
        check(byRecord.taken*2<=byRecord.presented+2,"generated frames 10 ms late: by record time only one of each pair (30 a second)");
    }
    // 120 fps consumer, 2X at 60: each frame once, none twice.
    {
        const auto frames=shown(60,2,12*ms,8*ms,2000,20,11);
        const auto byDue=pick(frames,camera120,true);
        check(byDue.taken==byDue.presented&&byDue.doubled==0,"2X at 60 into 120 by display time: each frame taken once");
    }
    // As before: whole ratios with +-1 ms jitter take exactly every n-th frame, by display time.
    {
        struct Ratio {double fps;int64_t interval;unsigned every;};
        bool exact=true;
        for(const auto& r:{Ratio{60,camera60,1},Ratio{120,camera60,2},Ratio{180,camera60,3},Ratio{240,camera60,4},
                          Ratio{120,camera120,1},Ratio{240,camera120,2}}){
            const auto frames=shown(r.fps,unsigned(r.every),0,0,ms,60,unsigned(r.fps)+r.every);
            const auto byDue=pick(frames,r.interval,true);
            // The counted window need not start on a taken frame: +-1 frame.
            const bool ok=byDue.doubled==0&&byDue.skipped==0&&std::llabs(int64_t(byDue.taken*r.every)-int64_t(byDue.presented))<int64_t(r.every);
            if(!ok)std::printf("INFO %.0f fps into %lld: %u of %u\n",r.fps,(long long)(10000000/r.interval),byDue.taken,byDue.presented);
            exact=exact&&ok;
        }
        check(exact,"60-240 fps into 60/120 with +-1 ms jitter: exactly every n-th frame (as before)");
    }
    // A frame whose first recording was dropped and recorded again has the same display time:
    // by display time the second one finds its grid point taken.
    {
        veyra::engine::CameraGrid grid;int64_t due=10000000;unsigned taken=0;
        for(unsigned n=0;n<600;++n,due+=camera60){
            taken+=grid.take(due,camera60)>=0;
            if(n%7==3)taken+=grid.take(due,camera60)>=0;
        }
        check(taken==600,"the same frame recorded twice is taken once");
    }
    // Without a display time (file playback, an unpaced source) the record time is used, as before.
    {
        auto frames=shown(60,2,0,0,ms,20,3);
        for(auto& f:frames)f.due=0;
        const auto byDue=pick(frames,camera60,true),byRecord=pick(frames,camera60,false);
        check(byDue.taken==byRecord.taken&&byDue.presented==byRecord.presented,"no display time: picked by record time, as before");
    }
    // Buffered (2026-12-04, VirtualCamera's default): by display time, and a frame whose point is
    // taken goes one point later while the presented rhythm matches the camera's (CameraGrid.h).
    {
        // Display times moving +-7 ms (the presentation timeline's phase, frames shown late):
        // by display time alone two frames share a point now and then, one is dropped and the
        // point after the pair repeats; buffered, none is dropped and the pair's empty point is
        // where the late one gets back to its own.
        const auto frames=shown(60,2,0,60000,7*ms,60,21);
        const auto byDue=buffered(frames,camera60,false),later=buffered(frames,camera60,true);
        std::printf("INFO display times +-7 ms, 60 into 60: by display time %u/%u taken, %u empty points; buffered %u/%u, %u empty, %u moved one point later\n",
            byDue.taken,byDue.presented,byDue.empty,later.taken,later.presented,later.empty,later.moved);
        check(byDue.taken<byDue.presented&&byDue.empty>0,"display times +-7 ms by display time alone: some frames dropped and points repeated (as test 2026-12-03)");
        check((later.presented-later.taken)*20<=byDue.presented-byDue.taken&&later.doubled==0,"display times +-7 ms buffered: at most a twentieth of the frames dropped before, in order");
        check(later.empty*20<=byDue.empty,"display times +-7 ms buffered: the empty points after a shared point are gone");
        check(later.maxLate<=camera60*3/2,"buffered: no frame stamped more than 1.5 intervals after its display time");
        check(later.writeAfterStamp<=0,"buffered: every frame is written (recorded + 3 ms readback) before its stamp: the module's delay never rises");
    }
    {
        // The game misses a frame now and then (30 fps content, the next real frame 50 ms after the
        // last instead of 33): the generated frame between them is shown 25 ms after the real one
        // and recorded up to 10 ms late. The point after it stays empty either way (no frame
        // exists for it), buffered or not; nothing is dropped and the module's delay stays put.
        const auto frames=missed(60,40,100000,2000,5);
        const auto byDue=buffered(frames,camera60,false),later=buffered(frames,camera60,true);
        std::printf("INFO a missed game frame every 40: by display time %u/%u, %u empty; buffered %u/%u, %u empty, write after stamp %.1f ms by display time %.1f ms buffered\n",
            byDue.taken,byDue.presented,byDue.empty,later.taken,later.presented,later.empty,
            double(byDue.writeAfterStampAtDue)/ms,double(later.writeAfterStamp)/ms);
        check(later.taken==later.presented&&byDue.taken==byDue.presented,"missed game frames: every frame taken, buffered or not");
        check(later.empty==byDue.empty&&later.empty>0,"missed game frames: one empty point each, buffered or not (it needs a frame that does not exist)");
        check(later.writeAfterStamp<=0&&byDue.writeAfterStampAtDue>0,"missed game frames: by display time the late frame forces the module's delay up; buffered it never does");
        check(later.moved==0,"missed game frames: no frame moved later (no extra delay when nothing collides)");
    }
    {
        // The presentation timeline steps its phase 8 ms earlier and back every 2 s: by display time
        // each earlier step drops a frame; buffered, the step earlier moves frames one point later
        // and the step back returns them.
        const auto frames=phaseSteps(60,8*ms,2,30,9);
        const auto byDue=buffered(frames,camera60,false),later=buffered(frames,camera60,true);
        std::printf("INFO phase steps of 8 ms: by display time %u/%u, %u empty; buffered %u/%u, %u empty, %u moved\n",
            byDue.taken,byDue.presented,byDue.empty,later.taken,later.presented,later.empty,later.moved);
        check(byDue.taken<byDue.presented,"phase steps by display time alone: frames dropped");
        check(later.taken==later.presented&&later.doubled==0,"phase steps buffered: every frame taken, in order");
    }
    {
        // Above the camera's rate nothing changes: the same frames and stamps as by display time.
        bool same=true;
        for(const auto& r:{std::pair<double,int64_t>{90,camera60},{120,camera60},{180,camera60},{240,camera60},{240,camera120}}){
            const auto frames=shown(r.first,1,0,0,ms,30,unsigned(r.first)+7);
            same=same&&stamps(frames,r.second,false)==stamps(frames,r.second,true);
        }
        check(same,"buffered above the camera's rate (90-240 into 60/120): the same frames and points as before");
    }
    {
        // 72 shown into 60: 12 a second more than points; buffered drops them, none two points late.
        const auto frames=shown(72,1,0,0,ms,30,17);
        const auto later=buffered(frames,camera60,true);
        const unsigned extra=later.presented-later.taken;
        std::printf("INFO 72 into 60 buffered: %u/%u taken, %u moved, %u empty\n",later.taken,later.presented,later.moved,later.empty);
        check(later.doubled==0&&later.moved==0&&stamps(frames,camera60,false)==stamps(frames,camera60,true),
              "72 into 60 (faster than the camera): dropped as before, nothing moved later");
        (void)extra;
    }
    {
        // The same frame recorded twice is still taken once when buffered.
        veyra::engine::CameraGrid grid;int64_t due=10000000;unsigned taken=0;
        for(unsigned n=0;n<600;++n,due+=camera60){
            taken+=grid.take(due,camera60,grid.matched(camera60))>=0;
            if(n%7==3)taken+=grid.take(due,camera60,grid.matched(camera60))>=0;
        }
        check(taken==600,"buffered: the same frame recorded twice is taken once");
    }
    check(veyra::engine::CameraGrid::bufferDelay(camera60)>=26*ms&&veyra::engine::CameraGrid::bufferDelay(camera60)<=30*ms&&
          veyra::engine::CameraGrid::bufferDelay(camera120)<=camera120*5/2&&veyra::engine::CameraGrid::bufferDelay(10000000/30)<=40*ms,
          "buffer delay: about 28 ms at 60, within 2.5 intervals at 120, under 40 ms at 30");
    std::printf("%s camera grid tests: %d failed\n",failed?"FAIL":"PASS",failed);
    return failed?1:0;
}
