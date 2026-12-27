# What an agent is told, and where it comes from

The decision prompt is the only channel between the engine and an agent.
This note describes the parts of it that speak of the agent itself and of
the world's rules, the records they rest on, and the rules they follow. It
covers changes made after the twelve-agent run of December 2026, in
`src/agents/drives.py`, `src/agents/continuity.py`, `src/agents/reflection.py`
and `src/agents/world_rules.py`.

Two principles run through all of it.

- **An agent is told only what the engine knows.** Where the engine cannot
  know something, it says nothing, or says only what it does know.
- **Nothing is urged.** No sentence suggests changing a goal, a plan or a
  habit. Repetition may be exactly what an agent meant.

## The inner life: three sentences made true

`format_inner_life` describes what an agent feels. Three of its sentences
were false.

**"You have never tried: …"** listed actions by one name while the engine
counted them under another, so an agent with 114 gatherings behind it was
told it had never tried gathering. An action now counts as tried when the
agent has attempted it, whatever came of it (the record `actions_tried`,
kept from the attempt, a refused invention included); a count of activity
keeps an action off the list but proves no attempt, since a lesson raises a
count too. Repair is never named, because a repair is counted as a build.

**"You have never shared this knowledge with anyone"** was said to every
agent with ten of its main activity. A lesson is now counted on the teacher
(`lessons_taught`) and on the learner (`lessons_received`), a delivered
message on the speaker (`messages_heard`), and the line says what is
certain: taught, heard, tried to speak, none of these, or, where a count of
communication is all there is, nothing of speaking.

**"You have done 'gathering' 97 times"** read a score as a count. The score
is the agent's own attempts plus three for each lesson it was given, and is
what its tiers are judged by. The agent's own attempts are now counted by
action (`actions_done`), the line says how many times it did the activity
and how many times it was taught it, and an agent of an older save, whose
own attempts are not known, is told its score as a score. "You understand it
better than most" is said only where the agent's count is above more than
half of the other agents'.

## The notice of repetition remembers

The inner life speaks of repetitive actions from Maslow level 6, when the
agent's last ten actions hold at most three kinds. It used to say the same
sentence on every such turn. It now keeps the stretch on the agent
(`repetition_first_tick`, `repetition_first_kinds`, `repetition_kinds`,
`repetition_notices`, `untried_at_notice`) and says what is true of it:

- the first turn: the sentence as before;
- a later turn: "…, since tick N. You have been told this K times before.";
- the turn after the agent first tries something it was told it never had:
  "Since you were told, you have tried: X." and nothing else of repetition;
- the turn a stretch ends: "Your recent actions are no longer repetitive: …
  had repeated since tick N."

`tell_of_repetition` is the one place the inner life writes to the agent,
once a turn, at the first step. Nothing is told or remembered below level 6,
since a telling the agent cannot see is not a telling. A line is withheld at
a step of the turn at which the agent's own action has made it false. An
acknowledgement rests on a recorded attempt, never on a count.

## How long a goal and a plan have been held

`describe_goals` and `describe_plan` show each goal and the plan with the
tick it was set at and for how long it has been held, and say when the
current plan's shape, with places and other numbers normalised away, is
that of three or more of the last twenty plans set. A goal is never replaced
and a plan never altered. For a save made before the record existed a goal's
tick is read from what the agent remembers of setting it, where it still
remembers; a plan's tick cannot be recovered and is not shown.

## The agent's own words

`src/agents/reflection.py` keeps two kinds of words, and nothing else, in
`AgentState.reflections`, apart from the agent's memory of events so that
the flood of discovery entries cannot evict them:

- what the agent said when it was asked to look back. The schedule asks
  every 25 ticks of an agent's age, on the turn it falls due, whatever else
  caused the turn; the words of the reply at the first step are kept whole;
- what the agent chose to keep with `reflect`, a meta-action like setting a
  goal, offered as a tool and readable from a line `REFLECT "…"`. It does
  not use the step's action.

The same words said again count on the first saying. At most thirty thoughts
are kept; the one said longest ago gives way. The prompt shows the newest
two and up to two more that name something in the agent's sight, in whole
sentences up to 600 characters; the whole text is kept whether or not it is
shown whole. The engine writes nothing there in its own voice, not even its
fallback words when a model cannot be reached, and never rewrites a word.
The look-back no longer writes "Periodic self-reflection moment." anywhere.

## The world's rules

