"""Quest-scoped decisions and observations for the authorized tutorial test."""
import math
import re
import time

from story_dialogs import CANISTER_PRICE, choose
from story_finish import Finish
from story_live import norm
from story_paths import CANISTER_MODEL, POINTS, nearby_goal, pickup_candidates
from story_route import valid_position
from tutorial import KIOSK_HINT_INTERFACE


CANISTER = "купить канистру с бензином"
CANISTER_RADIUS = 0.5  # Local engine's default pickup radius.
CANISTER_WINDOW_RADIUS = 1.5  # The dialog can interrupt the last walking leg.
CANISTER_SETTLE = 0.25
CANISTER_WAIT = 12
CANISTER_WALK_LIMIT = 45
CANISTER_FAILURES = {
    "canister_gps_timeout": "После задания не появилась однозначная метка канистры на АЗС",
    "canister_walk_timeout": "GPS получен, но подход к канистре не завершён",
    "canister_pickup_timeout": "Не удалось подойти к единственной канистре у колонки",
    "canister_dialog_timeout": "После запроса к пикапу окно покупки не появилось",
    "canister_dialog_blocked": "Окно появилось, но условия покупки не подтверждены",
    "canister_purchase_timeout": "После ответа «Да» задание на магазин не пришло, покупка не подтверждена",
    "canister_response_failed": "Не удалось ответить на окно покупки канистры",
}
REPAIR = "купить ремонтный набор"
UNIFORM = "переодеться в рабочую форму"
BELT = ("сдайте руду на ленту", "сдайте руду на пункт", "сдать руду на пункт")
FUEL = "заправить автомобиль"
# Task, interior and model must all match the current nearby world object.
PICKUPS = {
    "canister": (CANISTER, 0, CANISTER_MODEL),
    "second_door": ("войти в магазин 24/7", 0, 19132),
    "second_exit": ("выйти из магазина 24/7", 1, 19132),
    "locker": (UNIFORM, 1, 1275),
    "foreman": ("уволиться с работы и сдать форму", 1, 1275),
    "mine_exit": ("выйти из шахты", 1, 1318),
}


def near(pos, target, distance):
    return valid_position(pos) and math.dist(pos, target) <= distance


def cashier(api):
    """Only respond to the sign at the tutorial cashier, never arbitrary chat."""
    pos = api.getbotposition()
    if not near(pos, POINTS["repair"][1], 2):
        return False
    labels = api.getall3dtextlabels()
    if not isinstance(labels, dict):
        return False
    for label in labels.values():
        if not isinstance(label, dict) or norm(label.get("text")) != "список товаров введите /buy":
            continue
        point = tuple(label.get(k) for k in ("x", "y", "z"))
        if near(point, pos, 2.5) and near(point, POINTS["repair"][1], 1.5):
            return True
    return False


