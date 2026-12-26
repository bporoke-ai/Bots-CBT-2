"""Tutorial navigation and the optional on-screen ride skip."""
import json
import math
from pathlib import Path

from tutorial import normalize
from story_live import return_car_task
from story_route import FIRST_SHOP_ROUTE, valid_position
from story_styling import DESTINATION as STYLING_ENTRANCE, ROUTE as STYLING_ROUTE


with Path(__file__).with_suffix(".json").open(encoding="utf-8") as source:
    TRACKS = json.load(source)
POINTS = {key: tuple(map(tuple, track["points"])) for key, track in TRACKS.items()}

# The server names the intermediate phone checkpoint "Арзамас".
# The car only follows the recorded road as far as the call.
ROUTE_NAMES = {key: track["name"] for key, track in TRACKS.items()}
ROUTE_NAMES.update(
    first_shop="Путь к 24/7", styling="Путь к стайлингу", fuel="Путь к АЗС",
    arzamas="До звонка Славы", mine_road="К шахте до пропуска поездки",
    mine_park="К парковке шахты", home_road="К Славе до пропуска поездки",
    home_park="К парковке у Славы", farewell="Пешком к Славе",
)


def route_progress(path, index, total):
    return dict(path=path, point=min(index + 1, total), total=total, reached=index >= total)


def active_progress(follower, shop, styling):
    if styling.active and styling.index is not None:
        return route_progress("styling", styling.index, len(STYLING_ROUTE))
    if shop.index is not None and not shop.done:
        return route_progress("first_shop", shop.index, len(FIRST_SHOP_ROUTE))
    return follower.progress()


def progress_text(progress):
    if not isinstance(progress, dict):
        return ""
    name = ROUTE_NAMES.get(progress.get("path"))
    point, total = progress.get("point"), progress.get("total")
    if not name or type(point) is not int or type(total) is not int or not 1 <= point <= total:
        return ""
    return f"{name} · точка {point}/{total}"


# Earlier quests use the original markers and first-shop/styling controllers.
# Several task names recur on both sides of the styling center.
TASKS = {
    "вернуться к дяде славе": ("home_road", "home_park", "farewell"),
    "ехать на заправку": ("fuel",),
    "отъехать от заправки": ("pull_out",),
    "купить канистру с бензином": ("canister",),
    "войти в магазин 24/7": ("second_door",),
    "купить ремонтный набор": ("repair",),
    "выйти из магазина 24/7": ("second_exit",),
    "выйти из магазина": ("second_exit",),
    "отправиться в арзамас": ("arzamas",),
    "отправиться к шахте": ("mine_road", "mine_park"),
    "войти в шахту": ("mine_door",),
    "переодеться в рабочую форму": ("locker",),
    "сдайте руду на ленту": ("belt",),
    "сдать руду на пункт": ("belt",),
    "сдайте руду на пункт": ("belt",),
    "уволиться с работы и сдать форму": ("foreman",),
    "выйти из шахты": ("mine_exit",),
}
CANISTER_MODEL = 1650
INDOORS = {"repair", "second_exit", "locker", "ore", "belt", "foreman", "mine_exit"}
GAPS = {"mine_road": "mine_park", "home_road": "home_park"}
# A request to leave a car is allowed only at these recorded parking spots.
PARKING = {"купить канистру с бензином": "pull_out", "войти в шахту": "mine_park",
           "вернуться к дяде славе": "home_park"}


SHARED_TASKS = {"вернуться к дяде славе", "войти в магазин 24/7",
                "выйти из магазина 24/7", "выйти из магазина"}


def join_point(pos, path):
    """Project onto a nearby leg, never cut across bends to the destination."""
    best = (math.inf, 0)
    for i, (a, b) in enumerate(zip(path, path[1:]), 1):
        v = tuple(y - x for x, y in zip(a, b))
        length2 = sum(x*x for x in v)
        ratio = sum((p - x)*d for p, x, d in zip(pos, a, v)) / (length2 or 1)
        projection = tuple(x + min(1, max(0, ratio))*d for x, d in zip(a, v))
        best = min(best, (math.dist(pos, projection), i if ratio >= 0 else i-1))
    return best


