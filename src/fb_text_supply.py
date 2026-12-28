"""
src/fb_text_supply.py
=====================
Which episode gives a Facebook text post or photo card its facts (operator, 2026-12-27: a post every day).

Every published episode's fact sheet gives facts, not only the one whose Reel went out the day before. One rule each:

  never twice     a fact the content ledger has on Facebook, one the topic's Reels or carousels said (their audits, else
                  their words) and one an earlier text post or photo card said in other words
                  (fb_text_post.select, `used`)
  rotation        no topic twice within TOPIC_DAYS among text posts and photo cards, whatever became of the draft; the
                  topics told least come first, of those the one told longest ago, then the newest episode
  care            a sensitive topic keeps the clear day of topic_policy; a topic on hold gives nothing. A topic nobody
                  assessed, and facts that use a word of CARE_WORDS, need care: no humour then, held in code
  what you skipped is not offered again for SKIPPED_DAYS; what you did not approve in time is free again
  dates           data/history_dates.json (src/history_dates.py), each on its own day in the audience's zone

`choose` gives one slot its facts, `week_dates` a week its dates, `plan` all open days theirs together, the formats that
find facts least often first (SCARCE). A slot nothing fits stays empty: it is never
filled with a weak post.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from . import fb_text_post as ft, feed_faults, history_dates, post_schedule

log = logging.getLogger(__name__)

TOPIC_DAYS = 7
SKIPPED_DAYS = 60
FAILED_DAYS = 30            # a fact whose draft failed the checks is not tried again before
DETAILS_A_WEEK = 3          # more details than this in a week: a second good date takes the place of one
DATES_A_WEEK = 1            # the week's best date, on whatever day it falls (coordinator, 2026-12-27)
SCARCE = ("F5", "F2", "F4", "F3", "F1")   # the order a week's slots are given facts in
FALLBACK = ft.FALLBACK


@dataclass
class Episode:
    topic_id: str
    run: dict[str, Any]                      # its newest published run
    runs: list[dict[str, Any]] = field(default_factory=list)
    posted: str = ""


@dataclass(eq=False)
class Told:
    """One text post or photo card made so far, whatever became of it."""
    topic_id: str
    day: date | None
    status: str
    detail: dict[str, Any]


def episodes(db: Any) -> list[Episode]:
    """The published episodes, one a topic, the newest first (a documentary is not one)."""
    with db._conn() as conn:
        rows = conn.execute(
            "SELECT r.run_id, r.topic_id, COALESCE(MIN(p.created_at), r.updated_at) AS posted FROM runs r LEFT JOIN "
            "publications p ON p.run_id = r.run_id AND p.status = 'published' WHERE r.status = 'published' AND "
            "COALESCE(r.content_format, 'reel') = 'reel' GROUP BY r.run_id ORDER BY posted DESC, "
            "r.rowid DESC").fetchall()
    out: dict[str, Episode] = {}
    for r in rows:
        try:
            run = db.get_run(r["run_id"])
        except Exception as e:   # noqa: BLE001 - one unreadable record costs its episode
            feed_faults.note(f"the episode {r['run_id']}", e)
            continue
        if run:
            out.setdefault(r["topic_id"], Episode(r["topic_id"], run, [], r["posted"])).runs.append(run)
    return list(out.values())


def told(db: Any) -> list[Told]:
    return [Told(d.get("topic_id") or "", ft._day(d.get("slot") or post.get("due_at")), post["status"], d)
            for post in ft.feed_rows(db, ft.EVERY) if isinstance(d := post["detail"], dict)]


def _live(t: Told) -> bool:
    return t.status in (*ft.LIVE, ft.DRAFT, "simulated")


def _failed(t: Told) -> bool:
    """A draft that did not pass the checks: nobody saw it."""
    return t.status == ft.SKIPPED and not t.detail.get("skipped_by")


def rotation(db: Any, day: date, made: list[Told] | None = None) -> list[Episode]:
    """The episodes that may give `day` its facts, in the order they are asked."""
    made = told(db) if made is None else made
    near = {t.topic_id for t in made if t.day and t.status != ft.EXPIRED and abs((t.day - day).days) < (
        1 if _failed(t) else TOPIC_DAYS)}
    counts: dict[str, int] = {}
    last: dict[str, date] = {}
    for t in made:
        if _live(t) and t.day:
            counts[t.topic_id] = counts.get(t.topic_id, 0) + 1
            last[t.topic_id] = max(last.get(t.topic_id, date.min), t.day)
    dates = [{"subject": t.detail["subject"]} for t in made if t.day and _live(t) and t.detail.get("subject")
             and abs((t.day - day).days) < history_dates.EPISODE_DAYS]    # an episode on a date's subject keeps off it

    def fits(e: Episode) -> bool:
        try:
            title = str((db.get_topic_by_id(e.topic_id) or {}).get("title") or "")
        except Exception as error:   # noqa: BLE001 - one unreadable topic costs itself
            feed_faults.note(f"the topic {e.topic_id}", error)
            return False
        return not any(history_dates.same_subject(d, e.topic_id, title) for d in dates)
    order = [e for e in episodes(db) if e.topic_id not in near and fits(e)]
    return sorted(order, key=lambda e: (counts.get(e.topic_id, 0), last.get(e.topic_id, date.min)))


def used_ids(db: Any, episode: Episode, sheet: dict[str, Any], made: list[Told], day: date) -> set[str]:
    """The fact ids of `sheet` this topic has told or you skipped: by its Reels and carousels, and by its earlier text
    posts and photo cards (their facts by their statement, and what their text says in other words)."""
    from .content_ledger import fact_hash
    used = {i for run in episode.runs for i in ft.run_used(run, sheet)}
    mine = [t for t in made if t.topic_id == episode.topic_id]
    waits = {t: SKIPPED_DAYS if t.detail.get("skipped_by") == "operator" else FAILED_DAYS if _failed(t) else 0
             for t in mine}
    skipped = {fact_hash(str(f.get("statement") or "")) for t, days in waits.items() if t.day and abs(
        (day - t.day).days) < days for f in (t.detail.get("facts") or [])[:1]}
    said = [str(t.detail.get("text") or "") + " " + str(t.detail.get("overlay") or "") for t in mine if _live(t)]
    held = {fact_hash(str(f.get("statement") or "")) for t in mine if _live(t) for f in t.detail.get("facts") or []}
    for f in sheet.get("facts") or []:
        if fact_hash(str(f.get("statement") or "")) in skipped | held:
            used.add(f.get("id"))
    return used | ft.said_ids(sheet, said) | told_before(db, episode, sheet, said)


def told_before(db: Any, episode: Episode, sheet: dict[str, Any], said: list[str]) -> set[str]:
    """The corrected facts of `sheet` (src/feed_facts.py) whose old words the topic has told: in a Reel or carousel, in
    another post's text (`said`) or by the content ledger on Facebook. Such a fact is not news to the reader."""
    from .content_ledger import unused_facts
    from .feed_facts import as_it_was
    old = as_it_was(sheet)
    if not old["facts"]:
        return set()
    free = {f.get("id") for f in unused_facts(db, episode.topic_id, ft.PLATFORM, sheet=old, include_disputed=True)}
    return {i for run in episode.runs for i in ft.run_used(run, old)} | ft.said_ids(old, said) | {
        i for f in old["facts"] if (i := f["id"]) not in free}


