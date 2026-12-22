# Exporting masters

Open **Export** in the mastering page. A full-length master whose checks did not fail is
needed; region previews cannot be exported.

| Format | Bit depth | Sample rate |
| --- | --- | --- |
| WAV | 16, 24, 32 float | Source, 44.1, 48, 88.2, 96 kHz |
| FLAC | 16, 24 | Source, 44.1, 48, 88.2, 96 kHz |
| MP3 | n/a | 44.1, 48 kHz |

AAC is not supported.

## What happens

1. The master is rendered again from the frozen source with the candidate's exact settings.
   Exports are never made from a preview file.
2. If needed, it is resampled (SoX VHQ). Resampling can move peaks, so the file is turned down
   by the small amount needed to stay under the ceiling, and you are told how much.
3. Dither (TPDF, seeded) is added once, at the final reduction to 16 bit.
4. The file is written to `exports/`, then read back and measured: format, length, loudness,
   true peak, clipping, and SHA-256.

A lossless file that fails this check is removed and reported as an error. MP3 encoding can
raise peaks between samples; if the encoded file is over the ceiling, it is kept with a
warning that says by how much. A ceiling of -1 dBTP or lower leaves room for this.

Existing files are never overwritten: a second export gets "(2)" in its name. Title, artist,
and album are optional. Exports can be cancelled, and their history stays with the master.
Deleting a master does not delete its exported files.
