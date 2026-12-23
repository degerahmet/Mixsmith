/**
 * Live multitrack playback in the browser, on one Web Audio clock.
 *
 * What can be heard is a set of groups: the live mix (one channel for each track) and
 * rendered versions (one channel each). Every loaded group is scheduled together, so
 * switching versions is a short crossfade between signals that already run in sync, and
 * never a reload. Only the active group is audible.
 *
 * Each file is decoded into an AudioBuffer and scheduled with its start offset, so every
 * channel stays sample-locked to the shared timeline. Gain, pan, mute, and solo are
 * applied with Web Audio nodes, and so is level automation; effect chains are applied only by the backend renderer.
 * Meters read real samples from analysers after each fader and after the group's gain.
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
  /** Level over time on top of the gain, as [timeline seconds, dB] corners. */
  curve?: readonly (readonly [number, number])[];
}

export interface EngineSnapshot {
  playing: boolean;
  /** Timeline length in seconds: the end of the last channel of the active group. */
  duration: number;
  /** Load state of the live mix, by track id. */
  loads: ReadonlyMap<number, { state: LoadState; error?: string }>;
}

export interface Level {
  /** Highest absolute sample in the last block, in dBFS. */
  peakDb: number;
  /** RMS of the last block, in dBFS. */
  rmsDb: number;
}

/** Part of the timeline to repeat, in seconds. */
export interface LoopRange {
  start: number;
  end: number;
}

/** What became of a request to switch versions; "replaced" by a later request. */
export type Activation = "active" | "failed" | "replaced";

/** The group that holds the session's tracks. Any other key is a rendered version. */
export const MIX_GROUP = "mix";

/** Key of the finished files that the mastering page compares: all loaded, one unmuted. */
export const COMPARISON_GROUP = "comparison";
/** Shorter loops are widened: they would buzz instead of repeat. */
export const MIN_LOOP_SECONDS = 0.25;

const SILENT: Level = { peakDb: -Infinity, rmsDb: -Infinity };
// Short ramps so fader moves do not click.
const RAMP_SECONDS = 0.015;
/** Fade at a start, stop, or seek in the middle of a sound, so it does not click. */
const EDGE_SECONDS = 0.005;
/** Crossfade between versions. Both play the same moment, so a short fade is enough. */
const CROSSFADE_SECONDS = 0.02;
/** Sources start this far ahead, so all of them begin on the same sample. */
const LEAD_SECONDS = 0.02;
/** How far ahead the next round of a loop is scheduled. */
const LOOP_AHEAD_SECONDS = 1;
/** Decoded audio is large, so only the two versions being compared stay loaded. */
const MAX_GROUPS = 2;

export function dbToGain(db: number): number {
  return db <= -96 ? 0 : 10 ** (db / 20);
}