class HeldUnreadable(ValueError):
    """data/held_facts.json cannot be read: nobody can tell which facts are the wrong ones, so no episode is told."""
    source = "data/held_facts.json (no episode is told until it reads again; the dates go on)"


def held_facts() -> list[tuple[re.Pattern[str], list[re.Pattern[str]]]]:
    """[(what it is about, what it says)] of data/held_facts.json: facts of the sheets found wrong, never told here in
    whatever words. `about` is looked for in the topic's id and the fact, `says` in the fact: any one of them holds
    it."""
    from . import config
    try:
        read = json.loads((config.DATA_DIR / "held_facts.json").read_text(encoding="utf-8"))
        return [(re.compile(h["about"], re.IGNORECASE), [re.compile(x, re.IGNORECASE) for x in h["says"]])
                for h in read]
    except (OSError, ValueError, KeyError, TypeError, re.error) as e:
        raise HeldUnreadable(f"{type(e).__name__}: {e}") from e


def sheet_of(topic_id: str) -> dict[str, Any]:
    """The topic's facts as the daily posts tell them: corrected where data/feed_facts.json says so, without the wrong
    ones. Every reader of a text post's or photo card's sheet asks here."""
    from . import fact_sheet, feed_facts
    held, sheet = held_facts(), feed_facts.over(topic_id, fact_sheet.used_sheet(topic_id) or {})

    def wrong(fact: dict[str, Any]) -> bool:
        said = str(fact.get("statement") or "")
        return any(about.search(f"{topic_id} {said}") and any(x.search(said) for x in says) for about, says in held)
    return {**sheet, "facts": [f for f in sheet.get("facts") or [] if not wrong(f)]}