class TutorialWork:
    def __init__(self):
        self.task = ""
        self.open_requested = False
        self.pickup_point = None
        self.canister_contact = None
        self.canister_deadline = None
        self.canister_gps = None
        self.canister_window = None
        self.navigation_deadline = None
        self.station_call_complete = False
        self.dialog = None
        self.report = {}
        self.hint_due = None
        self.hint_attempted = False
        self.waiting = None
        self.finish = Finish()
        self.fuel_offer = None
        self.fuel_sent = False

    def quest(self, text, *, station_call_complete=False):
        task = norm(text).replace("'", "").replace('"', "").replace("«", "").replace("»", "")
        if task == "выйти из магазина":
            task = "выйти из магазина 24/7"
        if task == self.task:
            return
        if task == "отъехать от заправки" and self.task == FUEL:
            self.report["fuel_next_task"] = True
        if (task == "войти в магазин 24/7" and self.task == CANISTER
                and self.report.get("fuel_canister_requested")):
            self.report["canister_next_task"] = True
        if task in ("выйти из магазина 24/7", "выйти из магазина") and self.task == REPAIR:
            self.report["repair_next_task"] = True
        if task in BELT and self.task == UNIFORM:
            self.report["ore_task_seen"] = True
        if task == CANISTER:
            for field in ("canister_gps_seen", "canister_candidates", "canister_distance_cm",
                          "canister_pickup_sent", "canister_dialog_seen", "canister_price",
                          "canister_balance_before", "fuel_canister_requested", "canister_next_task"):
                self.report.pop(field, None)
        self.task = task
        self.finish.quest(task)
        self.fuel_offer = None
        self.open_requested = False
        self.pickup_point = None
        self.canister_contact = None
        self.canister_deadline = None
        self.canister_gps = None
        self.canister_window = None
        self.navigation_deadline = None
        self.station_call_complete = task == CANISTER and station_call_complete
        self.dialog = None
        self.hint_due = None
        self.hint_attempted = False
        self.waiting = None

    def shown(self, dialog_id, style, title, info, button1, button2, *, api=None):
        self.dialog = dict(dialog_id=dialog_id, dialog_style=style, dialog_title=title,
                           dialog_info=info, dialog_button1=button1, dialog_button2=button2)
        self.canister_window = None
        if self.task == CANISTER and self.station_call_complete:
            # A fresh proximity dialog can arrive *before* the stationary
            # pickup fallback. Never authorize a window first seen far away.
            point = self.pickup_point or self.canister_gps
            if api is not None and self.canister_deadline is None:
                self.canister_deadline = time.monotonic() + CANISTER_WAIT
            if point and choose(CANISTER, self.dialog):
                if api is not None:
                    pos = api.getbotposition()
                    if (api.getbotsyncstate() != "onfoot" or api.getbotinterior() != 0
                            or not near(pos, point, CANISTER_WINDOW_RADIUS)):
                        return
                    self.report["canister_distance_cm"] = round(math.dist(pos, point) * 100)
                elif not self.pickup_point:
                    return
                self.canister_window = point
                self.report.update(canister_dialog_seen=True, canister_price=CANISTER_PRICE)
        self.finish.shown(self.dialog)

    def fresh(self, dialog):
        return (self.dialog is not None and isinstance(dialog, dict)
                and all(dialog.get(k) == v for k, v in self.dialog.items()))

    def canister_route_state(self, icons, now):
        if self.task != CANISTER:
            return None
        if not self.station_call_complete:
            return "story_missing_station_call"
        if self.report.get("fuel_canister_requested"):
            return "canister_wait_purchase"
        if self.canister_gps is None:
            self.canister_gps = nearby_goal(icons, "canister")
            if self.canister_gps is None:
                if self.navigation_deadline is None:
                    self.navigation_deadline = now + CANISTER_WAIT
                return "canister_wait_gps"
            self.navigation_deadline = now + CANISTER_WALK_LIMIT
            self.report["canister_gps_seen"] = True
        return None

    def canister_requested(self, balance, now):
        self.report["fuel_canister_requested"] = True
        if type(balance) is int and balance >= 0:
            self.report["canister_balance_before"] = balance
        self.canister_deadline = now + CANISTER_WAIT

    def canister_target_found(self, now):
        # The route locks onto the live object once. Even a late spawn needs
        # time to finish the short walk and confirm a stopped position.
        if self.task == CANISTER and self.pickup_point is None:
            self.canister_deadline = now + CANISTER_WAIT

    def canister_timeout(self, now):
        if self.task != CANISTER:
            return None
        if self.canister_deadline is None:
            if self.navigation_deadline is not None and now >= self.navigation_deadline:
                return "canister_walk_timeout" if self.canister_gps else "canister_gps_timeout"
            return None
        if now < self.canister_deadline:
            return None
        if self.report.get("fuel_canister_requested"):
            return "canister_purchase_timeout"
        if self.dialog is not None:
            return "canister_dialog_blocked"
        if self.pickup_point is None:
            return "canister_pickup_timeout"
        return "canister_dialog_timeout"

    def pickup_tick(self, api, key, frozen, *, now=None):
        if key not in PICKUPS or self.dialog is not None or self.hint_due is not None or self.waiting:
            return None
        task, interior, model = PICKUPS[key]
        if (self.task != task or frozen is not False or api.getbotinterior() != interior
                or api.getbotsyncstate() != "onfoot" or api.getbottargetposition() is not None
                or not api.is_connected()):
            self.canister_contact = None
            return None
        if task == CANISTER:
            if not self.station_call_complete:
                return "story_missing_station_call"
            now = time.monotonic() if now is None else now
            if self.canister_deadline is None:
                self.canister_deadline = now + CANISTER_WAIT
            if timeout := self.canister_timeout(now):
                return timeout
        if self.pickup_point is not None:
            return "story_pickup_sent"
        pos = api.getbotposition()
        if not near(pos, POINTS[key][-1], 2):
            return None
        matches = pickup_candidates(api.getallpickups(), key, model)
        if task == CANISTER:
            self.report["canister_candidates"] = len(matches)
            if len(matches) != 1:
                self.canister_contact = None
                self.report.pop("canister_distance_cm", None)
                return "story_wait_pickup"
            pid, point = matches[0]
            distance = math.dist(pos, point)
            self.report["canister_distance_cm"] = round(distance * 100)
            if distance > CANISTER_RADIUS:
                self.canister_contact = None
                return "canister_wait_contact"
            # Confirm a stopped position and re-read the same live object on a
            # later tick. A queued movement or a stream replacement is not contact.
            if self.canister_contact is None or self.canister_contact[:2] != (pid, point):
                self.canister_contact = (pid, point, now)
            if now - self.canister_contact[2] < CANISTER_SETTLE:
                return "canister_wait_contact"
        else:
            matches = [(pid, p) for pid, p in matches if near(pos, p, 1.5)]
            if len(matches) != 1:
                return "story_wait_pickup"
            pid, point = matches[0]
        if api.SendPickup(pid) is False:
            return "route_failed"
        self.pickup_point = point
        if task == CANISTER:
            self.report["canister_pickup_sent"] = True
            self.canister_deadline = now + CANISTER_WAIT
        return "story_pickup_sent"

    def request_menu(self, api, frozen):
        if (self.task != REPAIR or self.open_requested or self.dialog is not None or frozen is not False
                or api.getbotinterior() != 1 or api.getbotsyncstate() != "onfoot"
                or api.getbottargetposition() is not None or not api.is_connected() or not cashier(api)):
            return False
        self.open_requested = True
        api.sendchat("/buy")
        return True

    def dialog_action(self, api, task, dialog, answered, context):
        # A panel can close before the pending pickup or shift dialog arrives.
        if not task and (norm(context) in BELT or (norm(context) == CANISTER and self.canister_window)):
            task = context
        # A newly displayed second-store menu can be identical to the first.
        fresh_menu = norm(task) == REPAIR and self.open_requested and self.fresh(dialog)
        action = choose(task, dialog, answered=None if fresh_menu else answered)
        if not action or action.kind == "shop_medkit":
            return action
        if not self.fresh(dialog) or api.getbotsyncstate() != "onfoot":
            return None
        pos = api.getbotposition()
        interior = api.getbotinterior()
        if action.kind == "shop_repair":
            if interior != 1 or not near(pos, POINTS["repair"][1], 3):
                return None
        elif action.kind == "fuel_canister":
            if (self.task != CANISTER or not self.station_call_complete or interior != 0
                    or self.report.get("fuel_canister_requested")
                    or not self.canister_window or not near(pos, self.canister_window, CANISTER_WINDOW_RADIUS)
                    or api.getbottargetposition() is not None):
                return None
        elif action.kind in ("mine_job", "mine_end"):
            key = "locker" if action.kind == "mine_job" else "belt"
            if not interior or not near(pos, POINTS[key][-1], 5):
                return None
        return action

    def ui(self, interface, data, now=0):
        self.finish.ui(interface, data, now)
        if interface == KIOSK_HINT_INTERFACE:
            hint = {"ехать на заправку": 2, "выйти из магазина 24/7": 24}.get(self.task)
            if (hint == 24 and self.waiting == "story_hint_wait_close"
                    and data.get("c") == 1 and data.get("o") != 1 and data.get("id", 24) == 24):
                self.report["repair_hint_closed"] = True
                self.waiting = None
            if (type(data.get("id")) is int and data["id"] == hint and data.get("o") == 1
                    and not self.hint_attempted and data.get("c") != 1):
                if self.hint_due is None:
                    self.hint_due = now + 3
            else:
                self.hint_due = None
        if interface == 2 and self.task == FUEL:
            self.fuel_offer = None
            if self.fuel_sent or data.get("o") != 1:
                return
            heading = re.sub(r"\[/?color(?:=#[a-f0-9]{6})?\]", "", norm(data.get("h")))
            match = re.fullmatch(r"рекомендуемый тип топлива: (92|95|98|100)", heading)
            if match:
                self.report["recommended_octane"] = int(match[1])
                self.waiting = "fuel_wait_input"
                prices, limit, grade = (data.get(k) for k in ("ma", "m", "r"))
                if (match[1] == "95" and type(grade) is int and grade == 1 and data.get("v") == 1
                        and type(limit) is int and 1 < limit <= 500
                        and isinstance(prices, list) and len(prices) == 5
                        and type(prices[grade]) is int and 0 <= prices[grade] <= 25):
                    self.fuel_offer = (now, grade, prices[grade], limit)
        if (interface == 31 and self.task == UNIFORM and data.get("o") == 1 and data.get("g") == 1
                and norm(data.get("p_title")) == "раскопка руды"):
            start, end, size = (data.get(k) for k in ("p_start", "p_max", "p_max_bar"))
            if all(type(x) is int for x in (start, end, size)) and 0 <= start < end <= size <= 10000:
                self.report.update(mine_start=start, mine_target=end, mine_scale=size)
                self.waiting = "mine_progress"
        if (interface == 31 and self.task == UNIFORM and self.waiting == "mine_progress"
                and data.get("o") == 1 and data.get("g") == 2):
            self.waiting = "mine_wait_input"

    def fuel_tick(self, api, session, now):
        if self.fuel_offer is None or self.task != FUEL or self.fuel_sent:
            return self.waiting
        opened, grade, price, limit = self.fuel_offer
        if now - opened > 10:
            self.fuel_offer = None
            return "fuel_offer_expired"
        if (not api.is_connected() or api.getbotsyncstate() != "vehicle" or api.getbotinterior() != 0
                or not near(api.getbotposition(), POINTS["fuel"][-1], 6)
                or api.getbottargetposition() is not None):
            return "fuel_wait_station"
        # A small tutorial order avoids assuming that an empty tank is offered.
        liters = min(5, limit - 1)
        if price * liters > api.getbotmoney():
            return "fuel_insufficient_funds"
        self.fuel_sent = True
        self.fuel_offer = None
        self.waiting = "fuel_failed"
        if session.send_json(2, dict(f=grade, t=0, v=liters), packet_name="interface_tutorial_fuel"):
            self.report["fuel_requested_liters"] = liters
            self.waiting = "fuel_wait_receipt"
        return self.waiting

    def hint_tick(self, session, now):
        if self.hint_due is None:
            return None
        if now < self.hint_due:
            return "story_hint_wait"
        self.hint_due = None
        self.hint_attempted = True
        if session.send_json(KIOSK_HINT_INTERFACE, {"c": 1}, packet_name="interface_tutorial_hint_close"):
            if self.task == "выйти из магазина 24/7":
                self.report["repair_hint_requested"] = True
                self.waiting = "story_hint_wait_close"
            return "story_hint_closed"
        return "story_hint_failed"

    def game_text(self, text):
        if self.task not in (FUEL, "отъехать от заправки"):
            return
        line = str(text)
        if "РЎ" in line:
            try:
                line = line.encode("cp1251").decode("utf8")
            except UnicodeError:
                return
        line = norm(re.sub(r"~[a-z]~", " ", line))
        match = re.fullmatch(r"сумма: ([0-9]{1,6}) rub литров: ([0-9]{1,4})", line)
        if match and int(match[2]) > 0:
            self.report.update(fuel_cost=int(match[1]), fuel_liters=int(match[2]))

    def message(self, text):
        if self.task in BELT:
            match = re.fullmatch(r"вы доставили руду ([0-9]{1,5}) кг", norm(text))
            if match:
                self.report["ore_delivered_kg"] = int(match[1])
        if self.task in ("уволиться с работы и сдать форму", "выйти из шахты"):
            match = re.fullmatch(r"ваш рабочий день завершен\. было добыто ([0-9]{1,5}) кг\. руды "
                                 r"и заработано ([0-9]{1,8}) рублей\.", norm(text))
            if match:
                self.report.update(shift_ore_kg=int(match[1]), shift_rubles=int(match[2]))
