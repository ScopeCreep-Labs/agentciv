"""Tests for an agent's current action: whole, in words, and up to date."""

import asyncio
import json

from src.agents.agentic_loop import AgenticLoop
from src.agents.llm import REASON_MAX_CHARS, Decision, LLMClient, ToolCall, reason_from
from src.agents.tool_calls import actions_from_calls
from src.api.converters import action_to_schema
from src.api.schemas import ActionSchema
from src.config import SimulationConfig
from src.engine.environment import generate_world
from src.engine.persistence import load_state, save_state
from src.types import Action, ActionType, BusEventType, EventBus


def _world(steps=1):
    config = SimulationConfig(
        initial_agent_count=4,
        grid_width=9,
        grid_height=9,
        max_steps_per_agentic_turn=steps,
    )
    world, world_state = generate_world(config)
    loop = AgenticLoop(config, LLMClient(config), EventBus())
    loop.world_state = world_state
    return loop, world, world_state


class _Words(LLMClient):
    """A model without tool calling that answers from a script, and notes the
    agent's current action each time it is asked to decide."""

    def __init__(self, replies, agent):
        super().__init__(SimulationConfig())
        self.replies = list(replies)
        self.agent = agent
        self.current_when_asked = []

    async def call_llm(self, prompt):
        self.current_when_asked.append(self.agent.current_action)
        return self.replies.pop(0) if self.replies else ""


class _Calls(LLMClient):
    """A backend with tool calling that answers from a script of decisions."""

    def __init__(self, replies):
        super().__init__(SimulationConfig(llm_tool_calling=True))
        self.replies = list(replies)

    async def decide(self, prompt, tools=None):
        return self.replies.pop(0) if self.replies else Decision("", [])


def _sentences(count):
    """`count` short sentences, about 43 characters each."""
    return " ".join(f"Sentence {n} says why this step is taken." for n in range(count))


# --- The reason ----------------------------------------------------------------------


def test_a_reason_that_fits_is_kept_whole():
    words = _sentences(40)

    assert len(words) > 200
    assert reason_from(words) == words


def test_a_long_reason_ends_at_a_sentence_with_an_ellipsis():
    words = _sentences(60)
    assert len(words) > REASON_MAX_CHARS

    kept = reason_from(words)

    assert len(kept) <= REASON_MAX_CHARS
    assert kept.endswith("…")
    # Everything before the ellipsis is the start of the reply, to a sentence's end
    said = kept[:-1].rstrip()
    assert words.startswith(said)
    assert said.endswith(".")


def test_a_first_sentence_longer_than_the_limit_is_cut_at_the_end_of_a_word():
    words = " ".join(f"word{n}" for n in range(700))

    kept = reason_from(words)

    assert len(kept) <= REASON_MAX_CHARS
    assert kept.endswith("…")
    said = kept[:-1].rstrip()
    assert words.startswith(said)
    assert words[len(said) : len(said) + 1] == " "


def test_a_reason_at_the_limit_is_kept_whole():
    words = "x" * (REASON_MAX_CHARS - 1) + "."

    assert reason_from(words) == words


def test_a_first_sentence_one_character_over_the_limit_is_cut_at_the_end_of_a_word():
    words = "x" * REASON_MAX_CHARS + "."

    kept = reason_from(words)

    assert kept == "x" * (REASON_MAX_CHARS - 2) + " …"


def test_a_sentence_end_inside_a_closing_quote_counts_as_one():
    # The quoted sentence is the last one that fits: the cut follows its quote
    words = 'He said "yes." ' + "x" * 3000

    assert reason_from(words) == 'He said "yes." …'


def test_a_line_end_is_a_sentence_end_whichever_carriage_return_it_has():
    words = "One.\r\nTwo.\r\n" + "x" * 3000

    assert reason_from(words) == "One.\r\nTwo. …"


# --- Marks a model or its template puts into a reply --------------------------------


def test_the_tags_of_a_thought_element_are_taken_out_and_what_they_hold_is_kept():
    # One model in use opens a thought element, sometimes after a paragraph
    wrapped = "<thought>\nI've moved to [4, 13]. There's water right here.\n</thought>"
    assert reason_from(wrapped) == "I've moved to [4, 13]. There's water right here."
    assert reason_from("First <thought>this</thought> then more words") == (
        "First this then more words"
    )
    assert reason_from("<THOUGHT>thought in capitals</THOUGHT>") == "thought in capitals"
    assert reason_from("<thought>never closed") == "never closed"