# Words of deaths, remains, war, illness, captivity and living faith: wider than topic_policy's (which hold a topic
# back), as all they cost is a light line. Whole words, whatever they turn out to mean in the sentence.
_PEOPLES = ("aboriginal maori māori inuit sami navajo hopi zuni apache cherokee lakota sioux dakota cheyenne comanche "
            "iroquois mohawk seneca choctaw chickasaw creek seminole shawnee ojibwe cree blackfoot powhatan croatoan "
            "algonquian pueblo puebloan maya mayan zapotec mixtec aztec mexica olmec inca quechua aymara mapuche taino "
            "yoruba igbo zulu xhosa maasai tuareg berber bedouin ainu rapanui").split()
CARE_WORDS = {   # by family, so that the next word of one is not missed: how people die, flee, are hunted, believe
    "deaths":
        r"deaths?|dead|deadly|die|died|dies|dying|deceased|mortal(?:ly|ity)|fatal\w*|perish\w*|casualt(?:y|ies)"
        r"|victims?"
        r"|kill\w*|murder\w*|manslaughter|assassin\w*|poison\w*|shot|shooting|stab(?:s|bed|bing)?|strangl\w*"
        r"|suffocat\w*"
        r"|drown\w*|slain|slay\w*|behead\w*|decapitat\w*|hanged|hanging|gallows|guillotin\w*|lynch\w*|crucif\w*|stoned"
        r"|execut(?:ed|ion|ions|ioners?)|put\s+to\s+death|firing\s+squad"
        r"|burn(?:ed|t|ing)?\s+(?:alive|at\s+the\s+stake|to\s+death)"
        r"|suicide|took\s+(?:his|her|their)\s+own\s+li(?:fe|ves)|sacrific\w*|lives\s+(?:were\s+)?lost"
        r"|lost\s+(?:his|her|their)\s+li(?:fe|ves)|lost\s+at\s+sea|lost\s+with\s+all\s+hands|survivors?"
        r"|(?:no\s*(?:one|body)|none|never)\s+(?:\w+\s+)?survived|(?:did\s+not|didn['’]t)\s+survive"
        r"|never\s+(?:came|come|returned|got|made\s+it|seen)\s*(?:home|back|again)?|widow\w*|orphan\w*|mourn\w*"
        r"|grie[fv]\w*",
    "human remains or a grave":
        r"bod(?:y|ies)|corpses?|mumm(?:y|ies|ified)|skeletons?|skeletal|skulls?|bones?|graves?|graveyards?"
        r"|cemeter(?:y|ies)|catacombs?|necropolis\w*|tombs?|mausoleums?|burials?|buried|bury|coffins?|sarcophag\w*"
        r"|crypts?"
        r"|cremat\w*|funera\w*|ossuar\w*|embalm\w*|exhum\w*"
        r"|(?:human|skeletal|mortal|his|her|their|the)\s+remains(?!\s+(?:un|a|an|the|one)\b)",
    "war or violence":
        r"wars?|warfare|wartime|warships?|battles?|battlefields?|soldiers?|troops?|arm(?:y|ies)|weapons?|gunfire|gunmen"
        r"|massacre\w*|slaughter\w*|genocid\w*|holocaust|bomb(?:s|ed|er|ers|ing|ings)?|sieges?|besieg\w*|conquest"
        r"|conquer\w*"
        r"|invasions?|invad\w*|attack\w*|raid(?:s|ed|ers?)?|ambush\w*|revolts?|rebel\w*|uprisings?|riot\w*|mobs?|coups?"
        r"|tortur\w*|terror\w*|hostages?|kidnap\w*|abduct\w*|rape\w*|looted|looters?|looting|nazis?|assault\w*"
        r"|violen\w*",
    "illness, hunger or disaster":
        r"plagues?|famines?|starv\w*|hunger|disease\w*|epidemics?|pandemics?|smallpox|cholera|typhus|typhoid|malaria"
        r"|tubercul\w*|influenza|cancer|leprosy|leper\w*|illness\w*|injur\w*|wounded|crippl\w*"
        r"|disasters?|catastroph\w*|traged\w*|tragic\w*|accidents?|earthquakes?|tsunamis?|tidal\s+waves?|volcan\w*"
        r"|erupt\w*"
        r"|flood(?:s|ed|ing|waters)?|hurricanes?|cyclones?|typhoons?|tornado\w*|avalanches?|landslides?|mudslides?"
        r"|droughts?"
        r"|explo(?:ded|des?|sions?)|collaps\w*|crash\w*|derail\w*|meltdown|radiation|evacuat\w*|vanish\w*|disappear\w*"
        r"|shipwreck\w*|wreck\w*|sank|sinks?|sinking|sunk\w*|capsiz\w*|founder(?:ed|ing)|went\s+down|going\s+down"
        r"|froze|frozen|freezing|frostbit\w*|(?:set|caught)\s+(?:\w+\s+)?(?:fire|on\s+fire)|burn(?:ed|t)\s+down"
        r"|great\s+fire|blazes?"
        r"|infernos?|set\s+fire",
    "slavery, captivity or displacement":
        r"slave\w*|enslave\w*|prisoners?|prisons?|imprison\w*|jail\w*|dungeons?|captives?|captivity"
        r"|forced\s+(?:labou?r|to\s+leave|out|march\w*)|concentration\s+camps?|intern(?:ed|ment)|deport\w*|exile\w*"
        r"|banish\w*"
        r"|refugees?|asylum|displaced|expel\w*|expuls\w*|evict\w*|uprooted|driven\s+(?:out|from)|flee\w*|fled|homeless",
    "persecution":
        r"persecut\w*|inquisition|heretic\w*|heres(?:y|ies)|witch(?:es|craft|-hunts?)?|pogroms?|martyr\w*|segregat\w*"
        r"|apartheid|ghettos?|racis\w*|antisemit\w*|scapegoat\w*|outcasts?"
        r"|tried\s+for\s+(?:heresy|witchcraft|blasphemy)|blasphem\w*",
    "a faith":
        r"sacred|holy|pray\w*|worship\w*|religio\w*|shrines?|temples?|mosques?|churches|church|cathedrals?|chapels?"
        r"|basilicas?"
        r"|synagogues?|pagodas?|stupas?|minarets?|altars?|monaster(?:y|ies)|abbeys?|convents?|cloisters?|monks?"
        r"|nuns?|friars?|abbots?"
        r"|abbess\w*|priests?|priestess\w*|clerg\w*|bishops?|cardinals?|popes?|papal|vatican|vicars?|imams?|rabbis?"
        r"|gurus?|lamas?"
        r"|shamans?|druids?|oracles?|prophets?|apostles?|disciples?|missionar\w*|pilgrim\w*|relics?|saints?|angels?"
        r"|gods?|goddess\w*"
        r"|deit(?:y|ies)|divine|allah|jesus|christ\w*|buddh\w*|muhammad|moses|vishnu|shiva|krishna|brahm\w*"
        r"|jew(?:s|ish)?|judaism"
        r"|hebrew|muslims?|islam\w*|hindu\w*|sikh\w*|jains?|jainism|tao\w*|shinto|zoroastr\w*|catholic\w*"
        r"|protestant\w*|orthodox"
        r"|mormon\w*|quakers?|pagan\w*|bibles?|biblical|gospels?|scriptures?|quran\w*|qur['’]an\w*|koran\w*|torah\w*"
        r"|talmud\w*"
        r"|vedas?|vedic|sutras?|psalms?|ritual\w*|rites?|ceremon\w*|baptis\w*|mecca|medina",
    "a people whose own story it is":
        r"indigenous|native\s+(?:people|peoples|american|americans)|first\s+(?:nations?|peoples?)|tribes?|tribal"
        r"|coloni\w+|romani|sinti|kurd(?:s|ish)|tibetans?|uyghurs?|rohingya|armenians?|" + "|".join(_PEOPLES),
}
_CARE = {reason: re.compile(rf"\b(?:{words})\b", re.IGNORECASE) for reason, words in CARE_WORDS.items()}
UNASSESSED = "nobody has said yet whether it is a sensitive subject"


