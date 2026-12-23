"""Small DAW projects written by hand for the import tests. No third-party files."""

import gzip
import io
import zipfile
from collections.abc import Mapping

import soundfile as sf

from app.audio.types import AudioBuffer


def wav(audio: AudioBuffer, sample_rate: int = 48_000) -> bytes:
    out = io.BytesIO()
    sf.write(out, audio.T, sample_rate, format="WAV", subtype="FLOAT")
    return out.getvalue()


def archive(files: Mapping[str, bytes | str]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        for name, data in files.items():
            target.writestr(name, data)
    return out.getvalue()


def reaper_item(
    file: str,
    *,
    position: float = 0.0,
    length: float = 1.0,
    offset: float = 0.0,
    gain: float = 1.0,
    rate: float = 1.0,
    loop: int = 0,
    fade: float = 0.0,
    extra: str = "",
) -> str:
    return f"""
    <ITEM
      POSITION {position}
      LENGTH {length}
      LOOP {loop}
      FADEIN 0 {fade} 0 0 0 0
      FADEOUT 0 {fade} 0 0 0 0
      MUTE 0 0
      VOLPAN 1 0 {gain} -1
      SOFFS {offset}
      PLAYRATE {rate} 1 0 -1 0 0.0025
      {extra}
      <SOURCE WAVE
        FILE "{file}"
      >
    >"""


def reaper_track(
    name: str,
    items: str = "",
    *,
    volume: float = 1.0,
    pan: float = 0.0,
    mute: int = 0,
    solo: int = 0,
    folder: str = "0 0",
    extra: str = "",
) -> str:
    return f"""
  <TRACK
    NAME "{name}"
    VOLPAN {volume} {pan} -1 -1 1
    MUTESOLO {mute} {solo} 0
    ISBUS {folder}
    MAINSEND 1 0
    {extra}{items}
  >"""


def reaper(*tracks: str, header: str = "") -> bytes:
    return f"""<REAPER_PROJECT 0.1 "7.16/linux-x86_64" 1700000000
  TEMPO 96 3 4
  SAMPLERATE 48000 1 0
  MASTER_VOLUME 1 0 -1 -1 1
  {header}{"".join(tracks)}
>
""".encode()


def dawproject(
    structure: str,
    lanes: str,
    files: Mapping[str, bytes],
    *,
    tempo: float = 120.0,
    arrangement: str = "",
) -> bytes:
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<Project version="1.0">
  <Application name="Bitwig Studio" version="5.2"/>
  <Transport>
    <Tempo unit="bpm" value="{tempo}"/>
    <TimeSignature numerator="4" denominator="4"/>
  </Transport>
  <Structure>{structure}
    <Track contentType="audio notes" id="master" name="Master">
      <Channel role="master" id="master-channel"><Volume unit="linear" value="1.0"/></Channel>
    </Track>
  </Structure>
  <Arrangement id="arr">{arrangement}
    <Lanes timeUnit="beats" id="lanes">{lanes}</Lanes>
  </Arrangement>
  <Scenes/>
</Project>"""
    return archive({"metadata.xml": "<MetaData/>", "project.xml": xml, **files})


def dawproject_track(name: str, *, channel: str = "", volume: float = 1.0, pan: float = 0.5) -> str:
    return f"""
    <Track contentType="audio" id="{name}" name="{name}">
      <Channel role="regular" audioChannels="2" id="{name}-channel">
        <Volume unit="linear" value="{volume}"/>
        <Pan unit="normalized" value="{pan}"/>
        <Mute value="false"/>{channel}
      </Channel>
    </Track>"""


def ableton(tracks: str, *, tempo: float = 120.0, envelopes: str = "") -> bytes:
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<Ableton MajorVersion="5" MinorVersion="12.0_12049" Creator="Ableton Live 12.0.5">
  <LiveSet>
    <Tracks>{tracks}</Tracks>
    <MainTrack>
      <AutomationEnvelopes><Envelopes>{envelopes}</Envelopes></AutomationEnvelopes>
      <DeviceChain><Mixer>
        <Volume><Manual Value="0.5"/></Volume>
        <Tempo><Manual Value="{tempo}"/><AutomationTarget Id="8"/></Tempo>
      </Mixer></DeviceChain>
    </MainTrack>
  </LiveSet>
</Ableton>"""
    return gzip.compress(xml.encode())


def ableton_track(name: str, clips: str, *, devices: str = "", group: int = -1) -> str:
    return f"""
    <AudioTrack Id="{abs(hash(name)) % 1000}">
      <Name><EffectiveName Value="{name}"/></Name>
      <TrackGroupId Value="{group}"/>
      <DeviceChain>
        <Mixer>
          <Volume><Manual Value="1"/></Volume>
          <Pan><Manual Value="0"/></Pan>
          <Speaker><Manual Value="true"/></Speaker>
        </Mixer>
        <MainSequencer><Sample><ArrangerAutomation>
          <Events>{clips}</Events>
        </ArrangerAutomation></Sample></MainSequencer>
        <DeviceChain><Devices>{devices}</Devices></DeviceChain>
      </DeviceChain>
    </AudioTrack>"""


def ableton_clip(
    path: str,
    *,
    start: float,
    end: float,
    warped: bool = False,
    loop: tuple[float, float] = (0.0, 1.0),
    loop_on: bool = False,
    offset: float = 0.0,
    markers: str = "",
) -> str:
    return f"""
    <AudioClip Id="0" Time="{start}">
      <CurrentStart Value="{start}"/><CurrentEnd Value="{end}"/>
      <Loop>
        <LoopStart Value="{loop[0]}"/><LoopEnd Value="{loop[1]}"/>
        <StartRelative Value="{offset}"/><LoopOn Value="{str(loop_on).lower()}"/>
      </Loop>
      <Disabled Value="false"/>
      <SampleRef><FileRef>
        <RelativePath Value="{path}"/><Path Value="/Users/someone/{path}"/>
      </FileRef></SampleRef>
      <WarpMarkers>{markers}</WarpMarkers>
      <IsWarped Value="{str(warped).lower()}"/>
      <SampleVolume Value="1"/><PitchCoarse Value="0"/><PitchFine Value="0"/>
      <Fade Value="false"/>
    </AudioClip>"""
