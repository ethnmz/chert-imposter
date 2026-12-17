# Isolated LiveKit audio test

Run from the diagnostics branch with its virtual environment active. This
uses LiveKit Cloud and paid inference. It never starts Chert or calls a phone.
Provide a synthetic mono PCM16 WAV at 16 kHz, at most 10 seconds long.
Use a spoken question followed by a short silence. Keep the WAV and credentials
outside Git. Use a fresh shell without other LiveKit credentials.

```powershell
$envFile = "$env:LOCALAPPDATA\ChertImposter\.env"
python tools/livekit_probe.py sample16.wav $envFile
python tools/livekit_probe.py sample16.wav $envFile --switch
```

The baseline worker pins its first input. The experimental worker only
accepts a random matching probe room and switches the session input between
two known synthetic peers through RoomIO.set_participant. Both modes inject
a readiness flag into that temporary room. A client checks audio amplitude,
not words or meaning. The harness drains readers, closes client audio and
connections, waits for worker departure, removes its own room and stops the
worker. Check the Python exit code and the final completion message.

## December 16 observations

One run timed out waiting for greeting audio and removed its room.
The next baseline run measured 734 ms to greeting audio, no reply to peer
2 and a reply to peer 0. The switch experiment measured 703 ms to greeting
audio and responses after approximately 636 ms for peer 2 and 2621 ms for
peer 0, relative to estimated sample end. Both completed runs exited 0.
A separate check found no remaining probe rooms or worker processes.
These single runs do not estimate typical latency or measure FaceTime.

Reruns later on December 16 (synthetic SAPI sample, current branch head)
both exited 0, printed `probe complete`, deleted their room and left no
worker process. Baseline: 828 ms to greeting audio, no reply to peer 2,
reply to peer 0 at 2543 ms. Switch: 656 ms to greeting audio, replies at
917 ms (peer 2) and 730 ms (peer 0). Still single runs.

## What Chert documents about the call's audio

The Chert CLI developer guide (0.1.0-beta.22, section 7.3 and limits)
states that the caller arrives as **one** LiveKit participant named
`chert-bridge-<call id>`, that the service takes audio only from the one
participant publishing audio (the agent), that a second audio publisher
ends the call (`several_audio`), and that rooms hold two participants.
So a FaceTime call, group or not, should reach the agent as a single mixed
feed from the bridge. Pinning input to the first participant matches that.
The multi-peer probe rooms above do not model FaceTime, and the switch
experiment has no second bridge to switch to. Phone testing must confirm
that a group call added through Add People still arrives as one bridge
participant carrying every human's audio; Chert only documents audio-only
testing with two participants.

## Routing decision pending phone testing

* **Separate tracks with verified bindings.** Select the expected participant
  before prompting. Discard late recognition events on turn changes. Require
  a new binding after a disconnect. A track alone is not a player's name.
* **Mixed feed.** Retain the existing input. Use directed speaking turns and
  confirmation. If attribution is uncertain, request a verified text response
  for clues or votes. Loudness and a spoken name do not authenticate a voter.
* **Overlapping or unknown feeds.** Repeat the prompt or fall back to text.
  Automatic loudest-speaker switching can truncate the first words and
  follow interruptions. Parallel transcription would need per-track cost,
  privacy and duplicate-audio checks first.

The experiment does not change the default worker's routing. Do not enable
the test metadata control for production calls.

## Bridge binding (December 16, later)

The worker now binds its voice input to the participant whose identity
starts with `chert-bridge-` (facetime/bridge.py), as `chert guide agent`
documents, instead of the first participant to join. An observer or test
client joining first can no longer capture the session. The probe sets
`CHERT_BRIDGE_PREFIX=tester` so its synthetic peers still bind.

Two baseline runs on this change. Run 1 bound and subscribed tester0 but
timed out waiting for greeting audio (12 s), then cleaned up its room;
exit 1 from the timeout, not teardown. Run 2 exited 0: 640 ms to greeting
audio, no reply to the unbound peer 2, reply to peer 0 at 511 ms after
sample end, room deleted, no worker left. Greeting timeouts have now
occurred in 2 of the recorded probe runs with no worker error logged.
On a real call Chert ends the call 10 s after bridge_ready without audio
(remote_audio_timeout), so phone tests must record any silent greeting.
