"""Late tutorial context and passive evidence from ordinary UI events."""
import math
import re

from story_live import norm
from story_route import finish_call_line, slava_call_type
from tutorial import normalize, npc_answer


GIFT = "нажми [получить], чтобы открыть свой подарок"
MINE_EXIT = "уволиться с работы и сдать форму"
# Only match current subtitles after an answered call. The boarding task
# occurs twice, so its opening line disambiguates the two conversations.
CALL_LINES = {
    "отъехать от заправки": (
        ("алло! ну что, на месте?", "тогда канистру прикупи", "а, и ремонтный набор не забудь"),),
    "сесть в автомобиль": (
        ("алло! слушай, а как у тебя с деньгами?", "вот что, если хочешь заработать"),
        ("алло! учти, что работы у нас разной много", "да и где потратить заработанное",
         "хочешь тебе — машина")),
    "отправиться в арзамас": (
        ("алло! там на шахте мой приятель работает", "если что, он тебя всегда пристроит",
         "хороший бригадир"),),
    "выйти из шахты": (
        ("алло! ну как, ручонки с коленками", "ладно, возвращайся"),),
}
TOUR = (
    ("ну здарова! крепыши нам нужны, давай я тебе устрою экскурсию?", "да"),
    ("во-первых, тебе нужно переодеться.", "далее"),
    ("здесь тебе и предстоит попотеть.", "далее"),
    ("после того как выкопал руду, её нужно отнести на ленту сдачи.", "далее"),
    ("ладно... думаю я тебе все доходчиво объяснил,", "за работу!"),
)


def foreman_answer(task, name, text, buttons):
    if normalize(name) != "прораб - кириллыч" or not isinstance(buttons, (list, tuple)):
        return None
    line = normalize(re.sub(r"</?font\b[^>]*>", "", str(text), flags=re.I))
    if task == "войти в шахту":
        expected = next((label for prefix, label in TOUR if line.startswith(prefix)), None)
        if expected is None:
            return None
        labels = {expected}
    elif task == MINE_EXIT and line == "уже хочешь уволиться? быстро однако...":
        expected = "уволиться"
        labels = {expected, "остаться"}
    else:
        return None
    options = {normalize(b.get("text")): b["key"] for b in buttons
               if isinstance(b, dict) and type(b.get("key")) is int and b["key"] >= 0}
    if options.keys() == labels and len(set(options.values())) == len(buttons):
        return options[expected]
    return None


class StoryProgress:
    def __init__(self):
        self.task = ""
        self.hidden_at = None
        self.reset_call()
        self.replies = set()
        self.gift = None
        self.notices = {}

    def quest(self, text):
        task = normalize(text)
        self.hidden_at = None
        if task != self.task:
            self.task = task
            self.reset_call()
            self.replies.clear()
            self.gift = "prompt" if task == GIFT else None
            self.notices.clear()

    def hide(self, now):
        if self.hidden_at is None:
            self.hidden_at = now

    def context(self, now):
        # The HUD closes before the tour and farewell. Never reuse this for motion.
        if self.hidden_at is None or now - self.hidden_at <= 30:
            return self.task
        return ""

    def npc_key(self, npc, now):
        name, text, buttons = npc
        task = self.context(now)
        if not task or (name, text) in self.replies:
            return None
        key = npc_answer(task, name, buttons)
        return key if key is not None else foreman_answer(task, name, text, buttons)

    def observe_call(self, data, now):
        # A replacement notification invalidates the previously offered button.
        self.call = None
        if (data.get("c") != 1 and not self.answered and self.context(now) in CALL_LINES
                and normalize(data.get("s")) == "нажмите 'ответить' для ответа на звонок дяди славы."):
            kind = slava_call_type(data)
            if kind is not None:
                self.call = (kind, now)

    def take_call(self, now):
        if self.call is not None:
            kind, received = self.call
            self.call = None
            if now - received <= 10 and self.context(now) in CALL_LINES:
                self.answered = True
                self.deadline = now + 30
                return kind
        return None

    def reset_call(self):
        self.pending_station_task = None
        self.call = None
        self.answered = False
        self.lines = ()
        self.line_index = 0
        self.line_due = None
        self.deadline = None

    def observe_line(self, data, now):
        if not self.answered or not isinstance(data, dict):
            return
        if data.get("c") == 1 or data.get("o") != 1:
            # A completed final subtitle may close just before the next tick.
            if (data.get("c") == 1 and self.station_call_active(now)
                    and self.line_index == len(self.lines) - 1
                    and self.line_due is not None and now >= self.line_due):
                return
            self.line_due = None
            return
        duration = data.get("d")
        text = norm(data.get("t"))
        if not self.lines:
            self.lines = next((lines for lines in CALL_LINES[self.task]
                               if text.startswith("дядя слава: " + lines[0])), ())
        if (self.line_index >= len(self.lines)
                or not text.startswith("дядя слава: " + self.lines[self.line_index])
                or type(duration) not in (int, float) or not math.isfinite(duration)
                or not 0 < duration <= 15):
            self.line_due = None
            return
        if self.line_due is None:
            self.line_due = now + duration

    def station_call_active(self, now):
        return (self.answered and self.task == "отъехать от заправки"
                and bool(self.lines) and now < self.deadline)

    def station_call_complete(self, now):
        return self.station_call_active(now) and self.line_index == len(self.lines)

    def call_tick(self, session, now):
        if not self.answered:
            return None
        if now >= self.deadline:
            return "story_call_timeout"
        if self.lines and self.line_index == len(self.lines):
            return "story_call_wait_task"
        if self.line_due is None:
            return "story_call_wait_line"
        if now < self.line_due:
            return "story_call_listening"
        self.line_due = None
        if not finish_call_line(session):
            return "story_call_failed"
        self.line_index += 1
        return "story_call_line_sent"

    def case_menu(self, cases):
        if self.gift == "prompt" and cases:
            self.gift = "menu"

    def case_result(self, prizes):
        if self.gift == "menu" and prizes:
            self.gift = "preview"

    def notification(self, text):
        line = norm(text)
        if self.gift == "preview" and line == "награды получены в «добычу»":
            self.gift = "notified"
        elif self.gift == "notified":
            for key, pattern in (
                ("rubles", r"вы получили ([0-9]{1,10}) рублей"),
                ("level", r"получен ([0-9]{1,4}) уровень!"),
                ("xp", r"получено ([0-9]{1,10}) ед\. опыта"),
            ):
                match = re.fullmatch(pattern, line)
                if match:
                    self.notices.setdefault(key, int(match[1]))

    def snapshot(self):
        return {"stage": self.gift, **self.notices} if self.gift else {}