def care_reasons(*texts: str) -> list[str]:
    """Why a post of these words needs care, by the words."""
    said = " ".join(str(t or "") for t in texts)
    return [reason for reason, words in _CARE.items() if words.search(said)]


def mark_care(db: Any, sel: ft.Selection) -> None:
    """Notes why a post of these facts needs care (the topic's own reasons, that nobody assessed it, and what its title
    and the facts say), and whether its topic is a sensitive one: one not assessed counts as such."""
    from .topic_policy import UNASSESSED as PENDING
    topic = db.get_topic_by_id(sel.topic_id) or {}
    given = topic.get("sensitivity")
    reasons = [str(r) for r in given] if isinstance(given, list) else [PENDING]
    sel.sensitive = bool(reasons)
    sel.care = list(dict.fromkeys([UNASSESSED if r == PENDING else r for r in reasons] + care_reasons(
        str(topic.get("title") or ""), *(f"{f.get('statement') or ''} {f.get('hedge') or ''}" for f in sel.facts))))


def beside_sensitive(day: date, made: list[Told]) -> bool:
    """Whether another text post or photo card on a sensitive subject is planned or out too close to `day`: once out it
    would keep this one from posting (topic_policy.spacing_problem reads what is out, not what is planned)."""
    from . import config
    return any(t.detail.get("sensitive") and _live(t) and t.day and abs((t.day - day).days)
               <= config.SENSITIVE_TOPIC_GAP_DAYS for t in made)