def test_what_stands_before_a_thinking_mark_is_thinking_and_the_answer_follows_it():
    # The MiniMax models sometimes think inside the answer and close it with a mark
    reply = "Let me just act first.</mm:think>I'm standing on [10, 4], and my pack is empty."
    assert reason_from(reply) == "I'm standing on [10, 4], and my pack is empty."
    twice = "A first thought.</mm:think>A first answer.</MM:THINK>The last answer."
    assert reason_from(twice) == "The last answer."
    assert reason_from("Only thinking.</mm:think>") == ""


def test_other_mark_up_a_model_writes_stays_as_written():
    words = "I will <action>gather</action> water."

    assert reason_from(words) == words


def test_the_reason_of_a_decision_is_taken_after_the_marks_are_taken_out():
    _, _grid, world_state = _world()
    call = ToolCall(
        name="move", arguments={"toward_agent_id": 2}, raw='{"toward_agent_id": 2}', error=None
    )
    reply = "Plan first.</mm:think><thought>Agent 2 has water.</thought> I will go there."

    actions, _notes = actions_from_calls([call], world_state.agents[0], world_state, reply)

    assert actions[0].reasoning == "Agent 2 has water. I will go there."


def test_a_reply_in_words_gives_whole_sentences_as_its_reason():
    loop, _grid, world_state = _world()
    words = _sentences(40)

    (action,) = loop._parse_agentic_response(
        f"{words}\nGATHER water", world_state.agents[0], world_state
    )

    assert (action.type, action.resource_type) == (ActionType.GATHER, "water")
    assert action.reasoning == words


def test_a_reply_whose_command_is_not_its_last_line_keeps_whole_sentences_too():
    loop, _grid, world_state = _world()
    words = _sentences(40)

    (action,) = loop._parse_agentic_response(
        f"GATHER water\n{words}", world_state.agents[0], world_state
    )

    assert (action.type, action.resource_type) == (ActionType.GATHER, "water")
    assert action.reasoning == f"GATHER water\n{words}"


def test_a_reply_that_ends_with_a_command_gives_the_words_before_it_as_its_reason():
    loop, _grid, world_state = _world()

    (action,) = loop._parse_agentic_response(
        "I am thirsty.\nGATHER water", world_state.agents[0], world_state
    )

    assert action.reasoning == "I am thirsty."


def test_a_reply_that_is_only_a_command_keeps_that_line_as_its_reason():
    loop, _grid, world_state = _world()

    (action,) = loop._parse_agentic_response("GATHER water", world_state.agents[0], world_state)

    assert action.reasoning == "GATHER water"


def test_a_decision_made_by_calls_keeps_the_words_whole():
    _, _grid, world_state = _world()
    words = _sentences(40)
    call = ToolCall(
        name="gather", arguments={"resource": "water"}, raw='{"resource": "water"}', error=None
    )

    actions, notes = actions_from_calls([call], world_state.agents[0], world_state, words)

    assert notes == []
    assert actions[0].reasoning == words


def test_the_reasoning_event_carries_whole_sentences():
    loop, world, world_state = _world()
    agent = world_state.agents[0]
    words = _sentences(60)
    loop.llm_client = _Words([f"{words}\nGATHER water"], agent)

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    steps = [event for event in loop.bus.get_log() if event.type == BusEventType.REASONING_STEP]
    assert len(steps) == 1
    shown = steps[0].data["response"]
    assert len(shown) > 500
    assert shown.endswith("…")
    # The reply as written, with its command line; the reason drops that line
    assert shown == reason_from(f"{words}\nGATHER water")


# --- The current action -------------------------------------------------------------


def test_the_current_action_is_the_one_just_taken():
    loop, world, world_state = _world(steps=2)
    agent = world_state.agents[0]
    backend = _Words(["I am thirsty.\nGATHER water", "Now for a shelter.\nBUILD shelter"], agent)
    loop.llm_client = backend

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    asked = backend.current_when_asked
    assert len(asked) == 2
    # Asked for its second step, the agent's current action is already the first
    assert (asked[1].type, asked[1].resource_type) == (ActionType.GATHER, "water")
    assert (agent.current_action.type, agent.current_action.structure_type) == (
        ActionType.BUILD,
        "shelter",
    )


