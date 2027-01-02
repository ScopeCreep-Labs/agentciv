/**
 * @vitest-environment jsdom
 *
 * Tests for the live provider with the API and the socket mocked: it fills
 * the same context the replay provider does, from the API as the components
 * once fetched it themselves.
 */

import { expect, test, vi } from "vitest";
import { BusEventType, type AgentDetailResponse, type RuleListResponse, type WorldStateResponse } from "../types";

const state: WorldStateResponse = {
  tick: 7,
  grid_width: 2,
  grid_height: 2,
  tiles: Array.from({ length: 2 }, (_, x) =>
    Array.from({ length: 2 }, (_, y) => ({ position: { x, y }, terrain: "plain", resources: {}, structures: [] })),
  ),
  agents: [{ id: 1, position: { x: 0, y: 0 }, wellbeing: 1, curiosity: 1, degradation_ratio: 0, specialisations: [], goals: [], age: 7, current_action_type: null, inventory_count: 0, needs_critical: false, name: null }],
  stats: {
    current_tick: 7,
    total_agents: 1,
    total_structures: 0,
    total_innovations: 0,
    total_compositions: 0,
    total_recipes: 0,
    total_rules: 0,
    established_rules: 0,
    total_milestones: 0,
    total_specialised_agents: 0,
    uptime_ticks: 7,
  },
};

vi.mock("../api/client", () => ({
  fetchState: vi.fn(async () => state),
  fetchHistoryState: vi.fn(async () => state),
  fetchAgent: vi.fn(async (id: number): Promise<AgentDetailResponse> => ({ ...(state.agents[0] as object), id, needs: { levels: {} }, capabilities: {} } as AgentDetailResponse)),
  fetchAgentInteractions: vi.fn(async (id: number, partner?: number) => ({ agent_id: id, messages: [{ sender_id: id, receiver_id: partner ?? 2, content: "hi", tick: 3 }] })),
  fetchMilestones: vi.fn(async () => ({ milestones: [{ tick: 5, name: "First words", commentary: "Hello." }] })),
  fetchNarratives: vi.fn(async () => ({ narratives: [{ tick: 6, text: "Two met." }] })),
  fetchRules: vi.fn(async (): Promise<RuleListResponse> => ({ rules: [], total: 0, established_count: 0 })),
  fetchConfig: vi.fn(async () => ({ rule_establishment_threshold: 0.6, enable_collective_rules: true })),
}));

type Heard = (event: { type: string; tick: number; data: Record<string, unknown> }) => void;
const socket: { heard: Heard | null; status: "connected" | "reconnecting" | "disconnected" } = { heard: null, status: "connected" };
vi.mock("../api/websocket", () => ({
  useWebSocket: ({ onEvent }: { onEvent: Heard }) => {
    socket.heard = onEvent;
    return { status: socket.status };
  },
}));

test("the live provider fills the context from the API", async () => {
  const { SimulationProvider } = await import("../simulation/SimulationProvider");
  const { useSimulation } = await import("../simulation/context");
  const { renderForTest } = await import("../replay/renderForTest");
  const seen: { current: ReturnType<typeof useSimulation> | null } = { current: null };
  let detail: AgentDetailResponse | null = null;
  function Probe() {
    const c = useSimulation();
    seen.current = c;
    return <pre>{JSON.stringify({ tick: c.currentTick, live: c.isLive, milestones: c.milestones, narratives: c.narratives, rules: c.rulesProvider?.(7) ?? null, threshold: c.ruleThreshold, enabled: c.rulesEnabled, replay: c.replayInfo ?? null, problem: c.problem ?? null })}</pre>;
  }
  const rendered = await renderForTest(
    <SimulationProvider>
      <Probe />
    </SimulationProvider>,
  );
  await rendered.wait(() => rendered.text().includes("First words") && rendered.text().includes('"total":0'), "the API's answers");
  expect(JSON.parse(rendered.container.querySelector("pre")?.textContent ?? "{}")).toEqual({
    tick: 7,
    live: true,
    milestones: [{ tick: 5, name: "First words", commentary: "Hello." }],
    narratives: [{ tick: 6, text: "Two met." }],
    rules: { rules: [], total: 0, established_count: 0 },
    threshold: 0.6,
    enabled: true,
    replay: null,
    problem: null,
  });
  detail = await seen.current!.loadAgentDetail(1);
  expect(detail?.id).toBe(1);
  expect(await seen.current!.loadInteractions(1, 2)).toEqual({ agent_id: 1, messages: [{ sender_id: 1, receiver_id: 2, content: "hi", tick: 3 }] });
  expect(seen.current?.speed).toBeUndefined();
  expect(seen.current?.setSpeed).toBeUndefined();
  expect(seen.current?.playing).toBeUndefined();
  await rendered.unmount();
});

