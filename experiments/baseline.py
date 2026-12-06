import re
from collections import Counter
from functools import lru_cache

from pymorphy3 import MorphAnalyzer

ACTORS = {
    "пешеход": "pedestrian",
    "человек": "pedestrian",
    "женщина": "pedestrian",
    "мужчина": "pedestrian",
    "ребёнок": "pedestrian_child",
    "велосипедист": "cyclist",
    "автомобиль": "car",
    "машина": "car",
    "легковушка": "car",
    "лидер": "car",
    "грузовик": "truck",
    "фура": "truck",
    "автобус": "bus",
    "фургон": "van",
}
ACTIONS = {
    "перестраиваться": "lane_change",
    "перестроиться": "lane_change",
    "встроиться": "lane_change",
    "подрезать": "cut_in",
    "тормозить": "brake",
    "затормозить": "brake",
    "останавливаться": "stop",
    "остановиться": "stop",
    "следовать": "follow",
    "переходить": "cross_road",
    "перейти": "cross_road",
    "пересекать": "cross_road",
    "выбегать": "cross_road",
    "выбежать": "cross_road",
    "выходить": "cross_road",
    "ждать": "wait",
    "ожидать": "wait",
    "отъехать": "depart",
    "обгонять": "overtake",
    "поворачивать": "turn",
    "повернуть": "turn",
    "выезжать": "enter_intersection",
    "появляться": "cross_road",
    "бежать": "cross_road",
    "идти": "cross_road",
}
OUTSIDE = re.compile(
    r"автомагистрал\w*|магистрал\w*|шоссе|парковк\w*|погод\w*|туман\w*|снегопад\w*|"
    r"встречн\w*.*обгон|обгон\w*.*встречн\w*",
    re.IGNORECASE,
)
SMALL_NUMBERS = {
    "один": 1,
    "два": 2,
    "три": 3,
    "четыре": 4,
    "пять": 5,
    "шесть": 6,
    "семь": 7,
    "восемь": 8,
    "девять": 9,
    "десять": 10,
}
TOKEN = re.compile(r"[а-яёa-z]+", re.IGNORECASE)
NUMBER = r"\d+(?:[,.]\d+)?|\b(?:" + "|".join(SMALL_NUMBERS) + r")\b"
RANGE = rf"({NUMBER})(?:\s*[-–—]\s*({NUMBER}))?"
SPEED = re.compile(rf"{RANGE}\s*(м/с|км/ч|метр\w* в секунд\w*)", re.IGNORECASE)
TTC = re.compile(rf"\bttc\b[^\d;.]*?{RANGE}", re.IGNORECASE)
SPOKEN_TTC = re.compile(rf"времен\w* до сближени\w*[^\d;.]*?{RANGE}", re.IGNORECASE)
DISTANCE = re.compile(rf"расстояни\w* до эго[^\d;.]*?{RANGE}\s*м\b", re.IGNORECASE)


@lru_cache(maxsize=1)
def analyzer():
    return MorphAnalyzer()


@lru_cache(maxsize=8192)
def lemma(token):
    parses = analyzer().parse(token.lower())
    return next(
        (
            parse.normal_form
            for parse in parses
            if parse.normal_form in ACTORS.keys() | ACTIONS.keys()
        ),
        parses[0].normal_form,
    )


def tokens(text):
    return [(lemma(match[0]), match) for match in TOKEN.finditer(text)]


def scope(text):
    if match := OUTSIDE.search(text):
        return "unsupported_scenario", f"Условие вне покрытия DSL v0.1: {match[0]}"
    if re.search(r"\bодновременно\b", text, re.IGNORECASE):
        return "unsupported_scenario", "В DSL v0.1 нет общего триггера одновременности."
    return None


def interval(match, factor=1):
    values = []
    for value in (match[1], match[2] or match[1]):
        if value.lower() in SMALL_NUMBERS:
            values.append(SMALL_NUMBERS[value.lower()] * factor)
        else:
            values.append(float(value.replace(",", ".")) * factor)
    return values


