/**
 * StructureInspector — detail panel for the structure selected on the map.
 *
 * Shows what each structure on the selected tile is, what it does, who built
 * it and when, its condition, and for a storage what it holds. Reads the map
 * data the viewer already holds, so live and replay behave the same.
 */

import { useSimulation } from "../../hooks/useSimulation";
import type { StructureSchema } from "../../types";

// ---------------------------------------------------------------------------
// What the base structure types do, in the words the agents themselves get
// ---------------------------------------------------------------------------

const BASE_TYPES: Record<string, { name: string; does: string }> = {
  shelter: {
    name: "Shelter",
    does: "Reduces how fast an agent's capabilities degrade when its needs are low.",
  },
  storage: {
    name: "Storage",
    does: "Holds resources for anyone to take later.",
  },
  marker: {
    name: "Marker",
    does: "Leaves a message that others can read.",
  },
  path: {
    name: "Path",
    does: "Makes this tile faster to cross.",
  },
};

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

function capitalize(word: string): string {
  return word.charAt(0).toUpperCase() + word.slice(1);
}

// Moving focus to a heading when its inspector appears keeps keyboard users
// with the content they just chose, even when a link they clicked is replaced.
// The heading is focusable only by script (tabIndex -1), not in the tab order.
function focusOnMount(el: HTMLElement | null) {
  el?.focus({ preventScroll: true });
}

function HoldingBar({ held, capacity }: { held: number; capacity: number }) {
  if (capacity <= 0) return null;
  const share = Math.max(0, Math.min(1, held / capacity));
  return (
    <div
      aria-hidden="true"
      className="h-2 w-full overflow-hidden rounded-sm border border-border bg-parchment"
    >
      <div className="h-full bg-earth" style={{ width: `${share * 100}%` }} />
    </div>
  );
}

function StorageContents({ structure }: { structure: StructureSchema }) {
  const entries = Object.entries(structure.stored_resources ?? {}).filter(
    ([, amount]) => amount > 0,
  );
  const held = entries.reduce((total, [, amount]) => total + amount, 0);
  const capacity = structure.capacity;

  return (
    <div className="mt-3 space-y-1.5">
      <p className="text-sm text-ink">
        <span className="font-semibold tabular-nums">
          Holds {Math.round(held)} of {Math.round(capacity)}
        </span>
        {capacity > 0 && held >= capacity && " (full)"}
      </p>
      <HoldingBar held={held} capacity={capacity} />
      <p className="text-sm text-ink-light">
        {entries.length === 0
          ? "Empty. Nothing has been stored here yet."
          : entries.map(([type, amount]) => `${Math.round(amount)} ${type}`).join(", ")}
      </p>
    </div>
  );
}

function StructureDetail({
  structure,
  focus = false,
}: {
  structure: StructureSchema;
  focus?: boolean;
}) {
  const base = BASE_TYPES[structure.structure_type];
  const name = structure.custom_name ?? base?.name ?? capitalize(structure.structure_type);
  const does =
    structure.custom_description ?? base?.does ?? "A structure of this world.";
  const condition = Math.round(structure.health * 100);
  const composedFrom = structure.composed_from ?? [];

  return (
    <div>
      {/* An h3 here would ignore its size class: the stylesheet sets heading
          sizes outside Tailwind's cascade layer. h4 matches the agent header. */}
      <h4
        ref={focus ? focusOnMount : undefined}
        tabIndex={-1}
        className="font-heading text-sm font-semibold text-ink"
      >
        {name}
      </h4>
      <p className="text-xs text-ink-light">
        {structure.custom_name && base ? `${base.name} ` : ""}
        built by Agent {structure.builder_id} in tick {structure.built_tick}
      </p>
      <p className="mt-2 text-sm leading-relaxed text-ink">{does}</p>

      <p className="mt-3 text-sm text-ink">
        Condition{" "}
        <span className="font-semibold tabular-nums">{condition}%</span>
        {condition < 50 && (
          <span className="text-ink-light"> (decaying; a repair would restore it)</span>
        )}
      </p>

      {structure.structure_type === "storage" && <StorageContents structure={structure} />}

      {structure.message && (
        <blockquote className="mt-3 border-l-2 border-border pl-3 text-sm italic leading-relaxed text-ink">
          {structure.message}
        </blockquote>
      )}

      {composedFrom.length > 0 && (
        <p className="mt-3 text-sm text-ink-light">
          Made by combining {composedFrom.join(" and ")}.
        </p>
      )}
    </div>
  );
}

function StandingHere({
  ids,
  onSelectAgent,
}: {
  ids: number[];
  onSelectAgent: (id: number) => void;
}) {
  if (ids.length === 0) return null;
  return (
    <p className="mt-4 border-t border-border pt-3 text-sm text-ink-light">
      Standing here:{" "}
      {ids.map((id, index) => (
        <span key={id}>
          {index > 0 && ", "}
          <button
            type="button"
            onClick={() => onSelectAgent(id)}
            className="inline-flex min-h-6 items-center text-ink underline underline-offset-2 hover:text-ink-light focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink"
          >
            Agent {id}
          </button>
        </span>
      ))}
    </p>
  );
}

export default function StructureInspector() {
  const { worldState, selectedTile, selectAgent, currentTick } = useSimulation();

  if (!selectedTile || !worldState) {
    return (
      <div className="flex h-full flex-col items-center justify-center px-6 text-center">
        <p
          ref={focusOnMount}
          tabIndex={-1}
          className="mb-2 font-heading text-sm font-semibold text-ink"
        >
          Inspector
        </p>
        <p className="text-xs leading-relaxed text-ink-light">
          Click an agent or a structure on the map to inspect it.
        </p>
      </div>
    );
  }

  const tile = selectedTile;
  const structures = (
    worldState.tiles[tile.x]?.[tile.y]?.structures ?? []
  ).filter((s) => s.health > 0);
  const agentsHere = worldState.agents
    .filter((a) => a.position.x === tile.x && a.position.y === tile.y)
    .map((a) => a.id);

  return (
    <div className="h-full overflow-y-auto px-4 py-3">
      <p className="mb-3 text-xs text-ink-light">
        Tile [{tile.x}, {tile.y}] at tick {currentTick}
      </p>

      {structures.length === 0 ? (
        <p className="text-sm leading-relaxed text-ink-light">
          Nothing is built at [{tile.x}, {tile.y}] at tick {currentTick}.
        </p>
      ) : (
        <div className="space-y-4">
          {structures.map((structure, index) => (
            <div
              key={`${structure.structure_type}-${structure.built_tick}-${structure.builder_id}-${index}`}
              className={index > 0 ? "border-t border-border pt-4" : undefined}
            >
              <StructureDetail structure={structure} focus={index === 0} />
            </div>
          ))}
        </div>
      )}

      <StandingHere ids={agentsHere} onSelectAgent={selectAgent} />
    </div>
  );
}
