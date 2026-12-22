# Mastering troubleshooting

| Message or symptom | Reason and fix |
| --- | --- |
| "Stopped at -11.2 LUFS, ... below the target" | The target needs more limiting than allowed. Raise "Most limiting allowed" (less dynamic), choose a lower target, or reduce peaks in the mix |
| The source warns about clipping | Clipping in the mix cannot be repaired here. Lower the mix or its master bus and start a new master |
| "The mix changed after this master was started" | Choose "Master the current mix", or accept the older version when exporting |
| "The settings changed" next to Render master | The audible master was made with older settings. Render again |
| 409: the settings changed since you read them | Another window or the assistant made a change. The page has reloaded it; repeat yours |
| My manual edits disappeared | A profile, sound control, or reference option rebuilt the chain. Use "Undo change" |
| Reset is missing on an effect | You added it by hand, so there are no generated settings |
| "Match loudness" is disabled | A version has no measurable loudness (too short or too quiet), or there is nothing to compare yet |
| A region preview sounds different from the full master | Its limiter gain was set from that region only. Render the full master before deciding |
| "Interrupted: the server stopped before this finished" | Render again. Nothing else is lost |
| MP3 warns about the true peak | Lossy encoding raised a peak. Lower the ceiling to -1.5 or -2 dBTP and export again |
| Rendering is slow | Work runs one job at a time. Use "Preview 15 s here", and stop local models you are not using |
| Not enough disk space | Delete masters you do not need. Their files are in `previews/mastering/` |
| `mastering_profiles.json` is damaged | Fix or remove the file in the data folder; built-in profiles are not affected |
