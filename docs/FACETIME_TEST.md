# FaceTime feasibility check (Part of CHE-7)

## Evidence as of December 16

Ethan reported two direct video calls on December 15. Both answered in
0.1 s, then ended after about 16 s without a greeting. Doctor's 2.3 s
test join was a different measurement. PR #5 starts audio before waiting
for readiness. No successful post-fix call, group size or audio delay
has been measured here yet.

[Apple's iPhone guide](https://support.apple.com/guide/iphone/iph405ab67de/ios)
lists 32 total participants. This is neither a Chert guarantee nor a
measured host capacity. The product targets 4–8 players. A successful
size is a lower bound. Record the first repeatable failure separately
and rule out line, network and device problems before asserting a limit.

## Windows PowerShell 5.1

Use the private local runtime, outside OneDrive (see Chert docs/WINDOWS.md).
From the repository in each terminal, after preparing a local facetime copy:

```powershell
$env:Path = "$env:LOCALAPPDATA\ChertImposter;$PWD\.venv\Scripts;$env:Path"
Set-Location "$env:LOCALAPPDATA\ChertImposter"
```

Fill only LIVEKIT_URL, LIVEKIT_API_KEY and LIVEKIT_API_SECRET in the
local runtime .env. Keep the template's project ID and agent name.
In terminal 1 run `python -m facetime.agent dev`. In terminal 2:

```powershell
chert.cmd login
$project = ((Get-Content .env | Where-Object { $_ -match '^CHERT_PROJECT_ID=' }) -split '=',2)[1]
chert.cmd setup --env-file .env --project $project
if ($LASTEXITCODE -eq 0) { chert.cmd doctor --agent chert-imposter-host }
if ($LASTEXITCODE -eq 0) { chert.cmd dev --agent chert-imposter-host --minutes 15 }
```

Coordinate exclusive use with Ethan first. Never take over a busy line.
Stop dev with Ctrl+C before stopping the worker. Refresh the local copy
after edits and restart both. Do not upload raw logs.

## iPhone test

1. With consenting testers, make a direct FaceTime Video call to the
   project line listed in CHE-7. Check that the greeting is audible,
   say a test alias and ask the host to repeat it. Hang up.
2. Start a fresh FaceTime Video call with three humans on separate devices.
   Tap the participant count, Add People, enter the same line and invite it.
   Record the join outcome and whether everyone hears the greeting.
3. Each tester in turn says a different alias and asks for it back three
   times. Have each listener confirm the correct reply. Time end of speech
   to first audible response on the phone. Report median and range.
4. Repeat in reverse order, overlap two voices, mute one, then leave and
   rejoin. Compare remote peers and active speakers. This worker listens
   to the first caller only. Chert documents one `chert-bridge-<call id>`
   participant per call, so expect `peak_peers=1` and `subscribed_audio=1`
   at every group size. Any other count is a finding to report to Chert.
   One mixed feed cannot identify human speakers by peer ID. A repeated
   name alone does not prove attribution.
5. Repeat at 4, 5 and 8 humans and larger groups if available. Log each run.
6. Winner card (CHE-20, only once the host is wired in): on a FaceTime
   Video call, check whether a camera track the agent publishes mid-call
   replaces the line's default picture. Chert's examples publish video from
   the start; a late track is untested.

Before the call: agree the slot with Ethan, run `chert doctor` and stop if
it names another holder (`line_in_use`) or a call in progress
(`line_in_call`). Use `--minutes` so the line is released automatically.

| Humans + host | Join | Greeting | Correct replies / attempts by alias | Audible delay | Peak peers / tracks | Overlap, drop, attribution |
|---|---|---|---|---|---|---|

bridge_observed_ms starts after worker connection and can include idle
time. bridge_to_speaking_ms measures observed ready to first SDK speaking
state. Pre-existing readiness can understate it. turn_gap_ms measures
user speech end to the next agent speaking state. Neither measures phone
playout or guarantees that a response matched the speaker.

## Who is on the call (CHE-22)

Chert says its participant feed (LiveKit data, topic `chert.participants`)
should be on for our line. The host only logs it for now; the game doesn't
use it. `facetime/participants.py` reads it and `facetime/diagnostics.py` logs
it. CHE-22 in Linear has the full history, call ids and next steps.

**Findings so far (Dec 29): nothing arrived on the calls we have logs for.**

* Two calls to the line logged all zeros. In the second, a player added the
  host with Add People, and one of the two phones later hung up.
* Our listener isn't the cause: it logs a made-up message sent through LiveKit.
* Chert's guide only describes the feed for group calls the *line* starts, on a
  line with it turned on. We play the other way round, which may be why.
* Trying it that way failed too: Chert accepted the call, then ended it with
  `outbound_failed` before either phone rang. So that theory is untested.

To test calls the line starts, use the probe. Ask Ethan for the line first:

    python -m tools.group_call_probe --check   # no call, no line minutes
    python -m tools.group_call_probe           # asks for two numbers and rings both

Both phones must have texted the join code to the line. `recipient_not_verified`
means one hasn't. Give it two phones: with only one, a group call may fail.
Talk on each phone, mute and unmute one, then hang it up and wait 20 seconds.

To test calls the host is added to, which is how we play:

On a group call, one person hangs up on purpose after giving a clue, waits
about 20 seconds, then rejoins. Note both times. Afterwards share only the
lines containing `participant_feed`. They hold counts and field names, never
names, numbers or speech.

* `participant_feed_total` with all zeros: nothing arrived.
* `joined` and `left`: did the count change at the hang-up and the rejoin?
* `unclear` above 0: the fields that say who left aren't the ones we guessed.
  Check `person_fields` and fix `facetime/participants.py`.
* `handles_with_4_digits`: how many people could be matched to a player.
* `delay_ms` compares Chert's clock with ours, so treat it as rough.
