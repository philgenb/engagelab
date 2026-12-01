# EngageLab

An interactive tool for recording and exploring multimodal data during video game sessions.

- `pipeline/`: independent Python LSL discovery, recording, and demo publishers.
- `backend/`: FastAPI session and recording API.
- `frontend/`: React + TypeScript interface.
- `data/`: local recordings, excluded from Git.
- `tests/`: pipeline and API checks.

## Run locally

Requires Python 3.11+, Node.js 22.12+, and liblsl. If pylsl cannot load liblsl on macOS,
install it with `brew install labstreaminglayer/tap/lsl`.
Recording uses the official LabRecorder CLI. Build it once locally (C++20 compiler
required, e.g. Xcode Command Line Tools on macOS or Visual Studio Build Tools on Windows):

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev,xdf-build]'
python scripts/setup_labrecorder.py
uvicorn engagelab_backend.app:app --host 127.0.0.1 --port 8000
```

In another terminal:

```sh
cd frontend
npm ci
npm run dev
```

Open the Vite URL. Run `engagelab demo` in a third terminal to publish synthetic heart-rate,
input, and gameplay metrics, then refresh and select the streams in the interface.
API documentation: <http://127.0.0.1:8000/docs>.

The setup builds pinned LabRecorder/liblsl sources into `.tools/labrecorder/` without a GUI
or system-wide installation. The sources' licenses are included there. An existing
LabRecorderCLI can instead be selected with `ENGAGELAB_LABRECORDER=/absolute/path/to/LabRecorderCLI`
(use `LabRecorderCLI.exe` on Windows), or placed on `PATH`. Without it, session start reports
an installation error. `pyxdf` is installed with EngageLab for offline clock synchronization.

## PyCharm

Open `engagelab/` as the project. Shared configurations are in `.run/` and use
`.venv/bin/python`: **EngageLab Demo Streams**, **EngageLab Discover Streams**,
**EngageLab Record Demo**, and **EngageLab Backend**. Start Demo Streams before
Record Demo. Stop the demo publisher manually when finished.
**EngageLab Setup LabRecorder** runs the one-time native build using the same interpreter.

## Screen recording stream

Install the optional capture dependencies with `pip install -e '.[screen]'`.
Start **EngageLab Screen Stream** in PyCharm, or run:

```sh
engagelab screen --list-monitors
engagelab screen --monitor 1 --fps 30 --max-width 1280 --crf 23
```

In the frontend, discover streams, select **Screen recording**, and start a session.
**Live monitor** shows the gameplay preview during recording. Stop and save the session,
then open **View session** to play the MP4 or download it. Restart an already running
backend and both video publishers after updating to XDF recording. Video frame markers now
use int32, which LabRecorder supports; the earlier int64 video streams must be restarted.

The publisher runs until stopped, but only captures pixels during a session started by
EngageLab. Session start/stop controls the video through an authenticated loopback HTTP
connection; LSL carries the frame markers. A generic LSL subscriber alone does not start
video recording. The publisher and backend must run on the same computer and use the same
data directory (`ENGAGELAB_DATA_DIR`, or `--data-dir` for the CLI). The control port is
allocated automatically. Stop a recording in EngageLab before stopping the publisher.
On macOS, allow Screen & System Audio Recording for the application running Python
(e.g. PyCharm or Terminal) in System Settings > Privacy & Security, then restart it.

Video is saved directly as H.264 MP4 in the session directory, e.g. `stream_00.mp4`.
Each LSL sample contains a zero-based frame index in one int32 channel, with a capture
timestamp estimated from the midpoint of clock readings before and after the screen grab.
The stream has an irregular nominal rate because capture timing can vary. `--fps` sets
the target rate; `--crf` sets H.264 quality (lower is better, default 23). Capture is
video-only, without audio. XML metadata contains resolution, capture settings and the
video path template.

MP4 presentation timestamps preserve actual capture intervals, relative to the first
frame. `stream_00.frames.jsonl` maps every video frame to its original LSL timestamp and
video time. `recording.xdf` contains the received LSL markers and clock offsets alongside
the other selected streams. `session.json` links the video and timing file to the XDF
stream UID. Use the synchronized frame times for alignment rather than frame index
divided by target FPS. Recording boundaries apply to the received markers; the video can
contain a few additional frames while the publisher processes the stop request.

Live preview uses a reduced JPEG image at up to 5 fps over one streaming connection to
the backend. It does not send images over LSL or change the configured MP4 capture rate.
The connection closes when leaving the view or stopping the session. Preview failures
offer a manual retry, and missing frame markers produce a warning in the monitor.
Existing JPEG/JSONL recordings remain unchanged and are not automatically converted.

## Webcam stream

Install the optional dependencies with `pip install -e '.[webcam]'`, or use
`pip install -e '.[screen,webcam]'` for both video sources. Start **EngageLab Webcam Stream**
in PyCharm, or run:

```sh
engagelab webcam --device 0 --fps 30 --width 1280 --height 720 --crf 23
```

Restart the backend after upgrading, discover streams in the frontend, and select
**Webcam** alongside **Screen recording** or other modalities. Both sources start and stop
with the session. The recording monitor shows a preview for each selected video source;
session details provide gameplay with a webcam overlay and MP4 downloads after stopping.
Webcam defaults to camera index 0; try `--device 1` for another camera. On macOS, allow Camera access for
PyCharm or Terminal in System Settings > Privacy & Security and restart the application
if necessary. Close other applications using the camera if it cannot be opened.

Enable **Track head position and movement** in the Webcam template settings to also record
**Head tracking**. The stream uses the webcam's capture timestamps and works with the existing
webcam dependencies. It contains the face center and width relative to the camera image,
movement speed as a percentage of the image diagonal per second, and a face-detected flag.
The detector samples up to 10 frames per second. Positions and movement are missing when
no frontal face is detected. For a standalone publisher, use `engagelab webcam --head-tracking`
and select both **Webcam** and **Head tracking** in the discovered sources.

Enable **Estimate webcam pulse (rPPG)** in the Webcam settings to record estimated pulse
in BPM and a spectral quality score. The first estimate needs 12 seconds of usable face
video at an effective rate of at least 10 fps. Use 30 fps and even lighting for capture.
The trailing measurement window ends at the published webcam timestamp. Pulse estimation
combines spectra from the forehead and both cheeks where usable. The quality score is
the fraction of in-band power near the spectral peak. BPM is omitted below 0.55.
Motion and lighting changes can affect the estimates.
For a standalone publisher, use `engagelab webcam --rppg` and select both
**Webcam** and **Webcam pulse (rPPG)**.

Enable **Estimate facial expressions** in the Webcam settings to record the local
OpenCV Zoo model's seven expression scores at up to 4 Hz. The scores describe visible
facial expressions and share the capture timestamps of the webcam video. Scores are
missing when there is no detectable, alignable face. For a standalone publisher, use
`engagelab webcam --facial-expressions` and select both **Webcam** and **Facial expressions**.

The camera is opened only when an EngageLab session starts, and released on stop or capture
failure. Merely running the publisher or discovering streams does not activate it.
The webcam uses the same local control protocol, data directory and file layout as the
screen source. Each video gets its own stream index, e.g. `stream_00.mp4` for the screen
and `stream_01.mp4` for the webcam, depending on selection order. The webcam records video
without audio, with zero-based LSL frame markers and a `.frames.jsonl` timing file.

FPS and camera resolution are requests to the device, which may provide different values.
Output is padded to the configured dimensions while preserving the captured aspect ratio.
Timestamps use the LSL clock immediately after a successful camera read, before encoding;
camera exposure and driver buffering latency are not corrected. Preview remains capped
at 5 fps. Actual device permissions and performance need checking on the target camera.

## Keyboard and mouse activity

```sh
pip install -e '.[input]'
engagelab input
```

In **New recording → Source templates**, enable **Input Activity** to start the publisher
with the session. You can also start **EngageLab Input Activity** in PyCharm and select it
through **Discover streams**.
On macOS, allow **Input Monitoring** in **System Settings > Privacy & Security** for
the app launching the command, such as PyCharm or Terminal. Quit and reopen that app
after granting access.

In the Input Activity settings, focus **Marker shortcut** and press a key or key combination.
While recording with Input Activity enabled, the combination adds a `shortcut` session marker,
including while the game is focused.

LabRecorder writes timestamped key presses and releases, mouse button events, and nonzero
mouse movement to `recording.xdf`. Repeated key-down events for a held key are skipped.
Keyboard events record the number of keys held after the event. Releases also record the
hold duration for that key. The outlet stores mouse button codes and movement distance
and omits key identities and pointer coordinates. Games that lock or recenter the pointer
can affect the measured distance.

**Input sum window (seconds)** sets the session's default width for the analysis. Analysis
sums events from XDF in windows anchored at session start, including a shorter final window
if needed. Change the width in **Analysis** to recalculate the sums. Existing one-second
recordings retain their original charts and resolution.

**Source templates** can also start and configure webcam and screen publishers for a session.
**Discover streams** remains available for external publishers. The setup accepts a participant
ID, game ID and game URL. The live monitor can add baseline and game markers
to the XDF recording. Select a marker in **Analysis** to jump to its time.

## Synchronized playback

Gameplay is displayed with the webcam in the upper-right corner, in live view and session
playback. The initial view uses half the window height; corner handles resize the gameplay
and webcam while preserving their aspect ratios. The webcam can be dragged within gameplay
and stays inside its boundaries, including after resizing or entering fullscreen. Layout
preferences are remembered in the browser; **Reset layout** restores the defaults.
Fullscreen expands both layers together. Recorded videos share play/pause, a session
timeline and playback speed.

The backend imports `recording.xdf` with `pyxdf`, enabling offline clock synchronization
and clock-reset handling while preserving recorded acquisition intervals (dejittering
is disabled). An internal LSL marker stream records session start/stop and includes the
video file associations. Its corrected timestamps define the common session timeline.
Video frame indices from XDF are joined with each video's `.frames.jsonl` presentation
times. The player uses this per-frame mapping, including different start times and clock
drift correction, rather than starting
both MP4s at zero. Outside a source's recorded interval it shows a placeholder. Seeking
updates every video, buffering pauses the common clock, and playback drift is corrected.
Browser decoding and rendering still limit display precision; this is not a guarantee of
frame-accurate presentation. Live JPEG previews remain independent low-rate previews.

Restart the backend after updating to enable the `video-timing` API. Synchronization data
is loaded once per opened session, without continuous timing requests during playback.
Existing JSONL sessions use the previous reader and remain available without conversion.

## Session analysis

Open **Session library → View session → Analysis**. Each recorded numeric channel has
its own chart on the shared playback timeline. Click a chart or its **Peak** button to
seek, use the window selector to zoom in, and use the checkboxes to show or hide sources.
Gaps are left blank. Sessions with only sensor data can use the same playback controls.

## Record without the UI

With the demo publisher running:

```sh
engagelab discover
engagelab record --name "Pilot 01" --game "Demo" --demo-streams --duration 10
```

For real sources, repeat `--stream UID` using UIDs from `engagelab discover`.
Other devices must already publish LSL streams.

New sessions contain:

- `recording.xdf`: all selected LSL streams, original samples/timestamps, XML headers,
  clock offsets and an internal session marker stream, written by
  [LabRecorder](https://github.com/labstreaminglayer/App-LabRecorder). Raw non-finite values
  are preserved. Samples before/after the session markers are retained in XDF and excluded
  from session playback and final sample counts.
- `session.json`: session details, stream UIDs, file associations and recording status.
- `stream_XX.mp4` and `stream_XX.frames.jsonl`: video and exact frame presentation times.
- `stream_XX.xml`: an additional readable copy of each selected stream's metadata.
- `events.jsonl` and `labrecorder.log`: session events and recorder diagnostics.

There are no new per-stream JSONL measurement files or separate `clock_offsets.jsonl`.
**Download XDF** in session details downloads the raw recording. Live counters use separate
LSL inlets; after stopping, final counts are calculated from the synchronized XDF session.
Finalizing the file and importing its timing information can take several seconds.

Recordings default to `data/`; set `ENGAGELAB_DATA_DIR` to change the location.
Use one backend process and keep it bound to localhost. After an interrupted process,
recordings may remain marked as recording; their already-flushed files are preserved.

## Check

```sh
ruff check .
pytest -m 'not integration'
pytest -m integration       # requires LabRecorderCLI and local LSL network discovery
cd frontend && npm test && npm run build
```
