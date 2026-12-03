# 虚拟摄像机按显示时刻取帧（2026-12-03，基于 2.2.3）

现象：采集源 + 补帧 2X（例如 60→30 去重后 VFG 2X 出 60 帧），Veyra 自己的画面是流畅的 60 帧，读虚拟摄像机的直播软件却经常只收到 30 帧，有时又恢复 60；同一台机器上时好时坏。

## 原因

`VirtualCamera::record()` 在呈现命令录制时被调用，用当时的时钟（`clock100ns()`）交给 `CameraGrid::take()` 挑帧，并以网格点作为时间戳。2.2.3 起（deep-perf 2026-11-30 的 P1；2.2.2 没有这一步，那里只有补帧晚到这一种情况），采集帧 GPU 就绪而尚未到期时，`EngineController` 会先调用 `VideoPresenter::prepareAhead()` 录制呈现 blit，到期时只翻转；虚拟摄像机的录制也就发生在 prepareAhead 那一刻。于是：

- 真实帧通常很早就绪，提前若干毫秒被"录制"；
- 补出的帧要等 VFG 完成，接近或晚于自己的期限才被录制（允许晚到约 10.5 ms）。

按录制时刻看，一对真实帧/补帧的间隔一长一短。`CameraGrid` 的 `edge` 是 45% 帧间隔（60 帧消费端约 7.5 ms），提前量与晚到量之和超过约 9 ms 时，补帧会占用下一张真实帧的网格点，之后整段只取每对中的一张，即 30 帧。显示端按各帧实际翻转，仍是 60 帧，所以 Veyra 画面正常而摄像机只有一半。

按 `CameraGrid` 模拟（30 真实 + 30 补帧显示为 60，消费端 60，±0.2 ms 抖动），按录制时刻取帧时保留的比例：

| 真实帧提前 \ 补帧晚到 (ms) | 0 | 2 | 4 | 6 | 8 | 10 |
| --- | --- | --- | --- | --- | --- | --- |
| 0 | 100% | 100% | 100% | 100% | 100% | 50% |
| 4 | 100% | 100% | 100% | 50% | 50% | 50% |
| 8 | 100% | 50% | 50% | 50% | 50% | — |
| 12 | 50% | 50% | 50% | — | — | — |

按显示时刻取帧时，表中所有情况都是 100%。

## 修复

- `PresentCapture::Frame::due100ns`：这一帧应显示的时刻（与 `video_queue_now_100ns` 同一 QPC 100 ns 时钟），未知为 0。
- `EngineController` 对有节奏的采集源（`isCapture && timeline.paced()`）在 `prepareAhead` 和 `present` 时传入 `timeline.deadline(item.pts100ns)`；`VideoPresenter::present/prepareAhead/presentImpl` 原样传进 `PresentCapture::Frame`。文件播放、无节奏来源和图片不传，仍按录制时刻。
- `VirtualCamera::record()` 用 `due100ns`（有时）挑帧并打时间戳。时间戳因此是均匀的显示网格；摄像机模块的自适应延迟本来就按"写入时刻 − 时间戳"调整：提前准备好的帧在时间戳后 3 ms 送出，晚到的帧把延迟抬到它需要的量（上限 2.5 帧），送出仍然均匀。
- 同一帧被录制两次（prepareAhead 的 blit 作废后在 present 时重录）时，第二次的显示时刻相同，网格点已被占用，不会重复送出。
- `VEYRA_VIRTUALCAM_PICK=present`：恢复按录制时刻取帧，用于对照。启用摄像机时日志 `enabled … pick=due|present`。

## 诊断

每 10 秒的 `[virtual-camera] cadence` 行在原有字段后追加：

- `pick=`：取帧依据；
- `real=取/见 generated=取/见`：真实帧、补帧各被看到和取用的数量；
- `withDue=`：带显示时刻的帧数；
- `recordVsDueAvg/Min/Max`：录制时刻减显示时刻（负数为提前准备）；
- `dueJitterRms`：显示时刻本身的抖动；
- `busy=`、`noSlot=`：`record()` 因读回组忙或没有空闲回读槽而丢掉的帧。

`VEYRA_TEST_VIRTUALCAM_TRACE` 的 CSV 末尾追加 `due100ns` 列。

## 验证

- `tests/unit/CameraGridTests.cpp`（`veyra_camera_grid_tests`，无 GPU）：上表 253 种提前/晚到组合按显示时刻全部取到且时间戳间隔一致；按录制时刻最差只取一半；60–240 帧按整数倍进 60/120 在 ±1 ms 抖动下仍严格每 n 帧取一帧；同一帧录两次只取一次；没有显示时刻时与原来相同。
- `tools/virtual_camera_cadence produce … <真实帧提前 ms> <补帧晚到 ms> <due|present>`：合成生产端按上述时序录制，经真实摄像机模块由 DirectShow 消费端读取，比较新旧取帧。

## 限制

- 只覆盖有节奏的采集源；文件播放沿用录制时刻（它的预先准备同样存在，但时钟来自音频，未改动）。
- 补帧被保护逻辑拦下、实际没有生成时，摄像机仍只能拿到真实帧；这不是取帧问题。
