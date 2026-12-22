import { type APIRequestContext, expect, type Page } from "@playwright/test";

export const RATE = 44_100;

/** A 16-bit mono WAV of one generated sine wave. */
export function sineWav(hz: number, seconds: number, amplitude = 0.4): Buffer {
  const samples = Math.round(seconds * RATE);
  const wav = Buffer.alloc(44 + samples * 2);
  wav.write("RIFF", 0);
  wav.writeUInt32LE(36 + samples * 2, 4);
  wav.write("WAVEfmt ", 8);
  wav.writeUInt32LE(16, 16);
  wav.writeUInt16LE(1, 20);
  wav.writeUInt16LE(1, 22);
  wav.writeUInt32LE(RATE, 24);
  wav.writeUInt32LE(RATE * 2, 28);
  wav.writeUInt16LE(2, 32);
  wav.writeUInt16LE(16, 34);
  wav.write("data", 36);
  wav.writeUInt32LE(samples * 2, 40);
  for (let i = 0; i < samples; i++) {
    const value = Math.sin((2 * Math.PI * hz * i) / RATE) * amplitude;
    wav.writeInt16LE(Math.round(value * 32767), 44 + i * 2);
  }
  return wav;
}

export interface TestProject {
  id: string;
  sessionId: number;
  tracks: { id: number; name: string }[];
}

interface Stem {
  name: string;
  hz: number;
  amplitude?: number;
}

export async function createProject(
  request: APIRequestContext,
  name: string,
  stems: Stem[] = [
    { name: "vocal", hz: 440 },
    { name: "bass", hz: 110 },
  ],
  seconds = 12,
): Promise<TestProject> {
  const created = await request.post("/api/projects", { data: { name } });
  expect(created.ok()).toBeTruthy();
  const project = (await created.json()) as { id: string; sessions: { id: number }[] };
  const sessionId = project.sessions[0]!.id;
  const tracks: TestProject["tracks"] = [];
  for (const stem of stems) {
    const response = await request.post(
      `/api/projects/${project.id}/sessions/${sessionId}/tracks`,
      {
        multipart: {
          files: {
            name: `${stem.name}.wav`,
            mimeType: "audio/wav",
            buffer: sineWav(stem.hz, seconds, stem.amplitude),
          },
        },
      },
    );
    expect(response.ok()).toBeTruthy();
    tracks.push(...((await response.json()) as { tracks: TestProject["tracks"] }).tracks);
  }
  return { id: project.id, sessionId, tracks };
}

/** Render the whole session and wait for the file. */
export async function renderMix(request: APIRequestContext, project: TestProject): Promise<string> {
  const base = `/api/projects/${project.id}`;
  const created = await request.post(`${base}/sessions/${project.sessionId}/renders`, {
    data: { kind: "preview" },
  });
  expect(created.ok()).toBeTruthy();
  const { id } = (await created.json()) as { id: string };
  await expect
    .poll(async () => {
      const render = await request.get(`${base}/renders/${id}`);
      return ((await render.json()) as { status: string }).status;
    })
    .toBe("done");
  return id;
}

/**
 * Record what the page sends to the speakers. Every node that connects to the destination
 * also feeds a recorder, so the tests measure the real output and need no test hooks in
 * the app. The recorder is a worklet: it runs on the audio thread and misses nothing while
 * the page is busy.
 */
export async function recordOutput(page: Page) {
  await page.addInitScript(() => {
    const store = { samples: [] as number[], rate: 0, on: false };
    Object.assign(window, { __output: store });
    const connect = AudioNode.prototype.connect;
    const recorders = new WeakMap<BaseAudioContext, AudioNode>();
    const module = URL.createObjectURL(
      new Blob(
        [
          `registerProcessor("recorder", class extends AudioWorkletProcessor {
            process([input]) {
              this.port.postMessage(input[0] ?? new Float32Array(128));
              return true;
            }
          });`,
        ],
        { type: "text/javascript" },
      ),
    );
    AudioNode.prototype.connect = function (this: AudioNode, ...args: never[]) {
      const target = args[0] as unknown;
      if (target instanceof AudioDestinationNode && this.context instanceof AudioContext) {
        const { context } = this;
        let recorder = recorders.get(context);
        if (!recorder) {
          const bus = context.createGain();
          recorders.set(context, (recorder = bus));
          store.rate = context.sampleRate;
          void context.audioWorklet.addModule(module).then(() => {
            const node = new AudioWorkletNode(context, "recorder");
            node.port.onmessage = (event: MessageEvent<Float32Array>) => {
              if (store.on) store.samples.push(...event.data);
            };
            connect.call(bus, node);
            connect.call(node, target);
          });
        }
        connect.call(this, recorder);
      }
      return connect.apply(this, args);
    } as typeof connect;
  });
}

interface Output {
  samples: number[];
  rate: number;
}

type Recorder = Window & { __output: Output & { on: boolean } };

export async function startRecording(page: Page) {
  await page.evaluate(() => {
    const output = (window as unknown as Recorder).__output;
    output.samples = [];
    output.on = true;
  });
}

export async function stopRecording(page: Page): Promise<Output> {
  return page.evaluate(() => {
    const output = (window as unknown as Recorder).__output;
    output.on = false;
    return { samples: output.samples, rate: output.rate };
  });
}

/** Amplitude of one frequency in a block of samples (Goertzel). */
export function toneLevel(samples: number[], rate: number, hz: number): number {
  const w = (2 * Math.PI * hz) / rate;
  let re = 0;
  let im = 0;
  samples.forEach((sample, i) => {
    re += sample * Math.cos(w * i);
    im += sample * Math.sin(w * i);
  });
  return (2 * Math.hypot(re, im)) / samples.length;
}

/** RMS of consecutive blocks. */
export function blockLevels(samples: number[], size: number): number[] {
  const levels: number[] = [];
  for (let i = 0; i + size <= samples.length; i += size) {
    let sum = 0;
    for (let j = i; j < i + size; j++) sum += samples[j]! ** 2;
    levels.push(Math.sqrt(sum / size));
  }
  return levels;
}

/** Largest jump between neighbouring samples: a click is far above the signal's own slope. */
export function largestStep(samples: number[]): number {
  let largest = 0;
  for (let i = 1; i < samples.length; i++) {
    largest = Math.max(largest, Math.abs(samples[i]! - samples[i - 1]!));
  }
  return largest;
}
