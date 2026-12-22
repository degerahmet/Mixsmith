/**
 * Live multitrack playback in the browser, on one Web Audio clock.
 *
 * Each track's FLAC playback copy is decoded into an AudioBuffer and scheduled with its
 * start offset, so every track stays sample-locked to the shared timeline. Gain, pan,
 * mute, and solo are applied with Web Audio nodes; effect chains are applied only by the
 * backend renderer. Meters read real samples from analysers after each fader and after
 * the master gain.
 */

export type LoadState = "loading" | "ready" | "error";

export interface EngineTrack {
  id: number;
  url: string;
  duration: number;
  offset: number;
  gainDb: number;
  pan: number;
  mute: boolean;
  solo: boolean;
}

export interface EngineSnapshot {
  playing: boolean;
  /** Timeline length in seconds: the end of the last track. */
  duration: number;
  loads: ReadonlyMap<number, { state: LoadState; error?: string }>;
}

export interface Level {
  /** Highest absolute sample in the last block, in dBFS. */
  peakDb: number;
  /** RMS of the last block, in dBFS. */
  rmsDb: number;
}

const SILENT: Level = { peakDb: -Infinity, rmsDb: -Infinity };
// Short ramps so fader moves do not click.
const RAMP_SECONDS = 0.015;

export function dbToGain(db: number): number {
  return db <= -96 ? 0 : 10 ** (db / 20);
}

/** Splits a stereo signal and measures each side separately. */
class StereoTap {
  readonly input: ChannelSplitterNode;
  private readonly analysers: AnalyserNode[];
  private readonly buffer: Float32Array<ArrayBuffer>;

  constructor(context: AudioContext) {
    this.input = context.createChannelSplitter(2);
    this.analysers = [0, 1].map((channel) => {
      const analyser = context.createAnalyser();
      analyser.fftSize = 2048;
      this.input.connect(analyser, channel);
      return analyser;
    });
    this.buffer = new Float32Array(2048);
  }

  levels(): Level[] {
    return this.analysers.map((analyser) => {
      analyser.getFloatTimeDomainData(this.buffer);
      let peak = 0;
      let sum = 0;
      for (const sample of this.buffer) {
        const magnitude = Math.abs(sample);
        if (magnitude > peak) peak = magnitude;
        sum += sample * sample;
      }
      const rms = Math.sqrt(sum / this.buffer.length);
      return {
        peakDb: peak > 0 ? 20 * Math.log10(peak) : -Infinity,
        // AES17: a full-scale sine reads 0 dBFS RMS, like the backend analysis.
        rmsDb: rms > 0 ? 20 * Math.log10(rms) + 3.0103 : -Infinity,
      };
    });
  }
}

interface Channel {
  track: EngineTrack;
  state: LoadState;
  error?: string;
  buffer?: AudioBuffer;
  source?: AudioBufferSourceNode;
  gain: GainNode;
  panner: StereoPannerNode;
  tap: StereoTap;
  abort: AbortController;
}

export class PlaybackEngine {
  private context: AudioContext | null = null;
  private master: GainNode | null = null;
  private masterTap: StereoTap | null = null;
  /** Listening volume after the master tap: changes what you hear, never the mix or meters. */
  private output: GainNode | null = null;
  private outputVolume = 1;
  private readonly channels = new Map<number, Channel>();
  private masterGainDb = 0;
  private playing = false;
  private startContextTime = 0;
  private startPosition = 0;
  private endTimer: number | null = null;
  private looping = false;
  private listeners = new Set<() => void>();
  private snapshot: EngineSnapshot = { playing: false, duration: 0, loads: new Map() };

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  getSnapshot = (): EngineSnapshot => this.snapshot;