test("a live read that fails rejects, and is not an absence", async () => {
  const client = await import("../api/client");
  vi.mocked(client.fetchAgent).mockRejectedValueOnce(new Error("down"));
  vi.mocked(client.fetchAgentInteractions).mockRejectedValueOnce(new Error("down"));
  const { SimulationProvider } = await import("../simulation/SimulationProvider");
  const { useSimulation } = await import("../simulation/context");
  const { renderForTest } = await import("../replay/renderForTest");
  const seen: { current: ReturnType<typeof useSimulation> | null } = { current: null };
  function Probe() {
    seen.current = useSimulation();
    return null;
  }
  const rendered = await renderForTest(
    <SimulationProvider>
      <Probe />
    </SimulationProvider>,
  );
  await expect(seen.current!.loadAgentDetail(1)).rejects.toThrow("down");
  await expect(seen.current!.loadInteractions(1)).rejects.toThrow("down");
  await rendered.unmount();
});

test("at each tick's end the chronicle and the rules are read again, and the latest tick moves", async () => {
  const client = await import("../api/client");
  const before = {
    milestones: vi.mocked(client.fetchMilestones).mock.calls.length,
    narratives: vi.mocked(client.fetchNarratives).mock.calls.length,
    rules: vi.mocked(client.fetchRules).mock.calls.length,
    state: vi.mocked(client.fetchState).mock.calls.length,
  };
  const { SimulationProvider } = await import("../simulation/SimulationProvider");
  const { useSimulation } = await import("../simulation/context");
  const { renderForTest } = await import("../replay/renderForTest");
  const seen: { current: ReturnType<typeof useSimulation> | null } = { current: null };
  function Probe() {
    seen.current = useSimulation();
    return <span>{seen.current.latestTick}</span>;
  }
  const rendered = await renderForTest(
    <SimulationProvider>
      <Probe />
    </SimulationProvider>,
  );
  await rendered.wait(() => seen.current !== null && rendered.text() === "7", "the state read once");
  expect(vi.mocked(client.fetchMilestones).mock.calls.length - before.milestones).toBe(1);
  expect(vi.mocked(client.fetchRules).mock.calls.length - before.rules).toBe(1);
  expect(vi.mocked(client.fetchConfig)).toHaveBeenCalledTimes(1);
  expect(vi.mocked(client.fetchState).mock.calls.length - before.state).toBe(1);
  const act = (await import("react")).act;
  await act(async () => {
    socket.heard?.({ type: BusEventType.TICK_END, tick: 8, data: {} });
  });
  await rendered.wait(() => rendered.text() === "9", "the latest tick is the one after the end");
  expect(vi.mocked(client.fetchMilestones).mock.calls.length - before.milestones).toBe(2);
  expect(vi.mocked(client.fetchNarratives).mock.calls.length - before.narratives).toBe(2);
  expect(vi.mocked(client.fetchRules).mock.calls.length - before.rules).toBe(2);
  expect(vi.mocked(client.fetchState).mock.calls.length - before.state).toBe(2);
  await rendered.unmount();
});

