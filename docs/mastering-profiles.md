# Mastering profiles

A profile is a musical intention with limits. It is not a fixed preset: the chain also depends
on what was measured in your audio. No loudness value is "correct" for every song.

| Profile | Aim | Loudness start | Limiting up to | Character |
| --- | --- | --- | --- | --- |
| Balanced | Neutral starting point | -14 LUFS | 4 dB | Gentle compression |
| Streaming | Near common playback levels | -14 LUFS | 3 dB | -1 dBTP ceiling for lossy encoding |
| Dynamic | Keep the mix's dynamics | -16 LUFS | 2 dB | No compressor |
| Loud | Dense and forward | -9.5 LUFS | 7 dB | More compression, some saturation |
| Warm | Fuller low mids, softer top | -14 LUFS | 4 dB | Light saturation |
| Clean | Correction only | -14 LUFS | 3 dB | No saturation |
| Punchy | Drums keep their front edge | -12 LUFS | 4 dB | Slow attack, centered low end |
| Cinematic | Wide range | -18 LUFS | 2 dB | Slightly wider image |
| Reference match | Part of the way to a reference | -14 LUFS | 4 dB | Needs a reference track |
| Custom | Your settings | -14 LUFS | 4 dB | Starts neutral |

A master started from the page begins with the loudness and peak ceiling in the project's
settings. A target you set by hand stays
until you change something that sets it too: Warmth never touches the loudness target, while the
Loudness control, or a profile with a different loudness, replaces it.

## Sound controls

Each control runs from -100 to +100, with 0 leaving the profile alone.

| Control | What it changes at +100 |
| --- | --- |
| Loudness | Profile target +4 LU, 2 dB more limiting allowed |
| Warmth | Saturation up, low mids +1 dB, presence -0.8 dB |
| Brightness | Presence +1.5 dB, air +2 dB |
| Bass | Bass +2 dB |
| Punch | Slow attack that lets transients through, slightly more compression |
| Stereo width | Side level +30%, never above 1.3x |
| Dynamics | Less compression, 2 dB less limiting |

Tone values are multiplied by **Intensity** and limited by the profile's largest EQ move.

## Your own profiles

"Save as my profile" stores the current profile with your controls and targets under a new
name. Effects edited by hand are not included, because a profile must work on other songs.
Profiles are kept in `DATA_DIR/mastering_profiles.json` (at most 100), hold settings only, and
are available in every project. Built-in names cannot be replaced.