def test_the_current_action_is_on_show_before_the_action_is_carried_out(monkeypatch):
    # A composition or an invention waits on a judge, which may be slow
    loop, world, world_state = _world()
    agent = world_state.agents[0]
    call = ToolCall(
        name="gather", arguments={"resource": "water"}, raw='{"resource": "water"}', error=None
    )
    loop.llm_client = _Calls([Decision("", [call])])
    seen = {}
    carry_out = loop._execute_action

    async def noting(a, action, w, ws):
        seen["when it starts"] = a.current_action
        return await carry_out(a, action, w, ws)

    monkeypatch.setattr(loop, "_execute_action", noting)

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    assert (seen["when it starts"].type, seen["when it starts"].resource_type) == (
        ActionType.GATHER,
        "water",
    )


def test_an_action_that_could_not_be_carried_out_is_the_current_action_and_says_why():
    loop, world, world_state = _world()
    agent = world_state.agents[0]
    unreadable = ToolCall(
        name="move", arguments=None, raw="{not json", error="its arguments were not valid JSON"
    )
    loop.llm_client = _Calls([Decision("", [unreadable])])

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    assert agent.current_action.type == ActionType.WAIT
    assert agent.current_action.problem


def test_the_memory_of_a_step_stays_short_however_long_the_reason():
    loop, world, world_state = _world()
    agent = world_state.agents[0]
    loop.llm_client = _Words([f"{_sentences(60)}\nGATHER water"], agent)

    asyncio.run(loop.run_turn(agent, [], world, world_state))

    (entry,) = [memory for memory in agent.memories if memory.summary.startswith("Step 0: ")]
    assert len(entry.summary) <= len("Step 0: ") + 100


def test_a_long_reason_survives_a_save_and_a_load(tmp_path):
    _, _grid, world_state = _world()
    agent = world_state.agents[0]
    reason = _sentences(40)
    agent.current_action = Action(type=ActionType.GATHER, resource_type="water", reasoning=reason)

    save_state(world_state, tmp_path)

    assert load_state(tmp_path).agents[agent.id].current_action.reasoning == reason


def test_why_an_action_was_not_carried_out_is_saved_with_it(tmp_path):
    _, _grid, world_state = _world()
    stuck = Action(type=ActionType.WAIT, problem="There is no Agent 99.")
    world_state.agents[0].current_action = stuck

    save_state(world_state, tmp_path)

    assert load_state(tmp_path).agents[0].current_action.problem == "There is no Agent 99."

    # A recording made before the reason was saved loads with none
    saved_path = tmp_path / "world_state.json"
    saved = json.loads(saved_path.read_text())
    saved["agents"]["0"]["current_action"].pop("problem")
    saved_path.write_text(json.dumps(saved))
    assert load_state(tmp_path).agents[0].current_action.problem is None


# --- The API ------------------------------------------------------------------------


def test_the_api_carries_every_field_of_an_action():
    assert set(Action.__dataclass_fields__) <= set(ActionSchema.model_fields)


def test_the_api_carries_what_is_needed_to_say_what_was_done():
    vote = action_to_schema(
        Action(type=ActionType.ACCEPT_RULE, rule_id=0, reasoning="We should share.")
    )
    assert (vote.type, vote.rule_id, vote.reasoning) == ("accept_rule", 0, "We should share.")

    stuck = action_to_schema(Action(type=ActionType.WAIT, problem="There is no Agent 99."))
    assert stuck.problem == "There is no Agent 99."

    combined = action_to_schema(
        Action(type=ActionType.COMPOSE, compose_targets=["shelter", "storage"])
    )
    assert combined.compose_targets == ["shelter", "storage"]

    marker = action_to_schema(
        Action(type=ActionType.BUILD, structure_type="marker", marker_message="Water to the north")
    )
    assert marker.marker_message == "Water to the north"

    idea = action_to_schema(
        Action(type=ActionType.PROPOSE_INNOVATION, innovation_description="A rain catcher")
    )
    assert idea.innovation_description == "A rain catcher"

    plan = action_to_schema(Action(type=ActionType.UPDATE_PLAN, plan_steps=["gather", "build"]))
    assert plan.plan_steps == ["gather", "build"]

    rule = action_to_schema(Action(type=ActionType.PROPOSE_RULE, rule_text="Share water"))
    assert rule.rule_text == "Share water"
