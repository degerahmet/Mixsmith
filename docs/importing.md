# Importing music

Choose **Import project** on the home page. Importing always makes a new project, and it works in
two steps: Mixsmith reads the files and shows a report, and only creates the project when you
confirm. It works on copies. The project on your disk is never changed.

| You have | Choose | You get |
| --- | --- | --- |
| One finished song | Stereo mix | One track to review or master. You can [separate the vocals](vocal-separation.md), but not single instruments. |
| Exported stems, or a ZIP of them | Multitrack stems | One track per file, aligned from the start or by Broadcast WAV start times |
| A DAW project and its audio | Existing DAW project | One track per audio track, with clips joined into aligned stems |

## Audio files

WAV, FLAC, MP3, and AIFF, 8 to 384 kHz, up to 8 channels and 4 hours. With FFmpeg installed,
Mixsmith can also open unusual files with these extensions that its own decoders refuse.
`MAX_UPLOAD_MB` limits each file (2048 MB by default).

For the best result from any program, export every track as a WAV from the same start point,
at the project's sample rate, without master effects.

## DAW projects

An import is **not** a lossless conversion. It carries over the audio and the static mix. The
report lists everything that was kept, changed, or lost, per track.

| | REAPER `.rpp` | DAWproject `.dawproject` | Ableton Live `.als` (10 to 12) |
| --- | --- | --- | --- |
| Clip position, length, trim, loops, fades | Yes | Yes | Yes, in the Arrangement |
| Track volume, pan, mute, solo | Yes | Yes | Yes |
| Group volume, mute, solo | Added to the tracks | Added to the tracks | Added to the tracks |
| Tempo changes | Positions are in seconds | Used to place clips | Used to place clips |
| Stretched or warped clips | Rebuilt by Mixsmith | Rebuilt by Mixsmith | Rebuilt by Mixsmith |
| Built-in effects | No | The equalizer, when every band has a Mixsmith counterpart. A group's equalizer is added to its tracks. | No |
| Plugins, sends, returns, automation | Reported, not carried over | Reported, not carried over | Reported, not carried over |
| MIDI and instruments | Reported: render them to a stem | The same | The same |

Reversed items, Session View clips, clip envelopes, and group pan are also reported and left
out. Curved fades become straight fades.

The readers are Mixsmith's own code. They were tested with projects that the tests generate,
including a comparison that cancels an imported mix against the expected one to below -80 dB.
They have **not** been tested with a wide range of real projects from each program. Ableton
does not document its format, so that reader is the most likely to meet something it does not
know. If a result sounds different from your DAW, export stems instead, and please report it.

### Missing audio

DAW projects point to audio files elsewhere. Drop the project together with its audio folder.
Files are matched by name, and by folder when several have the same name. When it is still
unclear, you choose. What is missing is listed: add those files, or import without them.

## What is kept

The original project document and the report are stored in the project's `session/import/`
folder, and the imported state is the first version in History. You can always go back to it.
The assistant knows what was not carried over, so it does not assume that a missing effect
was your choice.

## Safety

Project files and archives are treated as untrusted. Nothing in them is run, no plugin is
loaded, and paths in them are never opened on your disk. ZIP and XML input is limited in
size, number of files, depth, and compression ratio, and XML with a document type is refused.
Files wait in `DATA_DIR/imports/` until you confirm or cancel, and are removed after 24 hours.