def kept_off(db: Any, episode: Episode, slot: datetime, made: list[Told]) -> bool:
    """Whether this episode's topic may not be told at `slot`: it is on hold, or sensitive and too close to another."""
    topic = db.get_topic_by_id(episode.topic_id) or {}
    if topic.get("hold"):
        return True
    return topic.get("sensitivity") != [] and bool(
        beside_sensitive(slot.astimezone(post_schedule.tz()).date(), made)
        or spaced(db, slot, episode.topic_id, episode.run["run_id"]))


def choose(db: Any, slot: datetime, fmt: ft.Format, made: list[Told] | None = None
           ) -> tuple[ft.Selection, dict[str, Any], dict[str, Any]] | None:
    """(the facts, their run, their sheet) of the first episode in the rotation whose sheet has what `fmt` needs, or
    None."""
    day = slot.astimezone(post_schedule.tz()).date()
    made = told(db) if made is None else made
    for e in rotation(db, day, made):
        try:
            sheet = sheet_of(e.topic_id)
            if not sheet.get("facts") or kept_off(db, e, slot, made):
                continue
            sel = ft.select(db, e.run, sheet, fmt, used=used_ids(db, e, sheet, made, day))
            if sel:
                mark_care(db, sel)
                return sel, e.run, sheet
        except Exception as error:   # noqa: BLE001 - one bad sheet costs its topic
            feed_faults.note(f"the facts of {e.topic_id}", error)
    return None