def predict(text):
    words = tokens(text)
    mentions = [(word, match) for word, match in words if word in ACTORS]
    if not mentions:
        return None, "needs_clarification", "Укажите участника сценария."
    result = {"operation": "add", "actors": [], "assumptions": [], "provenance": {}}
    counts = Counter()

    def assign(actor, field, value, snippet=None):
        target = actor
        parts = field.split(".")
        for part in parts[:-1]:
            target = target.setdefault(part, {})
        target[parts[-1]] = value
        path = f"actors.{actor['id']}.{field}"
        if snippet:
            result["provenance"][path] = snippet
        else:
            result["assumptions"].append(
                {"field": path, "reason": "Типовое размещение по манёвру."}
            )

    for index, (word, mention) in enumerate(mentions):
        actor_type = ACTORS[word]
        end = mentions[index + 1][1].start() if index + 1 < len(mentions) else len(text)
        clause = text[mention.end() : end]
        prefix = text[: mention.start()] if index == 0 else ""
        context = prefix + mention[0] + clause
        actions = [
            (ACTIONS[token], match[0]) for token, match in tokens(clause) if token in ACTIONS
        ]
        if counts[actor_type] and not actions and mention[0].lower() != word:
            continue
        maneuver, evidence = actions[0] if actions else (None, None)
        if maneuver == "turn":
            direction = re.search(r"налево|направо", clause, re.IGNORECASE)
            maneuver = (
                ("turn_left" if direction[0].lower() == "налево" else "turn_right")
                if direction
                else None
            )
            if direction:
                evidence = clause[clause.index(evidence) : direction.end()]

        counts[actor_type] += 1
        actor = {"id": f"{actor_type}_{counts[actor_type]}"}
        result["actors"].append(actor)
        assign(actor, "type", actor_type, mention[0])
        if maneuver:
            assign(actor, "maneuver", maneuver, evidence)
        if speed := SPEED.search(clause):
            assign(
                actor, "speed_mps", interval(speed, 1 / 3.6 if speed[3] == "км/ч" else 1), speed[0]
            )
        if actor_type not in {"pedestrian", "pedestrian_child", "cyclist"}:
            nearby = text[max(0, mention.start() - 24) : end]
            if parked := re.search(r"припаркован\w*", nearby, re.IGNORECASE):
                assign(actor, "state", "parked", parked[0])
                assign(actor, "role", "occluder", parked[0])
        crossing = re.search(r"переход\w*\b|зебр\w*", context, re.IGNORECASE)
        outside_crosswalk = re.search(r"вне переход\w*", context, re.IGNORECASE)
        if crossing and not outside_crosswalk and maneuver in {"cross_road", "wait"}:
            assign(actor, "placement.anchor", "crosswalk", crossing[0])
            edge = re.search(r"кра\w*\b", context, re.IGNORECASE)
            nearest = re.search(r"ближайш\w*", context, re.IGNORECASE)
            assign(
                actor,
                "placement.relation",
                "at_edge" if edge else "nearest_on_ego_path",
                edge[0] if edge else nearest[0] if nearest else None,
            )
        if "placement" not in actor:
            placements = {
                "cross_road": ("road", "ahead_of_ego"),
                "lane_change": ("ego_lane", "merge_from_adjacent"),
                "cut_in": ("ego_lane", "merge_from_adjacent"),
                "brake": ("ego_lane", "ahead_of_ego"),
                "stop": ("ego_lane", "ahead_of_ego"),
                "enter_intersection": ("intersection", "from_right_approach"),
                "turn_left": ("intersection", "oncoming_approach"),
                "turn_right": ("intersection", "ahead_of_ego"),
            }
            if maneuver in placements:
                anchor, relation = placements[maneuver]
                assign(actor, "placement.anchor", anchor)
                assign(actor, "placement.relation", relation)
        side = re.search(r"\b(слева|справа|лев\w*|прав\w*)\b", context, re.IGNORECASE)
        if "placement" in actor and side and maneuver not in {"turn_left", "turn_right"}:
            assign(
                actor,
                "placement.side",
                "left" if "лев" in side[0].lower() else "right",
                side[0],
            )
        for expression, kind in (
            (TTC, "ttc_to_ego"),
            (SPOKEN_TTC, "ttc_to_ego"),
            (DISTANCE, "distance_to_ego_m"),
        ):
            if trigger := expression.search(clause):
                assign(actor, "trigger.type", kind, trigger[0])
                assign(actor, "trigger.value", interval(trigger), trigger[0])

    uncontrolled = re.search(
        r"нерегулируем\w*\s+(перекр[ёе]ст\w*|пешеходн\w* переход\w*)", text, re.IGNORECASE
    )
    if uncontrolled:
        field = "junction" if uncontrolled[1].lower().startswith("перекр") else "crosswalk_control"
        result["environment"] = {field: "uncontrolled"}
        result["provenance"][f"environment.{field}"] = uncontrolled[0]

    occluders = [actor for actor in result["actors"] if actor.get("role") == "occluder"]
    hidden = re.search(r"из[- ]за", text, re.IGNORECASE)
    if hidden and len(occluders) == 1:
        for actor in result["actors"]:
            if actor["type"].startswith("pedestrian"):
                path = f"actors.{actor['id']}.placement."
                actor.pop("placement", None)
                result["assumptions"] = [
                    item for item in result["assumptions"] if not item["field"].startswith(path)
                ]
                result["provenance"] = {
                    key: value
                    for key, value in result["provenance"].items()
                    if not key.startswith(path)
                }
                assign(actor, "placement.anchor", "actor", hidden[0])
                assign(actor, "placement.relation", "behind", hidden[0])
                assign(actor, "placement.reference_actor", occluders[0]["id"], hidden[0])
    if not any(actor.get("maneuver") for actor in result["actors"]):
        return None, "needs_clarification", "Укажите манёвр участника."
    return result, "generated", None
