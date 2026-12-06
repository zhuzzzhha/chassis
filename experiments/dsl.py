from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

Identifier = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*$")]
Nonnegative = Annotated[float, Field(ge=0, allow_inf_nan=False)]
Interval = tuple[Nonnegative, Nonnegative]
ActorType = Literal["car", "truck", "bus", "van", "pedestrian", "pedestrian_child", "cyclist"]
Maneuver = Literal[
    "cross_road",
    "wait",
    "lane_change",
    "cut_in",
    "brake",
    "stop",
    "follow",
    "enter_intersection",
    "turn_left",
    "turn_right",
    "depart",
    "drive",
    "overtake",
]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Placement(StrictModel):
    anchor: Literal[
        "crosswalk",
        "road",
        "roadside",
        "bus_stop",
        "actor",
        "ego_lane",
        "intersection",
        "oncoming_lane",
    ]
    relation: Literal[
        "nearest_on_ego_path",
        "at_edge",
        "ahead_of_ego",
        "behind",
        "merge_from_adjacent",
        "from_right_approach",
        "from_left_approach",
        "oncoming_approach",
        "from_oncoming_lane",
        "before_on_ego_path",
        "nearest_to_intersection",
    ]
    reference_actor: Identifier | None = None
    side: Literal["left", "right"] | None = None


class Trigger(StrictModel):
    type: Literal[
        "ego_aligned_with_actor",
        "after_actor_departure",
        "ttc_to_ego",
        "ego_approaches_actor",
        "distance_to_ego_m",
    ]
    reference_actor: Identifier | None = None
    value: Interval | None = None


class Actor(StrictModel):
    id: Identifier
    type: ActorType
    role: Literal["occluder"] | None = None
    state: Literal["parked", "stopped"] | None = None
    maneuver: Maneuver | None = None
    speed_mps: Interval | None = None
    placement: Placement | None = None
    trigger: Trigger | None = None


class Environment(StrictModel):
    crosswalk_control: Literal["uncontrolled", "controlled"] | None = None
    junction: Literal["uncontrolled", "controlled"] | None = None


class Assumption(StrictModel):
    field: str
    reason: Annotated[str, Field(min_length=1)]


class Scenario(StrictModel):
    operation: Literal["add"]
    actors: Annotated[list[Actor], Field(min_length=1)]
    environment: Environment | None = None
    assumptions: list[Assumption]
    provenance: dict[str, Annotated[str, Field(min_length=1)]]


def attributes(scenario):
    def flatten(prefix, fields):
        for key, value in fields.items():
            path = f"{prefix}.{key}"
            if isinstance(value, dict):
                yield from flatten(path, value)
            else:
                yield path, value

    for actor in scenario.get("actors", []):
        yield from flatten(
            f"actors.{actor['id']}", {key: value for key, value in actor.items() if key != "id"}
        )
    yield from flatten("environment", scenario.get("environment", {}))


def validate(raw, text):
    try:
        scenario = Scenario.model_validate_json(raw)
    except ValidationError as error:
        return None, {
            "schema": [
                f"{'.'.join(map(str, item['loc']))}: {item['msg']}" for item in error.errors()
            ]
        }

    errors = {"references": [], "ranges": [], "triggers": [], "traceability": []}
    actors = {actor.id: actor for actor in scenario.actors}
    if len(actors) != len(scenario.actors) or "ego" in actors:
        errors["references"].append("Actor IDs must be unique and cannot use reserved ID ego.")
    if not any(actor.maneuver or actor.state for actor in scenario.actors):
        errors["triggers"].append("At least one actor must have a maneuver or state.")
    for actor in scenario.actors:
        placement, trigger = actor.placement, actor.trigger
        for field in (placement, trigger):
            if field and field.reference_actor is not None:
                reference = field.reference_actor
                if reference == actor.id or reference not in actors.keys() | {"ego"}:
                    errors["references"].append(f"{actor.id}: invalid reference {reference}.")
        if placement and (placement.anchor == "actor") != bool(placement.reference_actor):
            errors["references"].append(f"{actor.id}: actor anchor requires reference_actor.")
        if trigger:
            numeric = trigger.type in {"ttc_to_ego", "distance_to_ego_m"}
            if numeric != bool(trigger.value) or numeric == bool(trigger.reference_actor):
                errors["triggers"].append(
                    f"{actor.id}: supply value or reference for trigger type."
                )
            if trigger.type == "after_actor_departure":
                target = actors.get(trigger.reference_actor)
                if target is None or target.maneuver != "depart":
                    errors["triggers"].append(f"{actor.id}: referenced actor must depart.")
        for name, interval in (
            ("speed_mps", actor.speed_mps),
            ("trigger.value", trigger.value if trigger else None),
        ):
            if interval and interval[0] > interval[1]:
                errors["ranges"].append(f"{actor.id}.{name}: endpoints must be ordered.")
        if actor.speed_mps:
            limit = (
                15 if actor.type.startswith("pedestrian") else 30 if actor.type == "cyclist" else 85
            )
            if actor.speed_mps[1] > limit:
                errors["ranges"].append(f"{actor.id}.speed_mps: maximum is {limit} m/s.")
            if actor.state in {"parked", "stopped"} and actor.speed_mps[0] > 0:
                errors["ranges"].append(f"{actor.id}: stationary actor cannot have positive speed.")

    result = scenario.model_dump(mode="json", exclude_none=True)
    paths = dict(attributes(result)).keys()
    assumed = [item.field for item in scenario.assumptions]
    sourced = scenario.provenance.keys()
    for path in sorted(paths - (sourced | set(assumed))):
        errors["traceability"].append(f"{path}: missing provenance or assumption.")
    for path in sorted((sourced | set(assumed)) - paths):
        errors["traceability"].append(f"{path}: field does not exist.")
    if sourced & set(assumed) or len(assumed) != len(set(assumed)):
        errors["traceability"].append("Each field must have a single attribution.")
    for path, snippet in scenario.provenance.items():
        if not snippet.strip() or snippet not in text:
            errors["traceability"].append(f"{path}: provenance must quote original text verbatim.")
    return result, {check: issues for check, issues in errors.items() if issues}