# ------------------------------------------------------------------ dates
def _date_told(db: Any, entry: dict[str, Any], day: date, made: list[Told]) -> bool:
    """Whether this date was told within two years, or its subject within SUBJECT_DAYS, or an episode on the subject
    goes or went out within EPISODE_DAYS."""
    for t in made:
        if not t.day or not (_live(t) or t.detail.get("skipped_by") == "operator"):
            continue
        gap = abs((day - t.day).days)
        if t.detail.get("run_id") == history_dates.key(entry) and gap < history_dates.AGAIN_AFTER_DAYS:
            return True
        if t.detail.get("subject") and gap < history_dates.SUBJECT_DAYS and history_dates.same_subject(
                entry, t.detail["subject"]):
            return True
    return any(history_dates.same_subject(entry, topic) for topic, at in _episode_days(db)
               if abs((day - at).days) < history_dates.EPISODE_DAYS)


def _episode_days(db: Any) -> list[tuple[str, date]]:
    """(the topic's id and title, the day) of every Reel, carousel, text post and photo card booked or posted."""
    out = []
    for p in db.list_scheduled_posts((*ft.LIVE, ft.DRAFT)):
        try:
            day = ft._day(p.get("due_at"))
            topic_id = (p.get("detail") or {}).get("topic_id") or (db.get_run(p["run_id"]) or {}).get("topic_id")
            if day and topic_id and topic_id != history_dates.TOPIC:
                out.append((f"{topic_id} {(db.get_topic_by_id(topic_id) or {}).get('title') or ''}", day))
        except Exception as e:   # noqa: BLE001 - one unreadable booking costs itself
            feed_faults.note(f"the booking {p.get('id')}", e)
    return out


def date_for(db: Any, day: date, slot: datetime, made: list[Told], fit: str = "") -> dict[str, Any] | None:
    """The date the calendar offers for `day` (of this `fit` only, when given), or None."""
    for entry in history_dates.on_day(day):
        if fit and entry["fit"] != fit:
            continue
        try:
            if _date_told(db, entry, day, made) or (entry["sensitivity"] and (spaced(db, slot) or beside_sensitive(
                    day, made))):
                continue
        except Exception as e:   # noqa: BLE001 - one date that cannot be judged costs itself
            feed_faults.note(f"the date {history_dates.key(entry)}", e)
            continue
        return entry
    return None


def spaced(db: Any, slot: datetime, topic_id: str = history_dates.TOPIC, run_id: str = "", now: datetime | None = None
           ) -> str:
    """Why a sensitive text post or photo card may not go out at `slot`: another sensitive topic is too close
    (topic_policy.spacing_problem), an approval has promised one's Reel a day too close, a waiting carousel of one is
    planned there, or nobody knows yet whether one went out. The daily post always gives way."""
    from . import config
    from .publishable import promised
    from .topic_policy import TOO_CLOSE, UNCONFIRMED, spacing_problem
    with db._conn() as conn:
        if why := spacing_problem(conn, topic_id, slot, run_id=run_id, sensitive=True, daily=True):
            return why
    day = slot.astimezone(post_schedule.tz()).date()

    def matters(other: str) -> bool:
        topic = (db.get_run(other) or {}).get("topic_id")
        return bool(topic and topic != topic_id and (db.get_topic_by_id(topic) or {}).get("sensitivity"))
    if any(matters(p["run_id"]) for p in db.list_scheduled_posts(("unknown", "posting")) if p["kind"] in (
            "reel", "carousel")):
        return UNCONFIRMED
    ahead = [(p["run_id"], post_schedule._parse(p["due_at"])) for p in promised(db)] + ft.carousels_ahead(db, now)
    near = [run for run, at in ahead if at and abs((at.astimezone(post_schedule.tz()).date() - day).days)
            <= config.SENSITIVE_TOPIC_GAP_DAYS]
    return TOO_CLOSE if any(matters(run) for run in near) else ""


