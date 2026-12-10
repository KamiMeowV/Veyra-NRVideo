// SPDX-License-Identifier: GPL-3.0-only
// Which presented frames the virtual camera takes (CameraGrid.h), by the time it
// picks them by (2026-12-03). VirtualCamera::record() feeds the grid the refresh a
// display-locked frame is shown in (2.2.5), else the frame's display deadline when
// the engine knows it (PresentCapture::Frame::due100ns), else the time the frame is
// recorded; VEYRA_VIRTUALCAM_PICK=present leaves unlocked frames at the record time.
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
    std::printf("%s camera grid tests: %d failed\n",failed?"FAIL":"PASS",failed);
    return failed?1:0;
}
