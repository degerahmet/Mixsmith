"""The execution state machine: which state may follow which.

The orchestrator moves an execution through these states and nothing else may change
them. A transition that is not listed raises ``InvalidTransitionError``, so a bug cannot
skip validation or approval silently.

    PENDING → ANALYZING → CLASSIFYING → ROUTING → PLANNING → VALIDATING
        → AWAITING_APPROVAL → VALIDATING (approved: checked again) → EXECUTING
        → EXECUTING → EVALUATING → COMPLETED | REFINING → PLANNING ...

Escalation goes back to ROUTING (from PLANNING, VALIDATING, or EVALUATING). Any active
state may end in FAILED or CANCELLED. If a refinement cannot be planned after a plan was
applied, the execution completes with the applied changes and a warning instead of failing.
"""

from app.agents.schemas import TERMINAL_STATES, ExecutionState

S = ExecutionState

_END = {S.FAILED, S.CANCELLED}

TRANSITIONS: dict[ExecutionState, frozenset[ExecutionState]] = {
    S.PENDING: frozenset({S.ANALYZING, *_END}),
    S.ANALYZING: frozenset({S.CLASSIFYING, *_END}),
    S.CLASSIFYING: frozenset({S.ROUTING, S.COMPLETED, *_END}),
    # ROUTING and PLANNING may complete only during a refinement whose new plan could not be
    # made: the changes already applied (and evaluated) stand, reported with a warning.
    S.ROUTING: frozenset({S.PLANNING, S.COMPLETED, *_END}),
    S.PLANNING: frozenset({S.VALIDATING, S.ROUTING, S.PLANNING, S.COMPLETED, *_END}),
    S.VALIDATING: frozenset(
        {S.AWAITING_APPROVAL, S.EXECUTING, S.PLANNING, S.ROUTING, S.COMPLETED, *_END}
    ),
    S.AWAITING_APPROVAL: frozenset({S.VALIDATING, *_END}),
    S.EXECUTING: frozenset({S.EVALUATING, S.COMPLETED, *_END}),
    S.EVALUATING: frozenset({S.COMPLETED, S.REFINING, S.ROUTING, *_END}),
    S.REFINING: frozenset({S.PLANNING, *_END}),
    S.COMPLETED: frozenset(),
    S.FAILED: frozenset(),
    S.CANCELLED: frozenset(),
}


class InvalidTransitionError(Exception):
    def __init__(self, current: ExecutionState, target: ExecutionState) -> None:
        super().__init__(f"An execution cannot go from {current.value} to {target.value}")
        self.current = current
        self.target = target


def can_transition(current: ExecutionState, target: ExecutionState) -> bool:
    return target in TRANSITIONS[current]


def check_transition(current: ExecutionState, target: ExecutionState) -> None:
    if not can_transition(current, target):
        raise InvalidTransitionError(current, target)


def is_terminal(state: ExecutionState) -> bool:
    return state in TERMINAL_STATES