def date_selection(entry: dict[str, Any]) -> tuple[ft.Selection, dict[str, Any], dict[str, Any]]:
    sheet = history_dates.sheet(entry)
    run_id = history_dates.key(entry)
    sel = ft.Selection(ft.FORMATS["F5"], run_id, history_dates.TOPIC, sheet["facts"][0], sheet["facts"][1:])
    sel.care = list(dict.fromkeys([*entry["sensitivity"], *care_reasons(
        entry["subject"], *(f["statement"] for f in sheet["facts"]))]))
    sel.entry, sel.sensitive = entry, bool(entry["sensitivity"])
    run = {"run_id": run_id, "topic_id": history_dates.TOPIC, "script_payload": {
        "title": history_dates.label(run_id), "topic_id": history_dates.TOPIC}}
    return sel, run, sheet


# ------------------------------------------------------------------ a slot, a week
def _week(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _in_week(made: list[Told], code: str, day: date) -> int:
    return sum(t.detail.get("format") == code and bool(t.day) and _week(t.day or day) == _week(day)
               for t in made if _live(t))


def _is_good(entry: dict[str, Any], day: date) -> bool:
    """A date good enough to be the week's second: it fits the page, needs no care, and is a round anniversary or has
    more confirmed facts than a post needs."""
    solid = sum(history_dates.solid(entry, f) for f in entry["facts"])
    return entry["fit"] == "core" and not entry["sensitivity"] and (
        history_dates.is_round(entry, day) or solid > history_dates.MIN_FACTS)


def week_dates(db: Any, days: list[date], made: list[Told], most: int = DATES_A_WEEK) -> dict[date, dict[str, Any]]:
    """{day: the date told on it} for `days`, week by week: a date takes any day's place, `most` a week with those the
    week already has: the round anniversaries first, then the earliest. One that only fits the page loosely ("other") is
    told only in a week without any other date; one beyond DATES_A_WEEK must be a good one (_is_good)."""
    out: dict[date, dict[str, Any]] = {}
    for monday in sorted({_week(d) for d in days}):
        has = _in_week(made, "F5", monday)
        found = []
        for day in (d for d in days if _week(d) == monday):
            slot = ft.slot_at(day, db)
            for fit in history_dates.FITS:
                entry = date_for(db, day, slot, made, fit) if slot else None
                if entry:
                    found.append((fit != "core", not history_dates.is_round(entry, day), day, entry))
                    break
        for loose, _, day, entry in sorted(found, key=lambda f: f[:3]):
            if has >= most or (loose and has) or (has >= DATES_A_WEEK and not _is_good(entry, day)) or any(
                    history_dates.same_subject(entry, e["subject"]) for e in out.values()):
                continue
            out[day], has = entry, has + 1
    return out


def correction(db: Any, slot: datetime, made: list[Told]
               ) -> tuple[ft.Selection, dict[str, Any], dict[str, Any]] | None:
    """A fact to correct openly at `slot`: its entry says "correction" (src/feed_facts.py), a Reel or an earlier post
    told its old words, and no post has told the new ones."""
    from . import feed_facts
    day = slot.astimezone(post_schedule.tz()).date()
    try:
        topics = {e["topic"] for e in feed_facts.entries() if e.get("correction") is True and e["use"] is True}
    except feed_facts.FactsUnreadable as e:
        feed_faults.note("the corrected facts", e)
        return None
    for e in rotation(db, day, made) if topics else []:
        if e.topic_id not in topics:
            continue
        try:
            sheet = sheet_of(e.topic_id)
            mine = [t for t in made if t.topic_id == e.topic_id and t.status != ft.EXPIRED]
            told = told_before(db, e, sheet, [str(t.detail.get("text") or "") for t in mine if _live(t)])
            done = {f.get("statement") for t in mine for f in t.detail.get("facts") or []}
            fact = next((f for f in sheet.get("facts") or [] if f.get("correction") and f["id"] in told and f[
                "statement"] not in done and ft.well_sourced(f)), None)
            if fact is None or kept_off(db, e, slot, made):
                continue
        except Exception as error:   # noqa: BLE001 - one bad sheet costs its topic
            feed_faults.note(f"the facts of {e.topic_id}", error)
            continue
        said = f"Our video said: {fact['was']}"
        ours = {"id": f"{fact['id']}-said", "statement": said, "kind": "other", "disputed": False, "hedge": "",
                "evidence": [{"url": "our own video", "tier": 3, "quote": said}]}
        sel = ft.Selection(ft.CORRECTION, e.run["run_id"], e.topic_id, fact, [ours])
        mark_care(db, sel)
        return sel, e.run, {**sheet, "facts": [*sheet["facts"], ours]}
    return None


Offer = tuple["ft.Selection", dict[str, Any], dict[str, Any], str]


def offer(db: Any, slot: datetime, code: str, made: list[Told], entry: dict[str, Any] | None = None) -> Offer | None:
    """What a slot carries: (facts, run, sheet, a note when it is not the day's own format). `entry`: the date told on
    it (week_dates). A format that finds nothing gives its day to the others that need particular facts, and only then
    to a detail."""
    if entry:
        return (*date_selection(entry), "")
    if found := correction(db, slot, made):
        return (*found, "")
    others = [c for c in SCARCE if c not in (code, "F5", FALLBACK)]
    for c in ([] if code == "F5" else [code]) + others + ([] if code == FALLBACK else [FALLBACK]):
        if found := choose(db, slot, ft.FORMATS[c], made):
            note = "" if c == code else (f"{ft.skip_reason(ft.FORMATS[code])}, so this day carries "
                                         f"{ft.FORMATS[c].name}")
            return (*found, note)
    return None


def virtual(offered: tuple[Any, ...], slot: datetime) -> Told:
    """What a slot is planned to carry, as if it were written: what the other days are planned against."""
    sel = getattr(offered[0], "sel", offered[0])   # a photo card's choice holds its facts and its photograph
    return Told(sel.topic_id, slot.astimezone(post_schedule.tz()).date(), ft.DRAFT, {
        "format": sel.format.code, "facts": sel.facts, "run_id": sel.run_id, "topic_id": sel.topic_id,
        "sensitive": sel.sensitive, "subject": (sel.entry or {}).get("subject")})


def plan(db: Any, days: list[date], made: list[Told]) -> list[tuple[datetime, Offer | None]]:
    """[(slot, what it carries or None)] for the open `days`, planned together before anything is written: the dates
    first, then the formats that find facts least often. When a week would hold more than DETAILS_A_WEEK details, a
    second good date takes one of their days. A date takes any day while the plan is one post every weekday, else a
    planned day."""
    codes = ft.slot_days(db)
    names = {d: codes.get(post_schedule.WEEKDAYS[d.weekday()], "") for d in days}
    free = [d for d in days if names[d] or len(codes) >= EVERY_DAY]
    dates = week_dates(db, free, made)
    planned = _assign(db, names, dates, made)
    details = [d for d, o in planned.items() if o and o[0].format.code == FALLBACK]
    then = [*made, *(virtual(o, _slot(db, d)) for d, o in planned.items() if o)]
    crowded = [d for d in details if _in_week(then, FALLBACK, d) > DETAILS_A_WEEK]
    if crowded:
        told_now = [*made, *(virtual((*date_selection(e), ""), _slot(db, d)) for d, e in dates.items())]
        if second := week_dates(db, crowded, told_now, DATES_A_WEEK + 1):
            dates = {**dates, **second}
            planned = _assign(db, names, dates, made)
    return [(_slot(db, d), planned[d]) for d in sorted(planned)]


EVERY_DAY = 5   # weekdays with a text post


def _slot(db: Any, day: date) -> datetime:
    at = ft.slot_at(day, db)
    assert at is not None   # `days` are days with a slot (fb_text_post.open_days)
    return at


def _assign(db: Any, names: dict[date, str], dates: dict[date, dict[str, Any]], made: list[Told]
            ) -> dict[date, Offer | None]:
    codes = {d: "F5" if d in dates else code for d, code in names.items() if code or d in dates}
    out: dict[date, Offer | None] = {}
    so_far = list(made)
    for day in sorted(codes, key=lambda d: (d not in dates, SCARCE.index(codes[d]), d)):
        out[day] = found = offer(db, _slot(db, day), codes[day], so_far, dates.get(day))
        if found:
            so_far.append(virtual(found, _slot(db, day)))
    return out
