# Virtual camera: frames presented without the display lock (2026-12-10)

Unofficial test build on top of 2.2.5. Only `veyra_qml_ui.exe` changes.

## What 2.2.5 does

2.2.5 picks virtual camera frames by the refresh a frame is shown in when the
presentation is display locked (`DisplayLockedPacing`, `PresentCapture::Frame::pacingOffset100ns`).
The lock needs a live frame-generation stream, Automatic display sync, no custom
output rate and no VRR (`DisplayLockedPacing::eligible`, including
`driverVrr = !virtualGrid && (vrr.enabled || vrr.inVrrMode)`).

Without the lock the offset is 0 and the camera picks frames by the time they are
presented. A paced capture frame is presented at its deadline, but a generated one
only once frame generation finishes, up to the late-frame grace (10 ms or more)
after its deadline. A late generated frame can then take the next real frame's
grid point: the camera keeps one frame of each pair, half the presented rate,
while the window shows all of them.

Logs from a two-monitor setup showed sessions where the lock could not apply:
a 120 Hz monitor in VRR mode (`displayInVrrMode=true`), and a fixed 60 Hz monitor
(`monitorSupportsVrr=false`) for which the driver still reported VRR enabled
(`active=true`) right after the window moved to it.

## What changes

- `EngineController`: for a paced capture frame presented without a lock decision,
  the presenter gets the frame's `timeline.deadline` (`VideoPresenter::cameraDue`,
  used once by the next present).
- `PresentCapture::Frame`: `pacingLocked` (the frame was display locked) and
  `due100ns` (its deadline, QueryPerformanceCounter 100 ns; 0 when unknown).
- `VirtualCamera::record`:
  - display locked: as 2.2.5, the refresh time;
  - otherwise, with a deadline within 50 ms of now: the deadline;
  - otherwise: the present time.
- `VEYRA_VIRTUALCAM_PICK=present` keeps unlocked frames at the present time
  (2.2.5's picking) for comparison.
- The 10 s `cadence` log line adds `pickLock`, `pickDue`, `pickPresent`, frames taken
  and seen per kind (`real`, `generated`), present time minus deadline for frames
  picked by their deadline (`presentVsDueAvg`, `presentVsDueMax`) and frames record()
  lost to a busy readback group (`busy`) or no free slot (`noSlot`). The enable line
  adds `unlockedPick=due|present`.
- `VEYRA_TEST_VIRTUALCAM_TRACE` adds `pick100ns`, `pick` (0 present, 1 lock,
  2 deadline) and `due100ns` columns.

## Tests

- `veyra_camera_grid_tests` (`tests/unit/CameraGridTests.cpp`, no GPU): real frames
  0-16 ms early and generated frames 0-10.5 ms late at 60 into 60 keep every frame
  when picked by display time; by present time some timings keep only half.
- `tools/virtual_camera_cadence produce ... <real early ms> <generated late ms> <due|present>`:
  a synthetic 2X producer on the camera queue, read back through the camera module.