/** Level of a curve at a time: straight lines in dB, and flat before and after the corners. */
export function curveDb(curve: NonNullable<EngineTrack["curve"]>, seconds: number): number {
  const next = curve.findIndex(([at]) => at > seconds);
  if (next === 0) return curve[0]![1];
  if (next === -1) return curve.at(-1)?.[1] ?? 0;
  const [fromAt, from] = curve[next - 1]!;
  const [toAt, to] = curve[next]!;
  return from + ((to - from) * (seconds - fromAt)) / (toAt - fromAt);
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

/** One continuous run along the timeline. A loop is a row of passes, back to back. */
interface Pass {
  /** Context time at which it starts. */
  at: number;
  /** Timeline position it starts from. */
  from: number;
  /** Timeline position at which its sources stop, or Infinity. */
  until: number;
}

interface Voice {
  source: AudioBufferSourceNode;
  envelope: GainNode;
  /** The track's level over time. */
  level: GainNode;
  pass: Pass;
}

interface Channel {
  track: EngineTrack;
  state: LoadState;
  error?: string;
  buffer?: AudioBuffer;
  voices: Set<Voice>;
  gain: GainNode;
  panner: StereoPannerNode;
  tap: StereoTap;
  abort: AbortController;
}

interface Group {
  key: string;
  channels: Map<number, Channel>;
  masterGainDb: number;
  /** The group's own gain: the session's master gain for the live mix. */
  bus: GainNode;
  /** 1 while the group is active, otherwise 0. */
  fader: GainNode;
  /** Listening trim after the meters, for loudness-matched comparison. */
  trim: GainNode;
  /** Order of last use, to unload the oldest version. */
  used: number;
}

/** Web Audio nodes that exist once for each context. */
interface Graph {
  context: AudioContext;
  masterTap: StereoTap;
  /** Listening volume after the meters: changes what you hear, never the mix. */
  output: GainNode;
}

export class PlaybackEngine {
  private graph: Graph | null = null;
  private outputVolume = 1;
  private readonly groups = new Map<string, Group>();
  private activeKey = MIX_GROUP;
  /** Counts activations, so a slow load cannot undo a later choice. */
  private activation = 0;
  private uses = 0;
  private trims: Readonly<Record<string, number>> = {};
  private playing = false;
  private startPosition = 0;
  private passes: Pass[] = [];
  private timer: number | null = null;
  private loopRange: LoopRange | null = null;
  private listeners = new Set<() => void>();
  private snapshot: EngineSnapshot = { playing: false, duration: 0, loads: new Map() };

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  getSnapshot = (): EngineSnapshot => this.snapshot;

  private emit() {
    const previous = this.snapshot;
    // The two groups whose channels have a load state in the interface; their ids differ.
    const channels = new Map([
      ...(this.groups.get(MIX_GROUP)?.channels ?? []),
      ...(this.groups.get(COMPARISON_GROUP)?.channels ?? []),
    ]);
    const loads = new Map<number, { state: LoadState; error?: string }>();
    let changed =
      previous.playing !== this.playing ||
      previous.duration !== this.duration ||
      previous.loads.size !== channels.size;
    for (const [id, channel] of channels) {
      const before = previous.loads.get(id);
      if (before?.state !== channel.state || before.error !== channel.error) changed = true;
      loads.set(id, { state: channel.state, error: channel.error });
    }
    // Only a real change makes a new snapshot, so subscribers re-render only when needed.
    if (!changed) return;
    this.snapshot = { playing: this.playing, duration: this.duration, loads };
    for (const listener of this.listeners) listener();
  }

  private ensureGraph(): Graph {
    if (this.graph) return this.graph;
    const context = new AudioContext();
    const output = context.createGain();
    output.gain.value = this.outputVolume;
    output.connect(context.destination);
    this.graph = { context, masterTap: new StereoTap(context), output };
    return this.graph;
  }

  get duration(): number {
    let end = 0;
    for (const { track } of this.groups.get(this.activeKey)?.channels.values() ?? []) {
      end = Math.max(end, track.offset + track.duration);
    }
    return end;
  }

  /** Current timeline position in seconds. */
  get position(): number {
    if (!this.playing || !this.graph) return this.startPosition;
    const now = this.graph.context.currentTime;
    let current = this.passes[0];
    for (const pass of this.passes) if (pass.at <= now) current = pass;
    return current ? current.from + Math.max(0, now - current.at) : this.startPosition;
  }

  /** Key of the group that is audible. */
  get activeGroup(): string {
    return this.activeKey;
  }

  // Groups

  /**
   * Add a group, or update it in place. New channels start decoding and join playback
   * that already runs. It stays silent until `activate`, unless it is the active one.
   */
  setGroup(key: string, tracks: EngineTrack[], masterGainDb = 0) {
    const graph = this.ensureGraph();
    let group = this.groups.get(key);
    if (!group) {
      group = this.addGroup(graph, key);
      this.evict(key);
    }
    group.used = ++this.uses;
    group.masterGainDb = masterGainDb;
    const before = this.duration;
    const ids = new Set(tracks.map((track) => track.id));
    for (const [id, channel] of group.channels) {
      if (!ids.has(id)) this.removeChannel(group, id, channel);
    }
    for (const track of tracks) {
      const existing = group.channels.get(track.id);
      if (existing?.track.url === track.url) {
        const moved = existing.track.offset !== track.offset;
        const curved = String(existing.track.curve ?? "") !== String(track.curve ?? "");
        existing.track = track;
        if (moved && this.playing) {
          this.silence(existing);
          for (const pass of this.passes) this.join(existing, pass);
        } else if (curved) {
          for (const voice of existing.voices) this.followCurve(voice, track.curve);
        }
        continue;
      }
      if (existing) this.removeChannel(group, track.id, existing);
      this.addChannel(graph, group, track);
    }
    this.applyMix(group);
    if (this.playing && before !== this.duration) this.retime();
    this.emit();
  }

  hasGroup(key: string): boolean {
    return this.groups.has(key);
  }

  /**
   * Make a loaded group the audible one, keeping the position. During playback the
   * current version goes on until the new one is decoded, so there is no gap. When it
   * cannot be loaded, the previous version stays.
   */
  async activate(key: string): Promise<Activation> {
    const group = this.groups.get(key);
    if (!group) return "failed";
    const turn = ++this.activation;
    const previous = this.activeKey;
    group.used = ++this.uses;
    if (!this.playing) this.switchTo(key);
    await Promise.all([...group.channels.values()].map((channel) => this.loaded(channel)));
    if (turn !== this.activation) return "replaced";
    const channels = [...group.channels.values()];
    const failed =
      this.groups.get(key) !== group ||
      (channels.length > 0 && channels.every((channel) => channel.state === "error"));
    if (failed) {
      if (this.groups.has(previous)) this.switchTo(previous);
      return "failed";
    }
    this.switchTo(key);
    return "active";
  }

  private switchTo(key: string) {
    if (key === this.activeKey) return;
    this.activeKey = key;
    this.applyFaders();
    if (this.playing) this.retime();
    this.emit();
  }

  private readonly waiting = new Map<Channel, (() => void)[]>();

  private loaded(channel: Channel): Promise<void> {
    if (channel.state !== "loading") return Promise.resolve();
    return new Promise((resolve) => {
      this.waiting.set(channel, [...(this.waiting.get(channel) ?? []), resolve]);
    });
  }

  private settle(channel: Channel) {
    const waiting = this.waiting.get(channel) ?? [];
    this.waiting.delete(channel);
    for (const resolve of waiting) resolve();
  }

  private addGroup({ context, masterTap, output }: Graph, key: string): Group {
    const group: Group = {
      key,
      channels: new Map(),
      masterGainDb: 0,
      bus: context.createGain(),
      fader: context.createGain(),
      trim: context.createGain(),
      used: 0,
    };
    group.fader.gain.value = key === this.activeKey ? 1 : 0;
    group.trim.gain.value = this.trimGain(key);
    group.bus.connect(group.fader);
    group.fader.connect(masterTap.input);
    group.fader.connect(group.trim);
    group.trim.connect(output);
    this.groups.set(key, group);
    return group;
  }

  /** Unload the least recently used versions above the limit. */
  private evict(keep: string) {
    const candidates = [...this.groups.values()]
      .filter((group) => group.key !== keep && group.key !== this.activeKey)
      .sort((a, b) => a.used - b.used);
    while (this.groups.size > MAX_GROUPS && candidates.length > 0) {
      this.removeGroup(candidates.shift()!);
    }
  }

  private removeGroup(group: Group) {
    for (const [id, channel] of group.channels) this.removeChannel(group, id, channel);
    group.bus.disconnect();
    group.fader.disconnect();
    group.trim.disconnect();
    this.groups.delete(group.key);
  }

  /** Unload everything and go back to an empty live mix at the start. */
  clear() {
    this.activation++;
    this.stop();
    for (const group of [...this.groups.values()]) this.removeGroup(group);
    this.activeKey = MIX_GROUP;
    this.emit();
  }

  private applyFaders() {
    if (!this.graph) return;
    const now = this.graph.context.currentTime;
    for (const { key, fader } of this.groups.values()) {
      ramp(fader.gain, key === this.activeKey ? 1 : 0, now, CROSSFADE_SECONDS);
    }
  }

  // Channels

  private addChannel({ context }: Graph, group: Group, track: EngineTrack) {
    const channel: Channel = {
      track,
      state: "loading",
      voices: new Set(),
      gain: context.createGain(),
      panner: context.createStereoPanner(),
      tap: new StereoTap(context),
      abort: new AbortController(),
    };
    channel.gain.connect(channel.panner);
    channel.panner.connect(group.bus);
    channel.panner.connect(channel.tap.input);
    group.channels.set(track.id, channel);
    void this.load(context, channel);
  }

  private async load(context: AudioContext, channel: Channel) {
    const { signal } = channel.abort;
    try {
      const response = await fetch(channel.track.url, { signal });
      if (!response.ok) throw new Error(`The server answered ${response.status}`);
      const buffer = await context.decodeAudioData(await response.arrayBuffer());
      if (signal.aborted) return;
      channel.buffer = buffer;
      channel.state = "ready";
      // Join playback that is already running.
      if (this.playing) for (const pass of this.passes) this.join(channel, pass);
    } catch (error) {
      if (signal.aborted) return;
      channel.state = "error";
      channel.error = error instanceof Error ? error.message : "Could not load audio";
    }
    this.settle(channel);
    this.emit();
  }

  private removeChannel(group: Group, id: number, channel: Channel) {
    channel.abort.abort();
    this.silence(channel);
    // Let the short fade out finish before the nodes go.
    window.setTimeout(() => {
      channel.gain.disconnect();
      channel.panner.disconnect();
    }, 50);
    group.channels.delete(id);
    this.settle(channel);
  }

  private applyMix({ channels, bus, masterGainDb }: Group) {
    if (!this.graph) return;
    const now = this.graph.context.currentTime;
    const tracks = [...channels.values()].map((channel) => channel.track);
    const soloing = tracks.some((track) => track.solo && !track.mute);
    for (const { track, gain, panner } of channels.values()) {
      // Same rule as the backend mixer: muted never sounds; with any solo, only soloed.
      const audible = !track.mute && (track.solo || !soloing);
      gain.gain.setTargetAtTime(audible ? dbToGain(track.gainDb) : 0, now, RAMP_SECONDS);
      panner.pan.setTargetAtTime(track.pan, now, RAMP_SECONDS);
    }
    bus.gain.setTargetAtTime(dbToGain(masterGainDb), now, RAMP_SECONDS);
  }

  // Scheduling

  private *allChannels(): Iterable<Channel> {
    for (const group of this.groups.values()) yield* group.channels.values();
  }

  /** Schedule a channel's part of a pass, from now if the pass already runs. */
  private join(channel: Channel, pass: Pass) {
    if (!this.graph || !channel.buffer) return;
    const { context } = this.graph;
    const at = Math.max(pass.at, context.currentTime + LEAD_SECONDS);
    const position = pass.from + (at - pass.at);
    const into = position - channel.track.offset;
    const clipStart = at + Math.max(0, -into);
    if (into >= channel.buffer.duration) return;
    if (pass.at + (pass.until - pass.from) <= clipStart) return;

    const source = context.createBufferSource();
    source.buffer = channel.buffer;
    const envelope = context.createGain();
    source.connect(envelope);
    const level = context.createGain();
    envelope.connect(level);
    level.connect(channel.gain);
    const voice: Voice = { source, envelope, level, pass };
    this.followCurve(voice, channel.track.curve);
    if (into > 0) {
      envelope.gain.setValueAtTime(0, clipStart);
      envelope.gain.linearRampToValueAtTime(1, clipStart + EDGE_SECONDS);
    }
    source.start(clipStart, Math.max(0, into));
    if (Number.isFinite(pass.until)) this.stopAtEnd(voice);
    source.onended = () => {
      envelope.disconnect();
      level.disconnect();
      channel.voices.delete(voice);
    };
    channel.voices.add(voice);
  }

  /** Schedule the level curve for the rest of a voice's pass. */
  private followCurve({ level, pass }: Voice, curve: EngineTrack["curve"] = []) {
    const now = this.graph!.context.currentTime;
    const { gain } = level;
    const timeOf = (seconds: number) => pass.at + (seconds - pass.from);
    gain.cancelScheduledValues(now);
    let from = now;
    if (now < pass.at) {
      gain.setValueAtTime(dbToGain(curveDb(curve, pass.from)), now);
    } else {
      // Already playing: slide from the present level to the curve, so an edit does not click.
      from = now + RAMP_SECONDS;
      gain.setValueAtTime(gain.value, now);
      gain.linearRampToValueAtTime(dbToGain(curveDb(curve, pass.from + from - pass.at)), from);
    }
    // The level holds up to the start of the pass, and a line in dB is an exponential in gain.
    const start = Math.max(from, pass.at);
    if (start > from) gain.setValueAtTime(dbToGain(curveDb(curve, pass.from)), start);
    for (const [seconds, db] of curve) {
      const at = timeOf(seconds);
      if (at > start && seconds < pass.until) gain.exponentialRampToValueAtTime(dbToGain(db), at);
    }
  }

  /** Fade out and stop a voice where its pass ends, or let it run when it has no end. */
  private stopAtEnd({ source, envelope, pass }: Voice) {
    const now = this.graph!.context.currentTime;
    if (!Number.isFinite(pass.until)) {
      // The last call to stop counts, and a source ends with its buffer in any case.
      source.stop(now + 1e6);
      return;
    }
    const end = Math.max(now + EDGE_SECONDS, pass.at + (pass.until - pass.from));
    envelope.gain.setValueAtTime(1, Math.max(now, end - EDGE_SECONDS));
    envelope.gain.linearRampToValueAtTime(0, end);
    source.stop(end);
  }

  /** Fade out and stop what a channel plays now, and drop what it has scheduled. */
  private silence(channel: Channel, only?: (pass: Pass) => boolean) {
    if (!this.graph) return;
    const now = this.graph.context.currentTime;
    for (const voice of channel.voices) {
      if (only && !only(voice.pass)) continue;
      ramp(voice.envelope.gain, 0, now, EDGE_SECONDS);
      voice.source.stop(now + EDGE_SECONDS);
      channel.voices.delete(voice);
    }
  }

  /** The loop to use now: the chosen range, kept inside the active version. */
  private get activeLoop(): LoopRange | null {
    const { duration, loopRange } = this;
    if (!loopRange || duration <= 0) return null;
    const end = Math.min(duration, loopRange.end);
    const start = Math.max(0, Math.min(loopRange.start, end - MIN_LOOP_SECONDS));
    return { start, end };
  }

  /** Start every loaded channel at a position, on one common sample. */
  private startAt(position: number) {
    const { context } = this.ensureGraph();
    const loop = this.activeLoop;
    const from = loop && position >= loop.end ? loop.start : position;
    const pass: Pass = {
      at: context.currentTime + LEAD_SECONDS,
      from,
      until: loop?.end ?? Infinity,
    };
    this.startPosition = from;
    this.passes = [pass];
    for (const channel of this.allChannels()) this.join(channel, pass);
    this.arm();
  }

  /**
   * The loop or the length changed during playback: fix where the current pass ends,
   * without touching what is heard now.
   */
  private retime() {
    if (!this.graph) return;
    const now = this.graph.context.currentTime;
    const { position } = this;
    const loop = this.activeLoop;
    if (loop && position >= loop.end) {
      this.seek(loop.start);
      return;
    }
    const until = loop?.end ?? Infinity;
    const running = this.passes.filter((pass) => pass.at <= now).at(-1) ?? this.passes[0];
    if (!running) return;
    const queued = this.passes.some((pass) => pass.at > running.at);
    if (running.until === until && !queued) {
      this.arm();
      return;
    }
    for (const channel of this.allChannels()) {
      this.silence(channel, (pass) => pass.at > running.at);
    }
    this.passes = [running];
    if (running.until !== until) {
      running.until = until;
      for (const channel of this.allChannels()) {
        for (const voice of channel.voices) {
          if (voice.pass !== running) continue;
          // Replace the fade planned for the previous end.
          ramp(voice.envelope.gain, 1, now, EDGE_SECONDS);
          this.stopAtEnd(voice);
        }
      }
    }
    this.arm();
  }

  /** Wait for the end: queue the next round of a loop in time, or stop there. */
  private arm() {
    this.disarm();
    const last = this.passes.at(-1);
    if (!this.playing || !this.graph || !last) return;
    const { context } = this.graph;
    const loop = this.activeLoop;
    if (!loop) {
      const end = last.at + (this.duration - last.from);
      this.timer = window.setTimeout(
        () => this.reachEnd(),
        Math.max(0, (end - context.currentTime) * 1000),
      );
      return;
    }
    const end = last.at + (loop.end - last.from);
    const wait = end - LOOP_AHEAD_SECONDS - context.currentTime;
    this.timer = window.setTimeout(
      () => {
        // A late timer (a background tab) must not start the next round in the past.
        const next: Pass = {
          at: Math.max(end, context.currentTime),
          from: loop.start,
          until: loop.end,
        };
        const now = context.currentTime;
        this.passes = [
          ...this.passes.filter((_, index, all) => (all[index + 1]?.at ?? Infinity) > now),
          next,
        ];
        for (const channel of this.allChannels()) this.join(channel, next);
        this.arm();
      },
      Math.max(0, wait * 1000),
    );
  }

  private disarm() {
    if (this.timer !== null) window.clearTimeout(this.timer);
    this.timer = null;
  }

  private reachEnd() {
    // The audio clock decides: a timer can fire a little early.
    if (this.position < this.duration - 0.001) {
      this.arm();
      return;
    }
    this.pause();
    this.startPosition = this.duration;
    this.emit();
  }

  // Transport

  async play() {
    const { context } = this.ensureGraph();
    if (this.playing) return;
    if (context.state === "suspended") await context.resume();
    // Another call may have started playback, or disposed the engine, during the wait.
    if (this.playing || this.graph?.context !== context) return;
    this.playing = true;
    this.startAt(this.startPosition >= this.duration ? 0 : this.startPosition);
    this.emit();
  }

  pause() {
    if (!this.playing) return;
    this.startPosition = Math.min(this.position, this.duration);
    this.playing = false;
    this.passes = [];
    this.disarm();
    for (const channel of this.allChannels()) this.silence(channel);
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
    if (this.playing) {
      for (const channel of this.allChannels()) this.silence(channel);
      this.startAt(target);
    } else {
      this.startPosition = target;
    }
    this.emit();
  }

  /** Repeat a part of the timeline, or null to play to the end and stop. */
  setLoop(range: LoopRange | null) {
    this.loopRange = range;
    if (this.playing) this.retime();
  }

  get loop(): LoopRange | null {
    return this.loopRange;
  }

  // Listening level: changes what you hear, never the mix or the meters

  /** Listening volume, 0 to 1. */
  setOutputVolume(volume: number) {
    this.outputVolume = Math.min(1, Math.max(0, volume));
    if (this.graph) {
      const { context, output } = this.graph;
      output.gain.setTargetAtTime(this.outputVolume, context.currentTime, RAMP_SECONDS);
    }
  }

  get volume(): number {
    return this.outputVolume;
  }

  /**
   * Turn groups down for a loudness-matched comparison, in dB by group key. Positive
   * values count as 0: a boost could clip.
   */
  setTrims(trims: Readonly<Record<string, number>>) {
    this.trims = trims;
    if (!this.graph) return;
    const now = this.graph.context.currentTime;
    for (const { key, trim } of this.groups.values()) {
      trim.gain.setTargetAtTime(this.trimGain(key), now, RAMP_SECONDS);
    }
  }

  private trimGain(key: string): number {
    return dbToGain(Math.min(0, this.trims[key] ?? 0));
  }

  // Meters

  /** Levels of one track of the live mix. Silent while a render plays. */
  trackLevels(id: number): Level[] {
    if (!this.playing || this.activeKey !== MIX_GROUP) return [SILENT, SILENT];
    return this.groups.get(MIX_GROUP)?.channels.get(id)?.tap.levels() ?? [SILENT, SILENT];
  }

  masterLevels(): Level[] {
    if (!this.graph || !this.playing) return [SILENT, SILENT];
    return this.graph.masterTap.levels();
  }

  /** Release audio resources. The engine can be used again: setGroup starts it afresh. */
  dispose() {
    this.clear();
    void this.graph?.context.close();
    this.graph = null;
  }
}

/** Move a gain to a value in a straight line, from where it is now. */
function ramp(param: AudioParam, value: number, now: number, seconds: number) {
  param.cancelScheduledValues(now);
  param.setValueAtTime(param.value, now);
  param.linearRampToValueAtTime(value, now + seconds);
}