`src/agents/world_rules.py` builds the two blocks of fixed text from the
configuration, some sentences with the engine's own functions. Each sentence
was checked against the code that implements its mechanic. Five were false
and were corrected:

| Was | Is |
|---|---|
| "DONE to end your turn." | with tools offered: "A turn runs up to N steps and ends by itself." There is no `done` tool. |
| "Building structures in the same area creates compounding benefits — the land becomes more productive. Resources regenerate faster near structures." | "Every structure standing on a tile makes the resources of that same tile regrow faster, in proportion to how many stand there: it does not compound and does not reach other tiles. Each structure also takes a little of the tile's resources every tick — more, at rest, than it gives back to the resource it takes from." |
| "More structures = stronger settlement." | removed: the settlement benefit is a threshold of four structures within two tiles. |
| "Multiple shelters on a tile compound their protective effect. Multiple paths compound their speed." | built from the engine's multipliers: "A second shelter on the tile helps less than the first, a third less still, a fourth less still; from the fifth on, none." A path lowers the cost of entering a tile and never changes speed. |
| "If feasible, it becomes a recipe everyone can learn." | every agent alive at that moment may build it; a later arrival is not told. |

Several were misleading and are now exact:

- a composition consumes both inputs and may be refused;
- practice pays in reaching the tile moved to and in how far a voice
  carries; teaching passes only from the tier named master;
- "on a tile with none left a structure is gone in about 50 ticks" would
  have been false for a tile gathered to nothing, which feeds its structures
  again next tick; the sentence is "…while the tile under them feeds them,
  and are gone in about 50 ticks when it does not";
- a recipe whose inputs are structures is listed with `COMPOSE`, since
  `BUILD` can never make it; one that takes more than an agent can carry is
  said to be unbuildable.

Three rules hold for every sentence:

- **Said only where its mechanic is on.** The shipped presets switch
  composing, rules, inventing, specialisation or the world's answer to
  building off; the sentences on what is off are not said.
- **Numbers and names from the configuration**, or from the code's
  constants where that is what the engine uses.
- **Shapes computed, not asserted.** What a second, a third and further
  shelters or paths add is computed with the engine's multipliers at the
  configured strength, and only what holds of the curve is said; what one
  structure cuts is the engine's multiplier for one, its floor included.

What the author wrote that was true stays word for word, the advice with it.

In a reply of words, a `COMPOSE a + b` command is read with each name whole,
spelled with spaces or without, so that a structure's own name with an
apostrophe or a hyphen is one name, as `BUILD` already read its names.

## Where knowledge comes from

The two blocks are titled as given to every agent alike; the second is no
longer put in the agent's mouth as "things you've noticed". A paragraph
after them says what is given and true, that the descriptions of structures
agents invented are what was said of them and may be wrong, that what is
perceived and recorded is what the agent saw and did, that another agent's
words may be wrong, and that what the agent makes of it is its own. The
memory's heading says it holds records of what happened to the agent and of
what others said to it.

Nothing in the rules says anything of material on its own, or says or denies
whether resources regrow by themselves.

## Records kept on an agent

| Field | Kept by | Read by |
|---|---|---|
| `actions_tried` | `note_action` | the list of actions never tried; acknowledgements |
| `actions_done` | `note_action` | "You have done 'X' N times"; `None` for an agent of an older save |
| `lessons_taught`, `lessons_received` | `apply_teaching` | "you have taught it to others"; "been taught it N times" |
| `messages_heard` | `_deliver_message` | "You have spoken with others" |
| `repetition_*`, `untried_at_notice` | `tell_of_repetition` | the notice of repetition |
| `goal_set_ticks`, `plan_set_tick`, `plan_shapes` | `note_goal`, `note_plan` | the ages of goals and plans |
| `reflections` | `keep_words` | the agent's own words in the prompt; the API's agent detail |

All are saved with the agent. A save made before a record existed loads
without it: lessons are read from what learners remember, a goal's tick from
what the agent remembers of setting it, and the rest is simply not known,
and not claimed.

## Limits

- A step leaves one memory, "Step N: …", holding the first 100 characters of
  its reason; that is unchanged here.
- A look-back lost to an unreachable model waits for the next interval.
- The notice of repetition reads the kinds among the last ten actions at a
  step, which is sound at the default of four steps a turn and not at eleven
  or more.
- In the twelve-agent run no agent's plans repeated in shape, so the line on
  a plan's shape was silent for all of them.
