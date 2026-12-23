import { beforeEach, expect, it, vi } from "vitest";

import type { Track } from "../api/types";
import { audio } from "../test/setup";
import { curveDb } from "./engine";
import {
  type ComparisonSide,
  PlaybackController,
  type PlaybackVersion,
  toEngineTracks,
} from "./playback";

const SESSION = { projectId: "p1", projectName: "Song", sessionId: 1, sessionName: "Main mix" };
const TRACK = {
  id: 7,
  duration_seconds: 60,
  start_offset_seconds: 0,
  gain_db: 0,
  pan: 0,
  mute: false,
  solo: false,
} as Track;
const LIVE_MIX: PlaybackVersion = { kind: "mix" };
const render = (renderId: string): PlaybackVersion => ({
  kind: "render",
  renderId,
  label: renderId,
  duration: 60,
});
const side = (key: string): ComparisonSide => ({ key, label: key, url: `/${key}`, duration: 60 });

const requests: string[] = [];
let broken: string | null = null;

beforeEach(() => {
  requests.length = 0;
  broken = null;
  vi.stubGlobal("fetch", (url: string) => {
    requests.push(url);
    return Promise.resolve(
      new Response("", { status: broken && url.includes(broken) ? 500 : 200 }),
    );
  });
});

async function playing() {
  const controller = new PlaybackController();
  controller.loadSession(SESSION, [TRACK], 0);
  await vi.waitFor(() => expect(controller.engine.getSnapshot().loads.get(7)?.state).toBe("ready"));
  controller.toggle();
  await vi.waitFor(() => expect(controller.engine.getSnapshot().playing).toBe(true));
  return controller;
}

it("keeps the position and decodes each version once while switching back and forth", async () => {
  const controller = await playing();
  audio.time += 10;
  for (const version of [render("r1"), LIVE_MIX, render("r1"), LIVE_MIX]) {
    controller.setVersion(version);
    await vi.waitFor(() => expect(controller.getState()).toMatchObject({ version, pending: null }));
  }
  expect(controller.engine.position).toBeCloseTo(10, 1);
  expect(requests).toHaveLength(2);
  expect(audio.stops).toBe(0);
});

it("plays on with the previous version when the new one cannot be loaded", async () => {
  const controller = await playing();
  broken = "gone";
  controller.setVersion(render("gone"));
  await vi.waitFor(() => expect(controller.getState().versionError).toBe("Could not load gone."));
  expect(controller.getState()).toMatchObject({ version: LIVE_MIX, pending: null });
  expect(controller.engine.activeGroup).toBe("mix");
  expect(controller.engine.getSnapshot().playing).toBe(true);
});

it("follows the last choice when several are made quickly", async () => {
  const controller = await playing();
  controller.setVersion(render("r1"));
  controller.setVersion(render("r2"));
  await vi.waitFor(() => expect(controller.engine.activeGroup).toBe("r2"));
  expect(controller.getState()).toMatchObject({ version: { renderId: "r2" }, pending: null });
});

it("compares finished files, reports their load state, and returns to the live mix", async () => {
  const controller = await playing();
  broken = "reference";
  const sides = [side("original"), side("master"), side("reference")];
  controller.setComparison(sides, "master");
  await vi.waitFor(() => expect(controller.engine.activeGroup).toBe("comparison"));
  expect(controller.getState().version).toMatchObject({ renderId: "master" });
  const { loads } = controller.engine.getSnapshot();
  expect(loads.get(controller.comparisonChannel("/original")!)?.state).toBe("ready");
  expect(loads.get(controller.comparisonChannel("/reference")!)?.state).toBe("error");
  // The live mix's tracks keep their own state.
  expect(loads.get(7)?.state).toBe("ready");

  const { sources } = audio;
  controller.setComparison(sides, "original");
  expect(controller.getState().version).toMatchObject({ renderId: "original" });
  expect(audio.sources).toBe(sources);
  controller.setVersion(LIVE_MIX);
  await vi.waitFor(() => expect(controller.engine.activeGroup).toBe("mix"));
});

it("does not notify anyone when the same comparison is set again", async () => {
  const controller = await playing();
  controller.setComparison([side("a"), side("b")], "a");
  await vi.waitFor(() => expect(controller.getState().version).toMatchObject({ renderId: "a" }));
  await vi.waitFor(() => expect(controller.getState().pending).toBeNull());
  const listener = vi.fn();
  controller.subscribe(listener);
  controller.setComparison([side("a"), side("b")], "a");
  await Promise.resolve();
  expect(listener).not.toHaveBeenCalled();
});

it("stops and forgets the old audio when another session opens", async () => {
  const controller = await playing();
  controller.loadSession({ ...SESSION, sessionId: 2 }, [{ ...TRACK, id: 8 }], 0);
  expect(controller.engine.getSnapshot().playing).toBe(false);
  expect(controller.engine.position).toBe(0);
  expect([...controller.engine.getSnapshot().loads.keys()]).toEqual([8]);
});

it("applies the fader and mute of a track's bus to the live mix", () => {
  const bus = { id: "b1", name: "Drums", gain_db: -6, mute: false, effects: [] };
  const routed = { ...TRACK, gain_db: -2, output_bus: "b1" };
  const [one, other] = toEngineTracks("p1", [routed, { ...TRACK, output_bus: null }], [bus]);
  expect(one).toMatchObject({ gainDb: -8, mute: false });
  expect(other).toMatchObject({ gainDb: 0, mute: false });
  const [muted] = toEngineTracks("p1", [routed], [{ ...bus, mute: true }]);
  expect(muted!.mute).toBe(true);
});

it("reads a level curve between its corners", () => {
  const curve: [number, number][] = [
    [0, 0],
    [9, 0],
    [11, -6],
  ];
  expect(curveDb(curve, 5)).toBe(0);
  expect(curveDb(curve, 10)).toBe(-3);
  expect(curveDb(curve, 99)).toBe(-6);
  expect(curveDb([[0, 2]], 5)).toBe(2);
  expect(curveDb([], 5)).toBe(0);
});