  private emit() {
    const previous = this.snapshot;
    const loads = new Map<number, { state: LoadState; error?: string }>();
    let changed =
      previous.playing !== this.playing ||
      previous.duration !== this.duration ||
      previous.loads.size !== this.channels.size;
    for (const [id, channel] of this.channels) {
      const before = previous.loads.get(id);
      if (before?.state !== channel.state || before.error !== channel.error) changed = true;
      loads.set(id, { state: channel.state, error: channel.error });
    }
    // Only a real change makes a new snapshot, so subscribers re-render only when needed.
    if (!changed) return;
    this.snapshot = { playing: this.playing, duration: this.duration, loads };
    for (const listener of this.listeners) listener();
  }

  private ensureContext(): AudioContext {
    if (this.context) return this.context;
    const context = new AudioContext();
    this.master = context.createGain();
    this.masterTap = new StereoTap(context);
    this.output = context.createGain();
    this.output.gain.value = this.outputVolume;
    this.output.connect(context.destination);
    this.master.connect(this.output);
    this.master.connect(this.masterTap.input);
    this.master.gain.value = dbToGain(this.masterGainDb);
    this.context = context;
    return context;
  }

  get duration(): number {
    let end = 0;
    for (const { track } of this.channels.values()) {
      end = Math.max(end, track.offset + track.duration);
    }
    return Math.max(0, end);
  }

  /** Current timeline position in seconds. */
  get position(): number {
    if (!this.playing || !this.context) return this.startPosition;
    return this.startPosition + (this.context.currentTime - this.startContextTime);
  }

  /** Add, update, and remove tracks to match the session. New tracks start decoding. */
  setTracks(tracks: EngineTrack[], masterGainDb: number) {
    const context = this.ensureContext();
    const ids = new Set(tracks.map((track) => track.id));
    for (const [id, channel] of this.channels) {
      if (!ids.has(id)) this.removeChannel(id, channel);
    }
    let rescheduled = false;
    for (const track of tracks) {
      const existing = this.channels.get(track.id);
      if (!existing) {
        this.addChannel(context, track);
        continue;
      }
      if (existing.track.offset !== track.offset && this.playing) rescheduled = true;
      existing.track = track;
    }
    this.masterGainDb = masterGainDb;
    this.applyMix();
    if (rescheduled) this.seek(this.position);
    this.emit();
  }

  private addChannel(context: AudioContext, track: EngineTrack) {
    const gain = context.createGain();
    const panner = context.createStereoPanner();
    const tap = new StereoTap(context);
    gain.connect(panner);
    panner.connect(this.master!);
    panner.connect(tap.input);
    const channel: Channel = {
      track,
      state: "loading",
      gain,
      panner,
      tap,
      abort: new AbortController(),
    };
    this.channels.set(track.id, channel);
    void this.load(context, channel);
  }

  private async load(context: AudioContext, channel: Channel) {
    try {
      const response = await fetch(channel.track.url, { signal: channel.abort.signal });
      if (!response.ok) throw new Error(`The server answered ${response.status}`);
      const data = await response.arrayBuffer();
      channel.buffer = await context.decodeAudioData(data);
      channel.state = "ready";
      // Join playback that is already running.
      if (this.playing) this.startSource(channel, this.position);
    } catch (error) {
      if (channel.abort.signal.aborted) return;
      channel.state = "error";
      channel.error = error instanceof Error ? error.message : "Could not load audio";
    }
    this.emit();
  }

  private removeChannel(id: number, channel: Channel) {
    channel.abort.abort();
    this.stopSource(channel);
    channel.gain.disconnect();
    channel.panner.disconnect();
    this.channels.delete(id);
  }

  private applyMix() {
    if (!this.context || !this.master) return;
    const now = this.context.currentTime;
    const tracks = [...this.channels.values()].map((channel) => channel.track);
    const soloing = tracks.some((track) => track.solo && !track.mute);
    for (const { track, gain, panner } of this.channels.values()) {
      // Same rule as the backend mixer: muted never sounds; with any solo, only soloed.
      const audible = !track.mute && (track.solo || !soloing);
      gain.gain.setTargetAtTime(audible ? dbToGain(track.gainDb) : 0, now, RAMP_SECONDS);
      panner.pan.setTargetAtTime(track.pan, now, RAMP_SECONDS);
    }
    this.master.gain.setTargetAtTime(dbToGain(this.masterGainDb), now, RAMP_SECONDS);
  }