def nearby_goal(icons, key):
    """Refine only the end of a leg using a unique current marker."""
    if not isinstance(icons, dict):
        return None
    anchor = POINTS[key][-1]
    matches = []
    for row in icons.values():
        if not isinstance(row, dict) or row.get("type") != 85 or row.get("style") != 0:
            continue
        point = row.get("position")
        if valid_position(point) and math.dist(point, anchor) <= 2:
            height = anchor[2] if TRACKS[key]["mode"] == "vehicle" else point[2]
            matches.append((point[0], point[1], height))
    return matches[0] if len(matches) == 1 else None


def pickup_candidates(rows, key, model):
    """Match the current world object against the recorded stop, not the player."""
    if not isinstance(rows, dict):
        return []
    anchor = POINTS[key][-1]
    matches = []
    for pid, row in rows.items():
        if (type(pid) is not int or pid < 0 or not isinstance(row, dict)
                or row.get("model_id") != model or row.get("spawn_type") != 23):
            continue
        point = tuple(row.get(k) for k in ("x", "y", "z"))
        if valid_position(point) and math.dist(point, anchor) <= 2:
            matches.append((pid, point))
    return matches


class PathFollower:
    def __init__(self):
        self.late_story = False
        self.task = None
        self.station_parking = False
        self.answered_dialog = None
        self.quest("")

    def prepare_station_exit(self):
        # While Slava is on the phone only parking is allowed. The actual
        # purchase task selects the walking route after the conversation.
        self.quest("")
        self.station_parking = True

    def quest(self, text):
        task = normalize(text).replace("'24/7'", "24/7")
        if task == self.task:
            return
        self.task = task
        if task == "подойти к дяде славе":
            self.late_story = False
        elif task in TASKS and task not in SHARED_TASKS:
            self.late_story = True
        keep_exit = task == "купить канистру с бензином" and self.station_parking
        self.station_parking = False
        self.options = ()
        if self.late_story:
            self.options = (("second_return", "mine_return") if return_car_task(task)
                            else TASKS.get(task, ()))
        self.key = None
        self.final_goal = None
        self.canister_object = None
        self.resumed_canister_route = False
        self.resumed_canister_leg = False
        self.index = 0
        self.pending = False
        self.failed = False
        if not keep_exit:
            self.stopped = None
            self.exit_sent = False
        self.job_requested = False
        self.offer = None
        self.requested_at = None
        self.stopping = False

    def hide(self):
        self.offer = None
        if self.requested_at is not None:
            return  # The panel may disappear during the transition.
        if self.task == "переодеться в рабочую форму" and self.job_requested:
            self.quest("")
            self.options = ("ore",)
        elif self.task and not return_car_task(self.task):
            self.quest("")

    def finish_canister_leg(self, api, frozen):
        """The engine may drop the last leg short of the pump: walk it out once."""
        if (self.key != "canister" or not self.pending or self.resumed_canister_leg
                or self.failed or not self.final_goal or frozen is not False
                or not api.is_connected() or api.getbotsyncstate() != "onfoot"
                or api.getbotinterior() != 0 or api.getbottargetposition() is not None
                or not 0.45 < math.dist(api.getbotposition(), self.final_goal) <= 2.5):
            return False
        self.resumed_canister_leg = True
        api.MoveToCoord(*self.final_goal, mode="walk", completion_distance=0.25,
                        stop_on_dialog=False)
        return True

    def empty_dialog(self):
        # A close-only event can stop the engine mid-leg. Reacquire the
        # interrupted station waypoint once, never a new destination.
        if self.key == "canister" and self.pending and not self.resumed_canister_route:
            self.pending = False
            self.resumed_canister_route = True

    def notification(self, data, now):
        """Only use a current, explicitly labelled button from the ordinary UI."""
        self.offer = None
        if (self.requested_at is not None or GAPS.keys().isdisjoint(self.options)
                or not isinstance(data, dict) or set(data) != {"o","t","i","d","s","k","b"}
                or normalize(data["i"]) != "хочешь пропустить поездку?"
                or normalize(data["k"]) != "да"
                or not all(type(data[k]) is int for k in ("o","t","s","b","d"))
                or data["o"] != 1 or not 1 <= data["d"] <= 60 or not 0 <= data["t"] <= 255
                or not 0 <= data["s"] <= 2147483647 or not 0 <= data["b"] <= 255):
            return
        self.offer = (now + min(10, data["d"]), data["t"], data["s"], data["b"])

    def _skip(self, api, pos, now):
        if self.key not in GAPS:
            return None
        if not self.offer or now >= self.offer[0]:
            self.offer = None
            return "route_wait_offer" if self.stopping else None
        _, kind, notification, button = self.offer
        points = POINTS[self.key]
        if (math.dist(pos, points[-1]) > 75 or join_point(pos, points)[0] > 8
                or not api.is_connected()):
            self.offer = None
            return "route_wait_offer" if self.stopping else None
        target = api.getbottargetposition()
        if target is not None:
            if not self.pending or not valid_position(target) or math.dist(target, points[self.index]) > 0.1:
                self.offer = None  # Never cancel a manual or unrelated movement.
                return None
            if not self.stopping:
                self.stopping = True
                # The engine clears the active target and resets velocity.
                if api.StopMoveToCoord(reason="tutorial_ride_skip") is False:
                    self.failed = True
                    return "route_failed"
            if api.getbottargetposition() is not None:
                return "route_stopping"
        self.pending = self.stopping = False
        self.offer = None
        self.requested_at = now
        api.send_notification_response(notification_type=kind, notification_s=notification, button=button)
        return "route_skip_requested"

    def progress(self):
        if not self.key:
            return None
        return route_progress(self.key, self.index, len(POINTS[self.key]))

    def _select(self, pos, vehicle, interior):
        allowed = []
        for key in self.options:
            if (TRACKS[key]["mode"] == "vehicle") != vehicle or (key in INDOORS) != (interior != 0):
                continue
            distance, index = join_point(pos, POINTS[key])
            # A different garage exit can leave the driver at the styling
            # entrance. Only bridge this short outdoor segment on the fuel quest.
            if key == "fuel" and distance > 8:
                approach = (STYLING_ENTRANCE, POINTS[key][0])
                if join_point(pos, approach)[0] <= 3:
                    allowed.append((distance, key, 0))
            elif distance <= (8 if vehicle else 2.5):
                allowed.append((distance, key, index))
        if not allowed:
            return False
        _, self.key, self.index = min(allowed)
        return True

    def _park(self, api, pos, now):
        if self.exit_sent:
            return "route_wait_exit"
        if self.stopped is None or math.dist(pos, self.stopped[1]) > 0.5:
            self.stopped = (now, tuple(pos))
        if now - self.stopped[0] < 1:
            return "route_wait_park"
        self.exit_sent = True
        if not api.setbotvehicle(0):
            self.failed = True
            return "route_failed"
        return "route_wait_exit"

    def tick(self, api, frozen, busy, now, *, icons=None, canister_gps=None):
        """Return None to hand control back to ordinary markers and interactions."""
        if self.failed:
            return "route_failed"
        if self.requested_at is not None and now - self.requested_at >= 15:
            return "route_transfer_timeout"
        waiting = "route_wait_transfer" if self.requested_at is not None else None
        if not (self.options or self.station_parking) or busy or frozen is not False:
            self.stopped = None
            return waiting
        sync = api.getbotsyncstate()
        interior = api.getbotinterior()
        if sync not in ("vehicle", "onfoot") or type(interior) is not int or interior < 0:
            return waiting
        vehicle = sync == "vehicle"
        pos = api.getbotposition()
        if not valid_position(pos):
            return waiting
        parking = "pull_out" if self.station_parking else PARKING.get(self.task)
        if self.requested_at is not None:
            next_key = GAPS[self.key]
            if not vehicle or interior != 0 or math.dist(pos, POINTS[next_key][0]) > 8:
                return "route_wait_transfer"
            self.requested_at = None
            self.key, self.index = next_key, 0
        if (self.offer is not None or self.stopping) and vehicle and interior == 0:
            if self.key is None:
                self._select(pos, vehicle, interior)
            result = self._skip(api, pos, now)
            if result:
                return result
        if api.getbottargetposition() is not None:
            self.stopped = None
            return "route_moving" if self.pending else None
        if vehicle and interior == 0 and parking and math.dist(pos, POINTS[parking][-1]) <= 4:
            return self._park(api, pos, now)
        if self.station_parking:
            return None
        if self.key == "home_park" and not vehicle:
            self.key, self.pending = None, False
            self.final_goal = None
            self.options = ("farewell",)
        if self.key in GAPS:
            # There is no road recorded across the gap. Rejoin only after
            # independent position and driver sync on the far side.
            next_key = GAPS[self.key]
            if vehicle and interior == 0 and math.dist(pos, POINTS[next_key][0]) <= 8:
                self.key, self.index, self.pending = next_key, 0, False
            elif self.index == len(POINTS[self.key]) or not vehicle:
                return "route_wait_offer"
        if self.key is None and not self._select(pos, vehicle, interior):
            return None
        key = self.key
        if (TRACKS[key]["mode"] == "vehicle") != vehicle or (key in INDOORS) != (interior != 0):
            return None
        points = POINTS[key]
        tolerance = 1.8 if vehicle else 0.65
        if self.pending:
            # The live icon can disappear as the car crosses the trigger.
            target = self.final_goal or points[self.index]
            if math.dist(pos, target) > (0.45 if self.final_goal else tolerance):
                self.failed = True
                return "route_failed"
            self.pending = False
            self.index += 1
        while self.index < len(points):
            point = points[self.index]
            if self.index == len(points) - 1 and key in (
                    "fuel", "pull_out", "mine_park", "mine_door", "ore", "belt",
                    "foreman", "home_park", "farewell"):
                self.final_goal = nearby_goal(icons, key) or point
                point = self.final_goal
                tolerance = 0.45
            if math.dist(pos, point) > tolerance:
                break
            self.index += 1
        # The quest GPS is present before the object streams in. Use its
        # centre, not the footprint beyond the pump where the player stopped.
        if key == "canister" and self.index >= len(points) - 1:
            if self.canister_object is None:
                matches = pickup_candidates(api.getallpickups(), key, CANISTER_MODEL)
                if len(matches) == 1:
                    _, self.canister_object = matches[0]
            target = self.canister_object or canister_gps or nearby_goal(icons, key)
            if target and (self.final_goal != target or self.index < len(points)):
                self.final_goal = target
                point = self.final_goal
                self.index = len(points) if math.dist(pos, point) <= 0.25 else len(points) - 1
        if self.index == len(points):
            if key == "fuel":
                return "route_wait_fuel_task"
            if key in ("pull_out", "arzamas"):
                return "route_wait_slava_call"
            return "route_wait_offer" if key in GAPS else None
        if math.dist(pos, point) > (36 if vehicle else 8) or abs(pos[2] - point[2]) > 4:
            return "route_wait_nearby"
        self.pending = True
        radius = 0.25 if self.final_goal else (1.2 if vehicle else 0.4)
        api.MoveToCoord(*point, mode=TRACKS[key]["mode"], completion_distance=radius, stop_on_dialog=True)
        return "route_dispatched"