test("live, a milestone is celebrated as its event arrives, though the state is a tick ahead", async () => {
  const { renderForTest, stubObservers } = await import("../replay/renderForTest");
  const { default: FishbowlLayout } = await import("../components/fishbowl/FishbowlLayout");
  const { SimulationProvider } = await import("../simulation/SimulationProvider");
  stubObservers();
  const rendered = await renderForTest(
    <SimulationProvider>
      <FishbowlLayout />
    </SimulationProvider>,
  );
  await rendered.wait(() => rendered.text().includes("Event Feed"), "the feed");
  const act = (await import("react")).act;
  await act(async () => {
    // The state on show is at tick 7: the watcher's event is a tick behind it, as the engine orders them
    socket.heard?.({ type: "watcher_milestone", tick: 6, data: { name: "First contact", commentary: "Two met." } });
  });
  await rendered.wait(() => rendered.container.querySelector(".pointer-events-auto.absolute.inset-0.z-20") !== null, "the celebration");
  expect(rendered.container.querySelector(".pointer-events-auto.absolute.inset-0.z-20")?.textContent).toContain("First contact");
  await rendered.unmount();
});


test("live, a structure's upkeep is counted for its tick and never listed in the feed, one line per tick", async () => {
  const { renderForTest, stubObservers } = await import("../replay/renderForTest");
  const { SimulationProvider } = await import("./SimulationProvider");
  const { useSimulation } = await import("../simulation/context");
  const seen: { current: ReturnType<typeof useSimulation> | null } = { current: null };
  function Probe() {
    seen.current = useSimulation();
    return null;
  }
  stubObservers();
  const rendered = await renderForTest(
    <SimulationProvider>
      <Probe />
    </SimulationProvider>,
  );
  await rendered.wait(() => seen.current?.isLive === true && seen.current!.feedEvents.length === 0, "live, an empty feed");
  const act = (await import("react")).act;
  // As the engine sends it over the socket, with no agent
  const taking = (resource: string) =>
    ({ type: "maintenance_consumed", tick: 8, agent_id: null, data: { structure_type: "path", resource_type: resource } }) as {
      type: string;
      tick: number;
      data: Record<string, unknown>;
    };
  await act(async () => {
    socket.heard?.(taking("material"));
    socket.heard?.({ type: "reasoning_step", tick: 8, agent_id: 0, data: { response: "Still thinking" } } as { type: string; tick: number; data: Record<string, unknown> });
    socket.heard?.(taking("material"));
    socket.heard?.(taking("water"));
  });
  expect(seen.current!.feedEvents.map((ev) => ev.type)).toEqual(["reasoning_step"]);
  expect(seen.current!.upkeep).toEqual([{ tick: 8, takings: 3, byResource: { material: 2, water: 1 } }]);
  // The bookends of a tick and of a turn are the engine's bookkeeping: never listed either
  await act(async () => {
    socket.heard?.({ type: "tick_start", tick: 9, data: { agent_count: 2 } });
    socket.heard?.({ type: "agentic_turn_start", tick: 9, data: { backend: "default" } });
    socket.heard?.({ type: "maintenance_consumed", tick: 9, data: { structure_type: "path", resource_type: "food" } });
    socket.heard?.({ type: "agentic_turn_end", tick: 9, data: { reason: "done", steps: 1 } });
    socket.heard?.({ type: "tick_end", tick: 9, data: { agent_count: 2 } });
  });
  expect(seen.current!.upkeep).toEqual([
    { tick: 8, takings: 3, byResource: { material: 2, water: 1 } },
    { tick: 9, takings: 1, byResource: { food: 1 } },
  ]);
  expect(seen.current!.feedEvents.map((ev) => ev.type)).toEqual(["reasoning_step"]);
  await rendered.unmount();
});
