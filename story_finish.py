"""One tutorial award cycle, bound to a post-mine return and a fresh grant."""
import re

from story_live import norm
from story_progress import GIFT


# In the bundled cases.json #2 is also sold for BC. Never open it on a
# menu alone. Require the exact training award and an unspent owned copy.
TRAINING_CASE = 2
RETURN = "вернуться к дяде славе"
GRANT = 'вы получили награду за прохождение этапа обучения: 1. кейс "бомжа"'
FINAL = re.compile(r"вы получили награду за прохождение обучения: "
                   r"1\. ([0-9]{1,3}(?:\.[0-9]{3})*) рублей 2\. ([0-9]{1,4}) ед\. опыта "
                   r"3\. права категории [bв] на ([0-9]{1,3}) дня 4\. купон [xх]2 на ([0-9]{1,3}) дней")


def owned_count(rows):
    if not isinstance(rows, list) or not rows:
        return None
    counts = {}
    for row in rows:
        if not isinstance(row, dict):
            return None
        key, count = row.get("id"), row.get("cot")
        if (type(key) is not int or type(count) is not int or key <= 0 or count < 0
                or key in counts or (key != TRAINING_CASE and count)):
            return None
        counts[key] = count
    return counts.get(TRAINING_CASE)


class Finish:
    def __init__(self):
        self.task = ""
        self.left_mine = False
        self.stage = None
        self.dialog = None
        self.gift_card = None
        self.case_id = None
        self.prizes = None
        self.balance = None
        self.money = None
        self.due = None
        self.report = {}

    def quest(self, task):
        if self.task == task:
            return
        self.task = task
        if task == "выйти из шахты":
            self.left_mine = True
        if self.stage == "wait_prompt" and task == GIFT:
            self.stage = "wait_gift"
        elif self.stage and task and task != GIFT:
            self.stage = "cancelled"

    def shown(self, dialog):
        if self.stage not in (None, "grant", "wait_final", "final"):
            return
        if (dialog.get("dialog_style") != 0 or dialog.get("dialog_id") in (None, -1, 65535)
                or norm(dialog.get("dialog_title")) != "награда"
                or norm(dialog.get("dialog_button1")) != "отлично" or dialog.get("dialog_button2")):
            return
        body = norm(dialog.get("dialog_info"))
        if self.stage is None and self.left_mine and self.task == RETURN and body == GRANT:
            self.stage = "grant"
            self.dialog = dict(dialog)
        elif self.stage == "wait_final" and (match := FINAL.fullmatch(body)):
            self.report.update(award_rubles=int(match[1].replace(".", "")), award_xp=int(match[2]),
                               license_days=int(match[3]), coupon_days=int(match[4]))
            self.dialog = dict(dialog)
            self.stage = "final"

    def ui(self, interface, data, now):
        if self.task != GIFT or not self.stage:
            return
        if interface == 127 and self.stage in ("wait_gift", "gift"):
            # Only the recorded four-card home page during the gift task.
            cards = data.get("cdata")
            if (data.get("o") != 1 or data.get("pg") != 1 or data.get("tab") != 1
                    or not isinstance(cards, list) or len(cards) != 4
                    or not all(isinstance(row, dict) for row in cards)
                    or [row.get("id") for row in cards] != [1, 2, 3, 4]
                    or cards[-1] != {"id": 4, "n": 1}):
                self.stage = "blocked"
                return
            self.gift_card = cards[-1]["id"]
            self.stage = "gift"
        elif interface == 127 and self.stage == "wait_card" and data.get("cmd") == 4:
            if (data.get("pg"), data.get("id")) == (1, self.gift_card):
                self.stage = "wait_popup"
        elif interface == 128 and self.stage == "wait_popup" and data.get("o") == 1:
            if norm(data.get("tit")) == "сезонный билет гонщика":
                self.stage = "close_popup"
        elif interface == 73:
            self._cases(data)
        elif interface == 87 and self.stage in ("wait_hint", "hint"):
            if data.get("o") == 1 and data.get("id") == 3:
                if self.due is None:
                    self.due = now + 3
                self.stage = "hint"
            elif data.get("c") == 1:
                self.stage = "wait_final"
            else:
                self.stage = "blocked"

    def _cases(self, data):
        if self.stage in ("wait_menu", "open"):
            if (data.get("t") != 1 or data.get("o") != 1 or data.get("cs") != TRAINING_CASE
                    or owned_count(data.get("cc")) != 1 or type(data.get("bc")) is not int):
                self.stage = "blocked"
                return
            self.case_id = data["cs"]
            self.balance = data["bc"]
            self.stage = "open"
        elif self.stage == "wait_preview" and data.get("t") == 2:
            prizes = data.get("pr")
            if (data.get("s") != 1 or data.get("bc") != self.balance or not isinstance(prizes, list)
                    or len(prizes) != 1 or type(prizes[0]) is not int or prizes[0] <= 0):
                self.stage = "blocked"
                return
            self.prizes = list(prizes)
            self.stage = "collect"
        elif self.stage == "wait_debit" and data.get("t") == 3:
            if data.get("s") == 1 and owned_count(data.get("cc")) == 0:
                self.report["owned_case_used"] = True
                self.stage = "close_case"
            else:
                self.stage = "blocked"
        elif data.get("c") == 1 and self.stage in ("wait_preview", "collect", "wait_debit"):
            self.stage = "blocked"

    def tick(self, api, session, notices, now):
        stage = self.stage
        if stage in (None, "cancelled"):
            return None
        if stage == "blocked":
            return "gift_blocked"
        if stage == "wait_credit":
            difference = api.getbotmoney() - self.money
            if (self.report["award_rubles"] > 0 and difference == self.report["award_rubles"]
                    and notices.get("rubles") == difference and notices.get("xp") == self.report["award_xp"]):
                self.report["verified_money_delta"] = difference
                self.stage = "verified"
            return "gift_" + self.stage
        if stage.startswith("wait_") or stage == "verified":
            return "gift_" + stage
        if not api.is_connected():
            return "gift_wait_connection"
        if stage in ("grant", "final"):
            current = api.GetDialog()
            if not isinstance(current, dict) or any(current.get(k) != v for k,v in self.dialog.items()):
                return "gift_wait_dialog"
            if stage == "final":
                self.money = api.getbotmoney()
            self.stage = "wait_prompt" if stage == "grant" else "wait_credit"
            sent = api.SendDialogResponse(r=1, i="")
        elif stage == "gift":
            self.stage = "wait_card"
            sent = session.send_json(127, dict(cmd=4, pg=1, id=self.gift_card),
                                     packet_name="interface_tutorial_gift")
        elif stage == "close_popup":
            self.stage = "wait_menu"
            sent = session.send_json(128, dict(c=1), packet_name="interface_tutorial_gift_close")
        elif stage == "open":
            self.stage = "wait_preview"
            sent = api.CaseOpen(self.case_id, skip_animation=False)
        elif stage == "collect":
            self.stage = "wait_debit"
            sent = api.CaseCollectReward(self.prizes)
        elif stage == "close_case":
            self.stage = "wait_hint"
            sent = api.CaseMenuClose()
        elif stage == "hint":
            if now < self.due:
                return "gift_hint"
            self.stage = "wait_final"
            sent = session.send_json(87, dict(c=1), packet_name="interface_tutorial_hint_close")
        else:
            sent = False
        if not sent:
            self.stage = "blocked"
        return "gift_" + self.stage