  private startSource(channel: Channel, position: number) {
    if (!this.context || !channel.buffer) return;
    const { offset } = channel.track;
    const into = position - offset;
    if (into >= channel.buffer.duration) return;
    const source = this.context.createBufferSource();
    source.buffer = channel.buffer;
    source.connect(channel.gain);
    const now = this.context.currentTime;
    if (into >= 0) source.start(now, into);
    else source.start(now - into, 0);
    channel.source = source;
  }

  private stopSource(channel: Channel) {
    if (!channel.source) return;
    try {
      channel.source.stop();
    } catch {
      // Already stopped.
    }
    channel.source.disconnect();
    channel.source = undefined;
  }

  async play() {
    const context = this.ensureContext();
    if (this.playing) return;
    if (context.state === "suspended") await context.resume();
    if (this.startPosition >= this.duration) this.startPosition = 0;
    this.startContextTime = context.currentTime;
    this.playing = true;
    for (const channel of this.channels.values()) this.startSource(channel, this.startPosition);
    this.scheduleEnd();
    this.emit();
  }

  pause() {
    if (!this.playing) return;
    this.startPosition = this.position;
    this.playing = false;
    for (const channel of this.channels.values()) this.stopSource(channel);
    this.clearEnd();
    this.emit();
  }

  /** Stop and return to the start. */
  stop() {
    this.pause();
    this.startPosition = 0;
    this.emit();
  }

  seek(seconds: number) {
    const target = Math.min(Math.max(0, seconds), this.duration);
    if (this.playing && this.context) {
      for (const channel of this.channels.values()) this.stopSource(channel);
      this.startPosition = target;
      this.startContextTime = this.context.currentTime;
      for (const channel of this.channels.values()) this.startSource(channel, target);
      this.scheduleEnd();
    } else {
      this.startPosition = target;
    }
    this.emit();
  }

  private scheduleEnd() {
    this.clearEnd();
    const remaining = this.duration - this.position;
    this.endTimer = window.setTimeout(
      () => {
        // Loop: start again from the top, on the same clock the sources use.
        if (this.looping && this.duration > 0) {
          this.seek(0);
          return;
        }
        this.pause();
        this.startPosition = this.duration;
        this.emit();
      },
      Math.max(0, remaining * 1000),
    );
  }

  /** Play the session again from the start when it reaches the end. */
  setLoop(loop: boolean) {
    this.looping = loop;
  }

  get loop(): boolean {
    return this.looping;
  }

  private clearEnd() {
    if (this.endTimer !== null) window.clearTimeout(this.endTimer);
    this.endTimer = null;
  }

  /** Listening volume, 0 to 1. Local to this browser; the session's master gain is unchanged. */
  setOutputVolume(volume: number) {
    this.outputVolume = Math.min(1, Math.max(0, volume));
    if (this.output && this.context) {
      this.output.gain.setTargetAtTime(this.outputVolume, this.context.currentTime, RAMP_SECONDS);
    }
  }

  get volume(): number {
    return this.outputVolume;
  }

  /** Ids of the channels the engine holds, in insertion order. */
  get channelIds(): number[] {
    return [...this.channels.keys()];
  }

  trackLevels(id: number): Level[] {
    const channel = this.channels.get(id);
    if (!channel || !this.playing) return [SILENT, SILENT];
    return channel.tap.levels();
  }

  masterLevels(): Level[] {
    if (!this.masterTap || !this.playing) return [SILENT, SILENT];
    return this.masterTap.levels();
  }

  /** Release audio resources. The engine can be used again: setTracks starts it afresh. */
  dispose() {
    this.clearEnd();
    this.playing = false;
    this.startPosition = 0;
    for (const [id, channel] of this.channels) this.removeChannel(id, channel);
    void this.context?.close();
    this.context = null;
    this.master = null;
    this.output = null;
    this.masterTap = null;
    this.emit();
  }
}
