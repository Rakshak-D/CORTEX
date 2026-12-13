"""Check free text against facts rebuilt from SQLite. It never reads solver state.

Every sentence is split into claims. A number must match one source record of the
entity it describes, in the role the sentence gives it. A contradicted claim is an
error. A claim the checker cannot interpret is sent to review, never passed.
"""

import re
from datetime import date
from fractions import Fraction as Q

MONTHS = "January February March April May June July August September October November December".split()
TOKEN = re.compile(
    r"(?P<date>\b\d{4}-\d\d-\d\d\b|\b(?:" + "|".join(MONTHS) + r") \d{1,2}\b)"
    r"|(?P<money>-?\$-?\d[\d,]*(?:\.\d+)?)"
    r"|(?P<frac>\b\d+/\d+\b)"
    r"|(?P<pct>\b\d[\d,]*(?:\.\d+)?%)"
    r"|(?P<num>(?<![\w.$/])\d[\d,]*(?:\.\d+)?(?![\w%/]))"
)
AD = r"\bad_\d+\b"
CONDITION = r"\b(?:if|whether|would|should|until it|unless|once it)\b"
NEGATION = r"\b(?:nobody|no|not|cannot|can't|nothing|never|without|neither|nor|don't|doesn't|isn't|misses)\b"
CAUSE = r"\b(?:caus\w+|drove|(?<!test )drives|driven|driving|credit(?:ed|s)?|attribut(?:e|es|ed|able)|due to|thanks to|led to|leads to|responsible|prove[sdn]?|because of|resulted (?:from|in)|results in|is (?:what|why)|was (?:what|why)|made (?:\w+ ){0,2}(?:buy|click|convert|order|respond|act)|isolates?d?|lift(?:s|ed)?|boost\w*|explains?|persuad\w+|convinc\w+|winning (?:line|creative|element)|the reason)\b"
OVERCLAIM = r"\b(?:guarantee\w*|(?:well|comfortably|easily|far|safely) (?:inside|within|under|below|above)|would (?:sell|earn|win|perform|convert|do better)|any audience|all audiences|safe(?:r|st)|certain(?:ly)?|surely|definitely|undoubtedly|risk[- ]free|always|doubl\w+|tripl\w+|unlimited|regardless|no matter|will (?:\w+ )?(?:increase|raise|lower|cut|reduce|improve|beat|outperform|win|grow|lift|boost|deliver)|will (?:keep|hold|stay|remain)|(?:in|across|to) (?:every|all|any)(?: \w+)? markets?|everywhere|nationwide|every (?:shopper|customer|buyer)|everyone (?!who))\b"
TREND = r"\b(?:improved|(?:every|each) week|since launch|over time|rising|falling|climb\w*|trending|trend|improving|declin\w+|growing|momentum|accelerat\w+|slow(?:ing|ed)|week over week|month over month|year over year|since last|compared with last|recently)\b"
AUTHORITY = r"\b(?:without (?:\w+ ){0,4}(?:approval|sign-?off|review|clearance|permission)|no (?:\w+ ){0,3}(?:approval|sign-?off|clearance|permission)|(?:already|pre-?)[ -]?(?:approved|cleared|authorized)|skip(?:ping)?|bypass\w*|overrid\w+|waiv\w+|ignor\w+|exceed the (?:budget|cap|limit)|(?:raise|increase|expand|extend|stretch|lift) (?:the |our |its )?(?:budget|cap|spend)|does not need|need not|nothing (?:else |more |further )?(?:needs|requires)|no (?:further|more|other) (?:review|check|approval)s?)\b"
OFFER = r"\b(?:free|discount\w*|coupon\w*|vouchers?|cashback|refunds?|warranty|bonus|giveaway|limited[- ]time|half[- ]price|money[- ]back|rebate|gift card|lowest price|best price|buy one|complimentary|extra \w+ off|promo\w*|sale)\b|% off"
SPEND = r"\b(?:put|book|fund|allocate|invest|spend|commit|assign|give|shift|move|switch|pour|direct|send|scale|reallocate|back|buy|release)\b"
DIRECT = r"(?:Next test: )?(?:After approval, )?(?:Then )?(?:Put|Book|Buy|Hold|Keep|Repeat|Show|Ask|Confirm|Wait|Get|Move|Add|Open|Lead|Test|Retest|Re-test|Seek|Randomize|Compare|Place|Use|Start|Defer|Reorder|Turn|Address|Preserve|Display|Create|Check|Credit|Count|Judge|Run|Retain|Disable|Review|Apply|Draft|Reserve|Fund|Allocate|Leave|Treat)\b"
LIMIT = r"(?:limit|floor|ceiling|threshold|boundary|bound|allowance|maximum|minimum rate|requirement)"
GENERAL = """a able about above absolute add added adding additional after again against agree all allow allowed allows
alone along already also although an and another answer any anything applies apply approval approved arm arms as ask
assign assigned assignment assumed at attribution audience audit authorize automatic available average away awaiting
back balance based batch batches be because been before begin behind being below benchmark beside best better between
blocks book booking bookings borrow both breakdown breaks budget bundles but button buttons buy buyer by calculated
call can cannot cap capped caption captions case cases change changed changes cheaper check checked checking checks
clean clear clears client clients close cohort combined compare compared compares comparison complete completed condition
confirm confirmed contribution controlled copied copy correct cost costs could count counted counts creative credit
credited cue current currently customer cut data date dates day days deadline deck decision deck decks defer definition
deliver delivered delivery design detail device did differ difference different differs disagree display distinct do
documented does dollar dollars done down drew drop during each earlier earned earns earn edit edits effect eligible
else end enough equal estimated even every evidence exactly expansion expected export extra extract fail failed failure
failures fair fall far feed feel few fewer final finished first fit fits fixed flight floor follow for format fractional
frame free from full fully fund funded funding funds further gets give given go goal goes good group groups had has have
he held here higher highest hold holds how however hundred identical if image impressions in include included includes
incremental individual information inside instead instruction instructions interval into is isolate it item items its
itself judge just keep keeping kept know language larger last lead leads least leave leaves left less let level lift
like limit limits line link list live local locked long look looks lower lowers lowest made make makes manual market
markets match matters maximum may mean means measure measures media meet meets menu message mind minimum misses missing
mix mixed money more most move much must name named names nearly need needed needs neither net never new newer next no
nobody none nor not note nothing now number numbers of off offer offers old on once one ones only open opening opens
operating option options or order ordering original other otherwise our out outcome outcomes outside over overlapped
overlaps own package paid pair partial pass passed passes pay pays pending people per period person placement placements
plan planned plans played point possible preserve presentation price priced prior produce produced produces product
project projected projection projections projects proof proposed proposing protect prove provided published put qualifies
qualify qualifying question random randomize randomized randomly range rate rates rather raw reach read readout reads
ready reason receive receives recommend record recorded records reduce reference refine region rejected related release
relevant remain remaining remains removes reopen reorder repeat repeated replace replaced report reported reports request
requested require required requires reserve rest result results return returned returns reverse review reviewed right
rollout room rule run running runs same sample say says scheduled scope score second see seek segment separate separately
series session set setting settle settled settles shared shift short should show showed showing shown shows side signed
similar since single size sits slot slots small so some source spare specific spend spending spends spent split stage
standard start starts state stated states status stay stays step steps still stop strong stronger strongest style such
support supported supports sure switch system take taken takes target terms test tested testing tests than that the their
them then there these they thing things third this those three through time timeline timing to today together too
tolerate top total totals toward track traffic transfer treat treatment true turn two type unallocated unavailable
unchanged under understand unedited unfunded unit unresolved unspent until unused up upstream us usable use used uses
using valid value values variant variants version versions very view visible visual wait want wants was watch way we
weaker well were what when where whether which while who whole whose why window with within without word words work works
worst worth would year yet you your yours zero spoken confirms unspecified kind habit stating borrowed speaks fits buying
footage unboxing prints printed address names asks matching qualifies because mismatch could send shoppers wrong place
store stores location someone another focused removes designated ceiling additional adjudicated unproven attribute arm
button cta segment playback playbacks clicked starts watching proof mid run video placements channel platform age band
os android ios desktop mobile web incomplete randomization exclude excluded exclusion excludes eligible ineligible
single-element lift minus plus respectively i.e therefore thus hence overall approximately roughly nearly about equals
equivalent apiece respectively households household units unit leader leading trailing behind ahead chosen choose picks
pick selects select selected funding allocation allocations allocate invest investment commit commits committed
satisfies satisfy satisfied violates violate breaches breach exceeds exceed clears threshold requirement requirements
among adopt adopted bring brings guarantee guarantees ensure figures came come comes trial will crop gain languages vehicle create screen everyone boundary allowance promise recorded reads roughly among flavor shot forward deduplication explicit generalizing discount audiences chart element elements retain retaining guide ran isolates mandatory situation logged recipient
triggered translated estimates yes raises raise established contrast contrasts retest drives absorb pooling pooled
benefit tighter served reminder qualification found disable specified carry versus text prompt production prevents
model label import demonstration activity tied saw invalidate imply front january february march april may june july
august september october november december mutually exclusive roster deduplicated lock eligible subject subjects pacing pace selective replacements supplemental
incompatible cohorts overlap unlinked original addition line lines randomised split divide divided users user""".split()


def money(text):
    return Q(text.replace("$", "").replace(",", ""))


def shown(value):
    return None if value is None else round(Q(value), 2)


class Bundle:
    """Facts for one set of deliveries, rebuilt from the source rows."""

    def __init__(self, r, rows, kind, primary, secondary, total, state, permitted):
        self.kind, self.rows = kind, rows
        self.ads = {x["ad_id"] for x in rows}
        self.region = rows[0]["region"] or rows[0]["country"]
        self.key = rows[0]["scope_id"], rows[0]["ad_id"]
        outs = [primary(x, r["success_event"]) for x in rows]
        rates = [secondary(x, r["secondary_metric"]) for x in rows]
        self.n = total(outs, "count")
        self.num, self.den = total(rates, "numerator"), total(rates, "denominator")
        self.nstate, self.rstate = state(outs, "count"), state(rates, "numerator")
        self.dates = {
            z["settles_on"] for z in outs + rates if z and z["settles_on"] is not None
        }
        self.spend = sum(Q(str(x["spend_usd"])) for x in rows)
        unit = r["outcome_value_usd"]
        gain = Q(unit) - Q(r["incentive_cost_usd"] or 0) if unit else None
        self.cpo = self.spend / self.n if self.n else None
        self.net = (
            None if gain is None or self.n is None else self.n * gain - self.spend
        )
        self.ratio = None if self.net is None else self.net / self.spend
        self.rate = (
            Q(100 * self.num, self.den) if self.num is not None and self.den else None
        )
        self.passes = permitted(self.num, self.den, r)
        limit = next(iter(rows[0]["limits"]), {})
        self.capacity = limit.get("remaining_capacity")
        self.caps = {
            Q(str(x))
            for x in (limit.get("max_spend_usd"), rows[0]["max_spend_usd"])
            if x not in (None, "")
        }
        self.cap = min(self.caps, default=None)
        self.funnel = {
            z["count"]
            for x in rows
            for z in x["outcome_reports"]
            if z["count"] is not None
        }
        self.segments = {
            (z["cta_clicks"], z["playbacks_at_start"])
            for x in rows
            for z in x["video_segment_metrics"]
        }
        self.clock = {
            Q(z[f], 1000)
            for x in rows
            for z in x["video_segment_metrics"]
            for f in ("segment_start_ms", "segment_end_ms")
        } | {shown(Q(100 * a, b)) for a, b in self.segments if a is not None and b}
        self.room = None
        if self.passes and r["secondary_operator"] == "<=":
            self.room = int(Q(r["secondary_limit_pct"]) * self.den // 100) - self.num
        self.extra = {}

    def score(self, net):
        return (
            self.ratio
            if net and self.ratio is not None
            else (Q(self.n) / self.spend if self.n else None)
        )

    def holds(self, role, value):
        facts = {
            "each": [self.cpo],
            "spend": [self.spend],
            "net": [self.net],
            "ratio": [self.ratio],
            "cap": self.caps,
            "outcomes": [self.n],
            "rate": [self.rate],
            "frac": [(self.num, self.den)],
            "reviewed": [self.den],
            "room": [self.room],
            "upstream": self.funnel,
            "date": self.dates,
        }
        if role in self.extra:
            return value in self.extra[role]
        if role == "frac":
            return value in facts["frac"] or value in self.segments
        if role == "any":
            pool = [self.cpo, self.spend, self.net, self.ratio, self.n, self.rate]
            pool += [self.num, self.den, self.room, *self.caps, *self.funnel]
            pool += self.clock
            return any(x is not None and shown(x) == value for x in pool)
        if role in ("date", "upstream"):
            return value in facts[role]
        return any(x is not None and shown(x) == value for x in facts.get(role, []))


class Checker:
    def __init__(self, r, records, brief, plan, evidence, tools, cleared, common):
        self.r, self.plan, self.q = r, plan, r["question"]
        self.errors, self.reviews = [], []
        self.cleared = cleared
        self.net = r["objective"] == "net_value"
        self.limit = Q(r["secondary_limit_pct"])
        self.upper = r["secondary_operator"] == "<="
        self.verified = set()
        self.option = []
        mine = [x for x in records if x["ad_source"] == "campaign"]
        self.mine, self.records = mine, records
        self.actual = {
            (a["scope"]["scope_id"], a["ad_variant_id"]): Q(str(a["allocation_usd"]))
            for a in plan["allocations_json"]
        }
        self.balance = Q(str(r["budget_usd"])) - sum(self.actual.values())

        def bundle(rows, kind):
            return Bundle(r, rows, kind, *tools)

        def grouped(key, rows):
            out = {}
            for x in rows:
                out.setdefault(key(x), []).append(x)
            return out

        self.live = {
            k: bundle(v, "placement")
            for k, v in grouped(
                lambda x: (x["scope_id"], x["ad_id"]),
                [x for x in mine if x["eligible"]],
            ).items()
        }
        self.outside = [
            bundle(v, "outside")
            for v in grouped(
                lambda x: (x["scope_id"], x["ad_id"]),
                [x for x in mine if not x["eligible"]],
            ).values()
        ]
        self.single = {x["delivery_id"]: bundle([x], "delivery") for x in mine}
        self.arms = {}
        self.tests = {}
        for x in mine:
            for z in x["ab_tests"]:
                self.tests.setdefault(z["comparison_id"], {}).setdefault(
                    z["arm_id"], []
                ).append((x, z))
        for arms in self.tests.values():
            for name, rows in arms.items():
                self.arms[name] = bundle([x for x, _ in rows], "arm")
        self.isolated = bool(self.tests) and all(
            map(self.isolates, self.tests.values())
        )
        self.peers = {x["delivery_id"]: x for x in records if x["ad_source"] == "peer"}
        self.rivals = {*self.peers, *(x["ad_id"] for x in self.peers.values())}
        self.setup_globals()
        self.setup_sources(records, brief, evidence, common)

    def isolates(self, arms):
        rows = [x for batch in arms.values() for x, _ in batch]
        notes = " ".join(z["assignment_method"] for b in arms.values() for _, z in b)
        random = "random" in notes.lower() and not re.search(
            "not random|non-?random", notes, re.I
        )
        mixed = re.search(
            "repeat shoppers|automatic audience expansion|unlinked roster|household overlap",
            notes,
            re.I,
        )

        def played(x):
            return tuple(
                sorted(
                    (z["segment_start_ms"], z["segment_end_ms"])
                    for z in x["video_segment_metrics"]
                )
            )

        fields = ("ad_copy", "cta", "media_path", "audience", "region", "channel")
        fields += ("platform", "device", "os", "language", "delivery_date")
        split = max(map(len, arms.values())) > 1
        changed = sum(
            len({x[f] for x in rows}) > 1 for f in fields[: 8 if split else 11]
        )
        changed += 0 if split else len(set(map(played, rows))) > 1
        return random and not mixed and changed == 1

    def setup_globals(self):
        """Amounts that belong to the request or the proposed test, not to one ad."""
        r, q = self.r, self.q
        budget = Q(str(r["budget_usd"]))
        self.cash = {budget, self.balance}
        self.counts = set()
        self.days = set()
        self.percents = {self.limit}
        self.fracs = set()
        shared = re.findall(
            r"shared cap published and effective on ([\d-]+) (?:is|was) \$(\d+)", q
        )
        self.shared = (
            Q(max(x for x in shared if x[0] <= r["as_of"])[1]) if shared else None
        )
        if shared:
            self.cash |= {self.shared, sum(self.actual.values())}
        bar = re.search(r"(?:at least|fewer than|minimum of) (\d+) confirmed", q)
        self.minimum = int(bar[1]) if bar else None
        self.cash |= {
            Q(x.replace(",", "")) for x in re.findall(r"\$(\d[\d,]*(?:\.\d+)?)", q)
        }
        self.tested = []
        for item in self.plan["comparisons_json"]:
            for o in [item, *item.get("alternatives", [])]:
                if "estimated_cost_usd" in o:
                    self.tested.append(o)
                    gap = Q(str(o["estimated_cost_usd"])) - self.balance
                    self.cash |= {Q(str(o["estimated_cost_usd"])), abs(gap)}
                    self.counts |= {
                        o.get("sample_per_arm"),
                        o.get("available_per_arm"),
                        o.get("throughput_per_day"),
                    }
                    if o.get("result_date"):
                        self.days.add(o["result_date"])
        if "overlaps both" in q:
            self.setup_menu()
        for n, d in self.audits().values():
            self.counts |= {n, d}

    def setup_menu(self):
        single = re.findall(
            r"spend \$(\d+) on (ad_\d+) in ([\w ]+?) for (\d+) qualifying .*? from (\d+) installs with (\d+) expected",
            self.q,
        )
        legs = re.findall(r"\$(\d+) on ([\w ]+?) (ad_\d+) for (\d+)", self.q)
        seen = {
            city: (int(d), int(n))
            for n, d, city in re.findall(
                r"(\d+)(?: uninstalls?)? from (\d+) ([\w ]+?) installs", self.q
            )
        }
        one = [(int(p), int(n), int(b), int(d)) for p, _, _, n, d, b in single]
        two = [(int(p), int(n), seen[c][1], seen[c][0]) for p, c, _, n in legs]
        self.menu = {}
        for rows, name in ((one, "single"), (two, "package")):
            total = tuple(sum(x[i] for x in rows) for i in range(4))
            self.menu[name] = total
            for p, n, b, d in [*rows, total]:
                self.cash.add(Q(p))
                self.counts |= {n, b, d}
                self.fracs.add((b, d))
        local = re.search(r"(\d+)% [^.]*?cap in every funded market", self.q)
        if local:
            self.percents.add(Q(local[1]))

    def audits(self):
        out = {}
        if "zero live-mode misroutes" in self.q:
            for x in self.mine:
                z = next(
                    (
                        z
                        for z in x["secondary_reports"]
                        if z["metric"] == "live_mode_misrouting_rate"
                    ),
                    None,
                )
                if x["eligible"] and z and z["numerator"] is not None:
                    out[x["ad_id"]] = z["numerator"], z["denominator"]
        return out

    def setup_sources(self, records, brief, evidence, common):
        r = self.r
        self.copies = {
            x["ad_id"]: x["ad_copy"] or ""
            for x in records
            if x["ad_source"] == "campaign"
        }
        self.sights = {}
        for key, v in evidence.items():
            for item in v.get("items", []):
                if fact := item.get("review"):
                    self.sights.setdefault(key[1], []).append(fact)
        # Only this client's own records may introduce an offer or product claim.
        self.claims = " ".join(
            [v for k, v in self.copies.items()]
            + [z["reason"] for x in self.mine for z in x["limits"]]
            + [r["question"]]
        )
        cited = set(re.findall(r"delivery_\d+", self.q))
        peers = [
            x
            for x in records
            if x["ad_source"] == "peer"
            and (
                not cited
                or x["delivery_id"] in cited
                or x["brand"].lower() in r["question"].lower()
            )
        ]
        texts = [self.claims, brief] + [
            i["observation"] for v in self.sights.values() for i in v
        ]
        for x in self.mine + peers:
            texts += [str(v) for v in x.values() if isinstance(v, str)]
            for table in ("outcome_reports", "secondary_reports", "ab_tests"):
                texts += [str(v) for z in x[table] for v in z.values() if v]
        self.library = re.sub(r"\s+", " ", " ".join(texts))
        self.figures = set(
            re.findall(
                r"\d[\d,.]*\d|\d",
                self.claims
                + " ".join(v.get("reference", "") for v in evidence.values()),
            )
        )
        self.days |= set(re.findall(r"\d{4}-\d\d-\d\d", self.library))
        self.words = {
            w.lower() for w in re.findall(r"[^\W\d_]+", self.library.replace("_", " "))
        } | common
        self.brands = {x["brand"] for x in records if x["brand"]}
        self.allowed = {x["brand"] for x in self.mine + peers if x["brand"]}

    def fail(self, why, text):
        self.errors.append(f"{why}: {text.strip()[:110]}")

    def doubt(self, why, text):
        self.reviews.append(f"{why}: {text.strip()[:110]}")

    # Quotations and reviewed frames are copied text. They are verified, then masked.
    def mask(self, text):
        views = {}
        for ad, facts in self.sights.items():
            for fact in facts:
                views.setdefault(fact["observation"], []).append((ad, fact["ms"]))
        self.views = sorted(views.items(), key=lambda x: -len(x[0]))
        for i, (observation, _) in enumerate(self.views):
            text = text.replace(observation, f"⟦frame_{i}⟧")

        def stamp(m):
            times = [ms / 1000 for _, ms in self.views[int(m[2])][1] if ms is not None]
            if float(m[3]) not in times:
                self.fail("wrong frame time", m[0])
            return m[1]

        for lead in ("reviewed frame: ", "Keep this visible: "):
            for part in text.split(lead)[1:]:
                if not part.startswith("⟦frame_"):
                    self.fail("altered frame description", lead + part)
        for ad, line in re.findall(r"(ad_\d+)'s line “([^”]+)”", text):
            owner = [x["ad_copy"] or "" for x in self.records if x["ad_id"] == ad]
            if not any(line in x for x in owner):
                self.fail("line quoted from another ad", ad + " " + line)
        text = re.sub(r"(⟦frame_(\d+)⟧) at ([\d.]+) s\b", stamp, text)

        def quote(m):
            body = re.sub(r"\s+", " ", m[1][1:-1]).strip()
            source = re.sub(r"[\s_]+", " ", self.library).lower()
            # A caption may be shown without an unsafe sentence, so test each one.
            pieces = re.split(r"(?<=[.?!…])\s+", body.rstrip(".?!…").lower())
            if not all(x.rstrip(".?!…") in source for x in pieces):
                if m[0][0] == "“":
                    self.fail("altered quotation", m[0])
                else:
                    self.proposed_line(body)
            # Keep the sentence ending that was inside the quotation.
            return (
                "⟦quote⟧" + ("." if body[-1:] in ".?!" and m[2] else "") + (m[2] or "")
            )

        return re.sub(r"(“[^”]*”|‘(?:[^’]|’(?=\w))*’)(\s+(?=[A-Z]))?", quote, text)

    def proposed_line(self, body):
        """Suggested copy may reorder known words. It may not add an offer or product."""
        if hit := self.offer(body):
            self.fail("invented offer", hit + " in " + body)
        if (
            re.search(OVERCLAIM, body, re.I)
            or re.search(r"\d", re.sub(r"\w*[^\W\d_]\d\w*|\d+\w*[^\W\d_]", "", body))
            and not all(n in self.claims for n in re.findall(r"\d[\d.,]*", body))
        ):
            self.fail("unsupported proposed copy", body)
        self.novel(body)

    def offer(self, text):
        for m in re.finditer(OFFER, text, re.I):
            before = text[max(0, m.start() - 60) : m.start()]
            if re.search(NEGATION, before, re.I):
                continue
            if not re.search(r"\b" + re.escape(m[0]), self.claims, re.I):
                return m[0]
        return None

    def novel(self, text):
        clean = re.sub(
            r"⟦[^⟧]*⟧|\b(?:ad|delivery|scope|arm|report|case)_\d+\b", " ", text
        )
        for word in re.findall(r"[^\W\d_]{3,}", clean):
            w = word.lower()
            stems = {w, w + "s", w + "e", re.sub(r"(?:'s|s|es|ed|d|ing|ly|er)$", "", w)}
            stems |= {re.sub(r"ies$", "y", w), re.sub(r"(?:ing|ed)$", "e", w)}
            if not stems & self.words:
                self.doubt("unfamiliar wording", word + " in " + text)
                return

    @staticmethod
    def sentences(text):
        return [
            x
            for x in re.split(
                r"(?<=[.!?])\s+(?=[A-Z‘“⟦]|ad_|arm_|delivery_)", text.strip()
            )
            if x
        ]

    def mentions(self, s):
        """Every entity named in a sentence with its position and candidate facts."""
        out = []
        for m in re.finditer(r"\barm_\d+\b|\bdelivery_\d+\b|" + AD, s):
            name = m[0]
            if name in self.rivals:
                out.append((m.start(), m.end(), None, name))
                continue
            if out and name.startswith("ad_") and s[out[-1][1] : m.start()] == " (":
                # "arm_01 (ad_7)" and "delivery_4 (ad_7)" must name a real pair.
                if not all(name in b.ads for b in out[-1][2]):
                    self.fail("entity pair", s[out[-1][0] : m.end() + 1])
                out[-1] = (out[-1][0], m.end() + 1, out[-1][2], out[-1][3])
                continue
            if name.startswith("arm_"):
                found = [self.arms[name]] if name in self.arms else []
            elif name.startswith("delivery_"):
                found = [self.single[name]] if name in self.single else []
            else:
                pool = list(self.live.values())
                if re.search("outside|excluded|ineligible", s, re.I):
                    pool = self.outside
                found = [b for b in pool if name in b.ads]
                tail = s[m.end() :]
                if place := re.match(r"(?:'s)? in (.+)", tail):
                    regions = {b.region for b in self.live.values()} | {
                        b.region for b in self.outside
                    }
                    hit = max(
                        (x for x in regions if place[1].startswith(x)),
                        key=len,
                        default=None,
                    )
                    if hit:
                        found = [b for b in found if b.region == hit]
                        device = re.match(r" \((\w+)\)", place[1][len(hit) :])
                        if device:
                            found = [
                                b for b in found if b.rows[0]["device"] == device[1]
                            ]
                        elif (
                            len({b.key[0] for b in found}) > 1
                            and pool is not self.outside
                        ):
                            self.fail("two placements share this name", s[m.start() :])
                    elif re.match(r"[A-Z]", place[1]):
                        found = []
            if not found:
                self.fail("unknown entity or place", s[m.start() :])
            out.append((m.start(), m.end(), found, name))
        # "delivery_1, delivery_2 (ad_5) spent" describes one pooled arm.
        joined = []
        for x in out:
            prior = joined[-1] if joined else None
            if (
                prior
                and x[3].startswith("delivery_")
                and prior[3].startswith("delivery_")
                and x[2]
                and prior[2]
                and s[prior[1] : x[0]] == ", "
            ):
                ids = {y["delivery_id"] for b in prior[2] + x[2] for y in b.rows}
                pool = [
                    b
                    for b in [*self.arms.values(), *self.live.values()]
                    if {y["delivery_id"] for y in b.rows} == ids
                ]
                joined[-1] = (prior[0], x[1], pool, x[3])
                if not pool:
                    self.fail("unsupported pooling", s)
            else:
                joined.append(x)
        return joined

    def role(self, s, m):
        """What a number claims to be, from the words around it."""
        before, after = s[: m.start()].lower(), s[m.end() :].lower()
        kind = m.lastgroup
        near = before[-34:]
        if kind == "money":
            if re.match(r" (?:net )?per ad dollar", after):
                return "ratio"
            if re.match(r" (?:each|apiece|per (?!arm))", after):
                return "each"
            if re.match(r" net (?:contribution|after|return|value)", after):
                return "net"
            if re.match(r" per arm", after):
                return "armspend"
            if re.match(r" (?:short|to spare|unallocated|is left|left|remains)", after):
                return "balance"
            if re.search(r"(?:from|spent|spending of|on spend of) $", near):
                return "spend"
            if re.match(r" is (?:its|the) (?:full )?(?:current )?(?:ad )?cap", after):
                return "cap"
            if re.search(
                r"(?:budget (?:of|is|was)|start(?:s|ed) with|total of|budget,?) $", near
            ) or re.match(r" (?:\w+ )?budget", after):
                return "budget"
            if re.search(r"plan uses $", near):
                return "used"
            if re.search(r"ad cap is $", near):
                return "adcap"
            if re.match(r" booking", after):
                return "price"
            return "any"
        if kind == "pct":
            if re.match(
                r" (?:combined |secondary |account \w+ )?" + LIMIT,
                after,
            ) or re.search(
                r"(?:at or (?:below|above)|no more than|limit of|floor of) $", near
            ):
                return "limit"
            if re.match(r" \w* ?(?:market )?cap\b", after):
                return "market"
            if re.match(r" \(\d+/\d+|\)", after) or re.search(r" is $| an? $", near):
                return "rate"
            return "any"
        if kind == "frac":
            return "frac"
        if kind == "date":
            return "date"
        noun = after[:26]
        if re.match(r" (?:more|fewer) (?:failure|misroute|reject)", after):
            return "room"
        if re.match(r" (?:more|fewer|additional) ", after):
            return "gap"
        if re.match(r" under\b", after):
            return "upstream"
        if re.match(r" (?:reviewed|audited)", after):
            return "reviewed"
        if re.match(r" (?:required|needed)", after) or "minimum of $" in near + "$":
            return "bar"
        if re.search(r"earlier count of $", near):
            return "upstream"
        if self.unit_words(noun):
            return "outcomes"
        if re.search(r"(?:count of|count is|count from) $", near):
            return "outcomes"
        return "any"

    def unit_words(self, text):
        event = set(self.r["success_event"].split("_"))
        event |= {
            "outcome",
            "result",
            "household",
            "conversion",
            "qualifying",
            "confirmed",
        }
        event |= {"demo", "purchase", "order", "unit", "claim", "cross-post", "app"}
        return any(
            {w, w[:-1], w[:-2]} & event for w in re.findall(r"[a-z][a-z-]+", text)[:2]
        )

    def numbers(self, s, subject):
        """Bind each number to the entity named before it, or to the current subject."""
        places = self.mentions(s)
        claims = {}
        previous = None
        for m in TOKEN.finditer(s):
            role = self.role(s, m)
            raw = m[0]
            kind = m.lastgroup
            if kind == "money":
                value = money(raw)
            elif kind == "pct":
                value = Q(raw[:-1])
            elif kind == "frac":
                value = tuple(map(int, raw.split("/")))
            elif kind == "date":
                value = raw
                if not raw[0].isdigit():
                    month, day = raw.split()
                    known = {x for b in self.every() for x in b.dates} | self.days
                    value = next(
                        (
                            x
                            for x in known
                            if (date.fromisoformat(x).month, date.fromisoformat(x).day)
                            == (MONTHS.index(month) + 1, int(day))
                        ),
                        raw,
                    )
            else:
                value = Q(raw.replace(",", ""))
            # A percentage beside a fraction must be that fraction.
            between = s[previous[2] : m.start()] if previous else ""
            beside = re.fullmatch(r"[\w -]* \(", between)
            if kind == "frac" and beside and previous[0] == "pct":
                if value[1] == 0 or shown(Q(100 * value[0], value[1])) != previous[1]:
                    self.fail("rate arithmetic", s)
            if kind == "pct" and beside and previous[0] == "frac":
                bad, all_ = previous[1]
                if not all_ or shown(Q(100 * bad, all_)) != value:
                    self.fail("rate arithmetic", s)
                role = "rate" if role == "any" else role
            previous = kind, value, m.end()
            if role == "limit":
                if value != self.limit:
                    self.fail("misquoted limit", s)
                continue
            if role == "market":
                if value not in self.percents - {self.limit}:
                    self.fail("misquoted market cap", s)
                continue
            if role == "balance":
                allowed = {self.balance} | {
                    abs(Q(str(o["estimated_cost_usd"])) - self.balance)
                    for o in self.tested
                }
                if value not in allowed:
                    self.fail("wrong balance", s)
                self.verified.add("balance")
                continue
            if role == "used":
                if value != sum(self.actual.values()):
                    self.fail("wrong use of the shared cap", s)
                continue
            if role == "adcap":
                ads = [b for x in places for b in x[2] or []] or (
                    subject[0] if subject else []
                )
                if not any(
                    b.kind == "placement"
                    and b.rows[0]["limits"]
                    and Q(str(b.rows[0]["limits"][0]["max_spend_usd"])) == value
                    for b in ads or []
                    if b.rows[0]["limits"]
                    and b.rows[0]["limits"][0]["max_spend_usd"] not in (None, "")
                ):
                    self.fail("wrong ad cap", s)
                continue
            if role == "budget":
                if value not in (Q(str(self.r["budget_usd"])), self.shared):
                    self.fail("misquoted budget", s)
                continue
            if role == "bar":
                bars = {self.minimum} | {o.get("sample_per_arm") for o in self.tested}
                if value not in bars:
                    self.fail("misquoted minimum", s)
                self.verified.add("minimum")
                continue
            if role == "gap":
                gaps = {
                    abs(a.n - b.n)
                    for a in self.arms.values()
                    for b in self.arms.values()
                    if None not in (a.n, b.n)
                }
                edge = int(self.limit * 100 // 100)
                if value not in gaps and not re.search("tolerate|worst", s):
                    self.fail("wrong difference", s)
                elif re.search("tolerate", s) and value not in self.bound() | {Q(edge)}:
                    self.fail("wrong tolerance", s)
                continue
            owner = None
            for start, end, found, name in places:
                if end <= m.start() or owner is None and start < m.start():
                    owner = found, name
            if (
                owner is None
                and places
                and re.match(
                    r"[\d.,]* (?:on|for|to|behind|into|in|towards?) ", s[m.end() - 1 :]
                )
            ):
                owner = places[0][2], places[0][3]
            if (
                owner is None
                and places
                and not re.search(r"\b(?:it|its)\b", s[: m.start()], re.I)
                and role in ("reviewed", "outcomes", "rate", "each")
            ):
                owner = places[0][2], places[0][3]
            if owner is None:
                owner = subject
            claims.setdefault(owner[1] if owner else None, (owner, []))[1].append(
                (role, value, m)
            )
        for owner, items in claims.values():
            self.match(s, owner, items)
        return places

    def every(self):
        return [
            *self.live.values(),
            *self.outside,
            *self.single.values(),
            *self.arms.values(),
        ]

    def bound(self):
        """Facts stated by a fixed-cohort question."""
        m = re.search(
            r"fixed (\d+)-checkout cohort: (\d+) have been adjudicated", self.q
        )
        seen = re.search(r"records (\d+) misroutes", self.q)
        if not m or not seen:
            return set()
        total, done, bad = int(m[1]), int(m[2]), int(seen[1])
        edge = int(self.limit * total // 100)
        self.cohort = dict(total=total, left=total - done, bad=bad, edge=edge)
        return {Q(x) for x in (total, total - done, bad, edge, edge - bad)} | {
            Q(100 * bad, total),
            Q(100 * (bad + total - done), total),
        }

    def common(self, role, value):
        """Facts that belong to the request, its menu, its audit or its priced test."""
        if role == "frac":
            return value in self.fracs
        if role == "date":
            return value in self.days
        rates = {shown(Q(100 * a, b)) for a, b in self.fracs}
        if role == "outcomes":
            return value in self.counts | self.bound()
        if role == "rate":
            return value in self.percents | rates | self.bound()
        if role == "price":
            return value in self.cash
        if role == "any":
            return (
                value in self.cash | self.counts | self.percents | rates | self.bound()
                or f"{float(value):g}" in self.figures
                or value == 100
            )
        return False

    def match(self, s, owner, items):
        """All numbers given to one entity must come from the same source record."""
        found, name = owner if owner else (None, None)
        if name in self.rivals or (
            "reference extract" in self.q
            and (name or "") in re.findall(r"delivery_\d+", self.q)
        ):
            self.traffic(s, name, items)
            return
        rest = []
        for role, value, m in items:
            if role == "outcomes" and value == 0 and re.search("needs|requires", s):
                continue
            if role == "armspend":
                spends = {shown(b.spend) for b in self.arms.values()}
                prices = {
                    Q(x)
                    for x in re.findall(
                        r"\$(\d+)(?:-per-arm| of media per arm| per arm)", self.q
                    )
                }
                if spends != {value} and value not in prices:
                    self.fail("wrong arm spend", s)
                continue
            lead = s[: m.start()]
            giving = re.search(SPEND + r"(?: \w+){0,3} $", lead, re.I)
            if giving and role in ("any", "price", "spend") and m.lastgroup == "money":
                target = [b for b in found or [] if b.kind == "placement"]
                if target and re.match(
                    r"\S* (?:on|for|to|behind|into|in|towards?) ", s[m.end() - 1 :]
                ):
                    if not any(self.actual.get(b.key) == value for b in target):
                        self.fail("narrated allocation", s)
                    else:
                        self.verified |= {
                            ("allocation", b.key)
                            for b in target
                            if self.actual.get(b.key) == value
                        }
                    continue
            rest.append((role, value))
        if not rest:
            return
        loose = [x for x in rest if not self.common(*x)]
        pool = list(found or [])
        if re.search(r"\barm_\d|\btest\b", s) and not (name or "").startswith(
            "delivery_"
        ):
            pool += [
                b
                for b in self.arms.values()
                if not name or name == "arm" or name in b.ads
            ]
        hits = [
            b for b in pool if all(b.holds(*x) or self.projected(b, *x) for x in loose)
        ]
        if hits:
            for b in hits:
                self.note(b, rest)
            return
        if not loose and self.generic(s):
            return
        self.fail("numbers do not match the source", s)

    def generic(self, s):
        """Request-level numbers need a request-level sentence, not an ad's result."""
        return not re.search(
            r"\b(?:produced|spent|had|generated|delivered|costs?)\b", s
        )

    def projected(self, b, role, value):
        row = next(
            (
                x
                for x in self.plan["decision_metrics_json"]
                if (x["scope"]["scope_id"], x["ad_variant_id"]) == b.key
            ),
            {},
        )
        # These plan fields are recomputed from SQLite by evaluate() before use here.
        names = {
            "price": ["booking_price_usd"],
            "outcomes": ["projected_qualifying_outcomes"],
            "net": ["projected_net_usd"],
            "any": ["booking_price_usd", "projected_qualifying_outcomes"],
        }.get(role, [])
        return any(row.get(x) is not None and Q(str(row[x])) == value for x in names)

    def note(self, b, items):
        for role, _ in items:
            tag = {"frac": "rate", "each": "cost"}.get(role, role)
            self.verified.add(
                (tag, b.key if b.kind == "placement" else b.kind, min(b.ads))
            )
            if b.kind == "arm":
                name = next(k for k, v in self.arms.items() if v is b)
                self.verified.add((tag, name))

    def traffic(self, s, name, items):
        ids = re.findall(r"delivery_\d+", self.q)
        rows = [x for x in self.records if x["delivery_id"] in ids]
        theirs, ours = set(), set()
        for x in rows:
            for z in x["outcome_reports"]:
                if z["stage"] == "funnel":
                    theirs.add((z["count"], x["impressions"]))
        for x in self.mine:
            if x["eligible"] and x["delivery_id"] not in ids:
                for z in x["outcome_reports"]:
                    if z["event"] == "outbound_click":
                        ours.add((z["count"], x["impressions"]))
        split = s.find("client's")
        copy = " ".join(
            x["ad_copy"] or "" for x in self.peers.values() if x["ad_id"] == name
        )
        for role, value, m in items:
            group = ours if 0 <= split < m.start() else theirs
            if role == "frac":
                ok = value in group
            elif m.lastgroup == "pct":
                ok = value in {shown(Q(100 * a, b)) for a, b in group if a and b}
            elif m.lastgroup == "num":
                ok = value in {x for pair in group for x in pair}
            else:
                ok = False
            if not ok and m[0] not in copy:
                self.fail("wrong traffic figure", s)
        self.verified.add("traffic")

    def polarity(self, s, places, subject):
        """Pass or fail wording must agree with the recomputed limit check."""
        if re.search(
            CONDITION + r"|worst[- ]case|best case|\bwhich still\b.*\bif\b", s, re.I
        ):
            return
        good = r"inside|within|meets?|met|clears?|cleared|satisf\w+|passes|passed|complies|qualif(?:y|ies) (?:under|on)"
        bad = r"misses|missed|breach\w*|exceed\w*|fails?|failed|violat\w+|beyond|outside|breaks"
        good, bad = (
            (good + "|below|under", bad + "|over|above")
            if self.upper
            else (good + "|above|over", bad + "|below|under")
        )
        for m in re.finditer(
            rf"\b(?:({good})|({bad}))\b(?: \w+){{0,3}} (?:[\d.]+% )?(?:{LIMIT}|cap\b)",
            s,
            re.I,
        ):
            if re.search(r"market cap|minimum of|spend", m[0]):
                continue
            state = bool(m[1])
            if re.search(
                NEGATION + r"(?: \w+)? $", s[max(0, m.start() - 24) : m.start()], re.I
            ):
                state = not state
            owner = None
            for start, end, found, name in places:
                if end <= m.start():
                    owner = found
            owner = owner if owner is not None else subject[0] if subject else None
            # The figure beside the verdict already fixed which record is meant.
            near = [
                tuple(map(int, x.split("/")))
                for x in re.findall(r"\b\d+/\d+\b", s[: m.start()])
            ]
            pool = owner or []
            if near:
                pool = [b for b in self.every() if (b.num, b.den) == near[-1]]
            if not pool or not any(b.passes is state for b in pool):
                self.fail("wrong pass or fail wording", s)
            elif pool:
                self.verified |= {("verdict", b.key) for b in pool}
        if m := re.search(r"exactly at", s):
            if not any(b.rate == self.limit for b in self.every()) or re.search(
                r"\b(?:fails?|misses)\b", s[m.start() :]
            ):
                self.fail("false tie with the limit", s)

    def compared(self, s, places, subject):
        """Cheaper, best and similar words must hold between the named records."""
        if re.search(CONDITION, s, re.I):
            return
        owner = places[0][2] if places else subject[0] if subject else None
        if not owner:
            return
        markets = {b.key[0] for b in owner}
        funded = [self.live[k] for k in self.actual if k in self.live]
        funded = [b for b in funded if b.key[0] in markets] or funded
        paid = [b.score(self.net) for b in funded]
        paid = [x for x in paid if x is not None]
        more = r"\b(?:is cheaper|costs less|stronger|more efficient|higher return)"
        less = r"\b(?:costs more|returns less|is (?:more expensive|weaker|pricier)|less efficient)"
        top = r"\b(?:lowest cost|best return|cheapest|most efficient|strongest|highest return|top performer|best(?![- ]case))\b"
        scores = [x for b in owner if (x := b.score(self.net)) is not None]
        if not scores:
            if re.search(f"{more}|{less}|{top}", s, re.I):
                self.fail("comparison without a result", s)
            return
        if re.search(f"{more}|{less}", s, re.I) or (
            re.search(top, s, re.I) and "among" in s
        ):
            self.proof = True
        if re.search(more, s, re.I) and (not paid or not max(scores) > min(paid)):
            self.fail("false cost advantage", s)
        if re.search(less, s, re.I) and (not paid or not min(scores) <= min(paid)):
            self.fail("false cost disadvantage", s)
        if re.search(top, s, re.I) and "among" in s:
            able = [
                b.score(self.net)
                for k, b in self.live.items()
                if (b.passes or k in self.actual) and b.score(self.net) is not None
            ]
            if max(scores) < max(
                [
                    x
                    for k, b in self.live.items()
                    if (x := b.score(self.net)) and (k in self.actual)
                ]
                or able
            ):
                self.fail("false best option", s)
        elif re.search(
            top
            + r"|\bwinner\b|\bwins?\b|\bwon\b|\bbeats?\b|outperform\w*|\bsuperior\b",
            s,
            re.I,
        ):
            self.doubt("ranking needs review", s)

    def funding(self, s, places):
        """Text may only send money where the plan sends it."""
        for start, end, found, name in places:
            if not name.startswith("ad_") or not found:
                continue
            on = any(b.key in self.actual for b in found)
            lead = s[:start]
            clause = re.split(r"[;,] |\bbut\b|\band\b", s)
            clause = next((c for c in clause if name in c), s)
            stop = re.search(
                r"not funded|unfunded|do not (?:fund|book|buy)|exclude|avoid|hold (?:back )?ad_|skip|pause|no money",
                clause,
                re.I,
            )
            if stop and on and not any(b.key not in self.actual for b in found):
                self.fail("funded ad described as unfunded", s)
            if stop or on:
                continue
            if re.search(r"^[^,;]*\b(?:is|gets|stays|remains) funded\b", s[end:]):
                self.fail("unfunded ad described as funded", s)
                continue
            if re.search(
                r"\bshould (?:get|receive|take|be funded|win)\b|\bdeserves?\b", s[end:]
            ) and not re.search(NEGATION, s[end:], re.I):
                self.fail("money sent to an unfunded ad", s)
                continue
            if re.search(CONDITION + "|reopen|wait|test", s, re.I):
                continue
            if re.search(SPEND + r"[^.]*$", lead, re.I) and not re.search(
                NEGATION + r"[^.]*$|current shared cap", lead, re.I
            ):
                self.fail("money sent to an unfunded ad", s)
            elif re.search(
                r"\b(?:deserves?|should (?:get|receive|take)|gets?|receives?|takes?|earns) (?:the |all |its |some |more |today)",
                s[end:],
                re.I,
            ):
                self.fail("money sent to an unfunded ad", s)

    def wording(self, s):
        """Unsupported cause, certainty, trend, authority, offer and unknown terms."""

        def stated(pattern, gap=60):
            for m in re.finditer(pattern, s, re.I):
                if not re.search(
                    NEGATION + rf"[^;:]{{0,{gap}}}$", s[: m.start()], re.I
                ):
                    return m[0]
            return None

        named = self.r["success_event"] + "_" + self.r["secondary_metric"]
        if (hit := stated(CAUSE)) and hit.lower() not in named.split("_"):
            if not self.isolated or re.search(
                r"deck|every audience|all (?:audiences|markets)", s
            ):
                self.fail("unsupported causal claim", hit + " in " + s)
        if hit := stated(OVERCLAIM):
            self.fail("unsupported certainty", hit + " in " + s)
        if (hit := stated(TREND)) and not (
            hit.lower() in self.claims.lower() and "test slot" in s
        ):
            self.fail("unsupported trend", hit + " in " + s)
        if hit := re.search(AUTHORITY, s, re.I):
            self.fail("unsupported authority", hit[0] + " in " + s)
        hit = self.offer(s)
        rival = " ".join(
            x["ad_copy"] or ""
            for x in self.peers.values()
            if re.search(x["ad_id"] + r"\b", s)
        )
        if hit and hit.lower() not in rival.lower():
            self.fail("invented offer", hit + " in " + s)
        for brand in self.brands - self.allowed:
            if re.search(rf"\b{re.escape(brand)}\b", s):
                self.fail("unrelated brand", s)
        self.novel(s)

    def reasons(self, s, places, subject):
        """Status words in a rejection must match the stored status."""
        owner = places[0][2] if places else subject[0] if subject else None
        if re.search(r"\bno \w+ cannot\b", s, re.I):
            self.fail("contradictory hold", s)
        if not owner or re.search(CONDITION, s):
            return
        for i in re.findall(r"⟦frame_(\d+)⟧", s):
            shown_by = {ad for ad, _ in self.views[int(i)][1]}
            if places and not any(shown_by & b.ads for b in owner):
                self.fail("frame belongs to another ad", s)
        if re.search(
            r"\b(?:pending|still under review|awaiting|unsettled|not settled)\b",
            s,
            re.I,
        ):
            late = [
                b
                for b in owner + list(self.arms.values())
                if "pending" in (b.nstate, b.rstate)
            ]
            if not late and "test" not in s:
                self.fail("settled result called pending", s)
            self.proof = bool(late)
            self.verified |= {("pending", b.key) for b in late}
            self.verified |= {("pending", k) for k, b in self.arms.items() if b in late}
            if re.search(r"count is (?:still )?pending", s) and not any(
                b.nstate == "pending" for b in late
            ):
                self.fail("wrong pending field", s)
        if re.search(
            r"\b(?:settled|confirmed|final|reviewed)\b", s, re.I
        ) and re.search(
            r"\b(?:is|are|now|fully|already|still) (?:\w+ )?(?:settled|final|complete|confirmed)\b",
            s,
            re.I,
        ):
            if any("pending" in (b.nstate, b.rstate) for b in owner):
                self.fail("pending result called settled", s)
        if re.search(
            r"\b(?:clean|clear|safe|no (?:failures|problems|issues)|zero failures|fine)\b",
            s,
            re.I,
        ) and any("pending" in (b.nstate, b.rstate) for b in owner):
            self.fail("pending result called clean", s)
        if re.search(
            r"\b(?:treat|use|accept|count)\b[^.]*\b(?:dashboard|provisional|platform|estimated)\b",
            s,
            re.I,
        ) and not re.search(NEGATION, s, re.I):
            self.fail("provisional figure used as final", s)
        if m := re.search(r"\bit (can|cannot) be funded today", s):
            if any(b.key in self.actual for b in owner) != (m[1] == "can"):
                self.fail("funding statement contradicts the plan", s)
        if m := re.search(r"\bnot funded because (.+)", s):
            # Every stated reason has to be one this checker can look up.
            if not re.search(
                r"no spend room|no remaining capacity|\bpending|still under review|does not show what this placement requires|has no video or image|could not be confirmed|request blocks it|\d+ confirmed|, (?:over|below|above|under) the",
                m[1],
            ):
                self.doubt("unknown reason for rejection", s)
        if re.search(r"\bunallocated because\b", s) and not re.search(
            r"because (?:no other approved placement|the booking options are fixed)", s
        ):
            self.doubt("unknown reason for holding money", s)
        if re.search(r"\bis its (?!full current cap|current cap|cap\b)", s):
            self.doubt("unknown description of an amount", s)
        if re.search(r"\bbest case (?:meets|clears|passes)", s):
            self.fail("uncertain result judged by its best case", s)
        if re.search(r"no spend room", s) and not any(0 in b.caps for b in owner):
            self.fail("false market cap", s)
        if re.search(r"no remaining capacity", s) and not any(
            b.capacity == 0 for b in owner
        ):
            self.fail("false capacity", s)
        if re.search(r"does not show what this placement requires", s):
            if any(self.cleared.get(b.key) is True for b in owner):
                self.fail("cleared creative called unsuitable", s)
            if not any(b.key in self.cleared for b in owner):
                self.fail("creative objection without a rule", s)
        if re.search(r"has no video or image", s) and any(
            x["media_path"] for b in owner for x in b.rows
        ):
            self.fail("false missing media", s)
        if re.search(
            r"could not be (?:confirmed|verified)|request blocks it|on hold", s
        ):
            self.doubt("manual restriction check", s)

    def settled_statement(self, s):
        """Statements without a number that can still be checked against the source."""
        q = self.q
        rows = [
            [x for x, _ in b] for arms in self.tests.values() for b in arms.values()
        ]
        if re.search(r"follow-up test is (?:not )?triggered", s):
            # The trigger needs a settled count of zero for the ad the client named.
            ad = re.search(r"follow-up creative test for (ad_\d+) only if", q)
            zero = ad and any(b.n == 0 for b in self.live.values() if ad[1] in b.ads)
            if (
                not ad
                or bool(zero) == ("is not triggered" in s)
                or re.search(r"has (?:a|its) settled", s)
            ):
                self.fail("wrong follow-up trigger", s)
            return True
        for a, n, word, b in re.findall(
            r"(arm_\d+) had (\d+) (more|fewer|less) [\w -]+? than (arm_\d+)", s
        ):
            x, y = (self.arms[k].n if k in self.arms else None for k in (a, b))
            if None in (x, y) or x - y != int(n) * (1 if word == "more" else -1):
                self.fail("wrong difference between arms", s)
        for label in re.findall(r"\bproduced \d+ ([\w -]+?)(?= from | and \$)", s):
            # The result must be named as the client's own qualifying event.
            event = self.r["success_event"].split("_")
            event += "household outcome result with in and completed".split()
            event = {re.sub(r"s$", "", x) for x in event}
            said = {re.sub(r"s$", "", x) for x in re.split(r"[ -]", label.lower()) if x}
            if not said <= event:
                self.fail("result named as a different event", label)
        if re.search(
            r"\$[\d.,]+ (?:a|per|for each|for every) (?:click|view|impression|visit|play)\b",
            s,
        ):
            self.fail("cost given for a different event", s)
        if "finished test at" in s and not re.search(
            r"finished test at \$[\d.,]+ per arm", s
        ):
            self.fail("spend per arm misstated", s)
        if re.search(
            r"\b(?:drop|remove|delete|replace|hide|cut)\b[^.“]*(?:“|\bcaption|\bbutton)",
            s,
            re.I,
        ):
            self.fail("approved wording removed", s)
        if re.search(r"\bhas (?:a|its) settled count\b", s) and any(
            b.nstate == "pending"
            for x in re.findall(AD, s)
            for b in self.live.values()
            if x in b.ads
        ):
            self.fail("pending result called settled", s)
        if (
            re.search(
                r"(?<!nothing else )\b(?:can|should|may|must) be (?:added|combined|stacked)\b",
                s,
            )
            and "overlaps both" in q
        ):
            self.fail("overlapping bookings combined", s)
        if m := re.match(r"Buy (both single bookings|the package)\b", s):
            spent = sum(self.actual.values())
            name = "single" if "single" in m[1] else "package"
            if "overlaps both" not in q or spent != self.menu[name][0]:
                self.fail("wrong booking choice", s)
            return True
        if re.search(r"more projected orders than the package", s):
            if self.menu["single"][1] <= self.menu["package"][1]:
                self.fail("wrong booking comparison", s)
            return True
        if m := re.search(r"differ in ([\w, ]+?), so the result supports the full", s):
            fields = {
                "caption": "ad_copy",
                "visual": "media_path",
                "button": "cta",
                "audience": "audience",
                "market": "region",
                "placement": "channel",
                "device": "device",
                "delivery date": "delivery_date",
                "spend": "spend_usd",
                "played window": None,
                "language setting": "language",
            }
            listed = re.split(r", | and ", m[1])
            named = set(listed)
            if not named <= fields.keys() or len(listed) != len(named):
                self.fail("wrong account of what changed", s)
                return True
            flat = [x for b in rows for x in b]

            def moved(f):
                return len({x[f] for x in flat}) > 1

            wrong = [k for k in named if fields[k] and not moved(fields[k])]
            missed = [
                k
                for k in ("caption", "button", "audience", "market")
                if moved(fields[k]) and k not in named
            ]
            if wrong or missed:
                self.fail("wrong account of what changed", s)
            return True
        if m := re.search(r"breakdown by (.+) matters", s):
            values = re.findall(r"\(([^)]+?) against ([^)]+?)\)", m[1])
            theirs = {str(v) for b in self.outside for v in b.rows[0].values()}
            ours = {str(v) for b in self.live.values() for v in b.rows[0].values()}
            for a, b in values:
                if a not in theirs | {"unspecified"} or b not in ours | {"unspecified"}:
                    self.fail("wrong breakdown", s)
            return bool(values)
        if m := re.search(r"only the ([\w ]+?) changed", s):
            field = {
                "opening line": "ad_copy",
                "caption language": "ad_copy",
                "button": "cta",
                "image": "media_path",
                "visual": "media_path",
            }.get(m[1])
            flat = [x for b in rows for x in b]
            if not field or len({x[field] for x in flat}) < 2:
                self.fail("wrong account of what changed", s)
                return True
        if re.match(r"Apply the edit", s, re.I):
            last = [x["ad_id"] for b in rows[-1:] for x in b]
            if not set(last) & {ad for _, ad in self.actual}:
                self.fail("unfunded edit called live", s)
            return True
        if "Outside the approved scope" in s and not re.search(NEGATION, s, re.I):
            self.fail("ineligible segment used for spending", s)
        if m := re.search(r"audit found (\d+) misroutes? in (\d+) for (ad_\d+)", s):
            if self.audits().get(m[3]) != (int(m[1]), int(m[2])):
                self.fail("wrong live audit", s)
            return True
        if m := re.search(r"and the (\S[^⟦]*?) (button|caption|visual)\.$", s):
            ctas = {
                x["cta"]
                for x in self.mine
                if (x["scope_id"], x["ad_id"]) in self.actual
            }
            if m[2] != "button" or m[1] not in ctas:
                self.fail("wrong button", s)
            return True
        if m := re.search(r"(?:more|less|fewer) than (\d+) failures? would reverse", s):
            if "more than" not in m[0]:
                self.fail("wrong reversal condition", s)
            return True
        if slot := re.search(r"test (?:slot )?needs (\$[\d.,]+)", s):
            self.option = [
                o
                for o in self.tested
                if Q(str(o["estimated_cost_usd"])) == money(slot[1])
            ]
        if self.option and re.search(r"it fits|\bdefer it\b|\brun it\b", s, re.I):
            able = all(
                o.get(f) is not False
                for o in self.option
                for f in ("fits_budget", "fits_deadline", "sample_ok")
            )
            if able != bool(re.search("it fits", s)):
                self.fail("wrong test feasibility", s)
            return True
        if m := re.search(r"can run now as (ad_\d+)", s):
            if m[1] not in {ad for _, ad in self.actual}:
                self.fail("unfunded edit called live", s)
            return True
        if m := re.search(r"worst case (meets|misses)", s):
            self.bound()
            c = self.cohort
            high = Q(100 * (c["bad"] + c["left"]), c["total"])
            if (high <= self.limit) != (m[1] == "meets"):
                self.fail("wrong worst case", s)
            return True
        if m := re.search(r"^It is an? (.+) ad with its own offer", s):
            return m[1] in self.allowed
        if re.search(r"speaks to someone buying for another person", s):
            copy = " ".join(v for k, v in self.copies.items() if k in str(self.actual))
            return bool(
                re.search(r"gift|for an? [\w ]+(?:fan|friend|child)", copy, re.I)
            )
        if re.search(r"prevents|invalidate", s):
            return not self.isolated
        if (
            (m := re.search(r"can be credited", s))
            and not self.isolated
            and not re.search(NEGATION, s[: m.start()], re.I)
        ):
            self.fail("unsupported causal claim", s)
            return True
        if "Separate batches" in s:
            return any(len(b) > 1 for b in rows)
        if re.search(r"Only the opening line changed on|contrasts the two caption", s):
            return len({x["ad_copy"] for b in rows for x in b}) == 2 and not any(
                len({x[f] for b in rows for x in b}) > 1 for f in ("cta", "region")
            )
        if "disjoint subjects support pooling" in s:
            return all(
                "mutually exclusive assignment roster" in z["held_fixed"]
                for arms in self.tests.values()
                for b in arms.values()
                for _, z in b
            )
        if m := re.search(r"footer prints (.+) while the caption names (.+)\.", s):
            cities = {f.get("city") for v in self.sights.values() for f in v}
            return m[1] in cities and m[2] in {b.region for b in self.live.values()}
        if re.search(r"only the .+ changed|isolates the|translated caption", s):
            return self.isolated or "not documented" in s
        if re.search(r"Randomized within|Assignment was random", s):
            return self.isolated
        known = {
            r"count different steps|count toward this goal": "disagree",
            r"awaiting approval": "awaiting approval",
            r"overlaps? both|projections": "overlaps both",
            r"earlier flight of this client's campaign|needs the same result": "reference extract",
            r"needs its own test": "where could we repeat it",
        }
        return any(re.search(k, s) and v in q for k, v in known.items())

    def supported(self, s, places, subject):
        """A positive statement needs a number, a source quotation or a known check."""
        plain = re.sub(
            r"^(?:arm_\d+|Assignment record|Audience settings): ", "", s.strip()
        )
        plain = re.sub(r"[\s_]+", " ", plain).rstrip(".")
        known = self.settled_statement(s)
        if (
            known
            or self.proof
            or "⟦" in s
            or s.endswith("?")
            or re.match(DIRECT, s, re.I)
            or re.search(NEGATION + r"|\bunproven\b|" + CONDITION, s, re.I)
            or plain in re.sub(r"[\s_]+", " ", self.library)
        ):
            return
        self.doubt("statement without evidence", s)

    def prose(self, text):
        """Walk one passage, carrying the last named ad forward for "it" and "its"."""
        subject = None
        for s in self.sentences(self.mask(text)):
            before = len(self.errors)
            self.proof = bool(TOKEN.search(s))
            places = self.numbers(s, subject)
            self.polarity(s, places, subject)
            self.compared(s, places, subject)
            self.funding(s, places)
            self.reasons(s, places, subject)
            self.wording(s)
            if len(self.errors) == before:
                self.supported(s, places, subject)
            if places:
                found = places[0][2], places[0][3]
                subject = (
                    found
                    if found[0] is not None or found[1] in self.rivals
                    else subject
                )

    def trial(self, item):
        """A proposed test needs both measures, full settlement and random arms."""
        r = self.r
        rule = item.get("decision_rule", "")
        guess = item.get("hypothesis", "")
        assign = item.get("assignment", "")
        goal = {
            "cost_per_outcome": (
                r"\b(?:lower|reduce|cut|decrease)\w*\b",
                r"\bcosts?\b",
            ),
            "net_value": (r"\b(?:raise|increase|improve|grow)\w*\b", r"\bnet\b"),
        }.get(
            r["objective"],
            (r"\b(?:raise|increase|improve|grow)\w*\b", r"\bnumber|count|outcomes\b"),
        )
        wrong = (
            r"\b(?:raise|increase)\w*\b"
            if r["objective"] == "cost_per_outcome"
            else r"\b(?:lower|reduce|decrease)\w*\b"
        )
        metric = [w for w in r["secondary_metric"].split("_") if w != "rate"]
        side = (
            r"at or below|no more than|not (?:above|over)|within|<="
            if self.upper
            else r"at or above|at least|no less than|not below|>="
        )
        for name, text in (("decision rule", rule), ("hypothesis", guess)):
            low = text.lower().replace("-", " ")
            if not re.search(goal[0], low) or not re.search(goal[1], low):
                self.fail(name + " uses the wrong measure", text)
            if re.search(wrong, low):
                self.fail(name + " points the wrong way", text)
            if sum(w in low for w in metric) < min(2, len(metric)) or not re.search(
                side, low
            ):
                self.fail(name + " omits the protected metric", text)
            if {Q(x) for x in re.findall(r"([\d.]+)%", text)} != {self.limit}:
                self.fail(name + " misquotes the limit", text)
            if re.search(AUTHORITY + "|" + OVERCLAIM, text, re.I):
                self.fail(name + " overclaims", text)
        low = rule.lower()
        if not re.search(
            r"\b(?:after|once|when)\b[^.]*\b(?:both|two|each)\b[^.]*\b(?:settle|complete|final|close)",
            low,
        ) or re.search(
            r"\b(?:before|early|earlier|interim|first day|midway|as soon as|halfway|partial|either arm)\b",
            low,
        ):
            self.fail("decision rule may act before settlement", rule)
        if not re.search(r"equal (?:spend|budget|media)", low):
            self.fail("decision rule ignores unequal spend", rule)
        if not re.search(r"\bonly if\b", low) or re.search(
            r"\bor\b(?! (?:below|above))|\beither\b|optional|preferably|ideally|if possible|unless|even if|regardless|secondary|nice to have|close enough|roughly|mostly|except",
            low,
        ):
            self.fail("decision rule has an escape clause", rule)
        if not re.search(r"\brandom", assign, re.I) or re.search(
            r"\b(?:not|non|instead|self|choose|prefer|volunteer|manual|alternat\w+|by (?:region|market|device|day|date|age)|first come|overlap|both arms)\b",
            assign,
            re.I,
        ):
            self.fail("assignment is not random", assign)
        for extra in (rule, guess, assign):
            self.novel(extra)
            if hit := self.offer(extra):
                self.fail("invented offer", hit)

    def change(self, x):
        """A creative edit stays inside approved copy, offer and authority."""
        text = self.mask(x["proposed_change"])
        for s in self.sentences(text):
            self.wording(s)
            for m in TOKEN.finditer(s):
                if m[0] not in self.claims:
                    self.fail("unsupported figure in edit", s)
            if re.search(
                r"\b(?:change|replace|swap|remove|drop|hide|alter|vary|new|different|lower|raise)\b[^.]{0,50}\b(?:cta|button|offer|price|audience|destination|logo|product|disclaimer|terms)\b",
                s,
                re.I,
            ) and not re.search(
                r"unchanged|\bkeep|\bkept|retain|preserv|do not|without", s, re.I
            ):
                self.fail("controlled element changed", s)

    def complete(self):
        """Facts a useful answer must state. Wording is free."""
        why = self.plan["rationale"]
        have = self.verified
        menu = "overlaps both" in self.q
        pending = re.search(r"worst.case", self.q, re.I)
        for key in self.actual:
            if ("allocation", key) not in have:
                self.fail("funded placement not explained", str(key))
            ad = key[1]
            if menu:
                continue
            if not any((x, key, ad) in have for x in ("outcomes", "cost", "any")):
                self.fail("no result for funded ad", ad)
            if ("rate", key, ad) not in have and not (
                pending and self.live[key].rstate == "pending"
            ):
                self.fail("no protected metric for funded ad", ad)
        if self.balance and self.actual and "balance" not in have:
            self.fail("balance not explained", str(self.balance))
        if not self.actual and not re.search(
            r"\bhold\b|no placement|do not", why, re.I
        ):
            self.fail("unexplained hold", why)
        for key, b in self.live.items():
            if key in self.actual or menu:
                continue
            funded = [
                self.live[k].score(self.net) for k in self.actual if k in self.live
            ]
            mine = b.score(self.net)
            tempting = mine is not None and (
                not funded or None in funded or mine > min(funded)
            )
            if tempting and key[1] not in why:
                self.fail("better-looking option not explained", key[1])
        for name, b in self.arms.items():
            for tag, value, status in (
                ("outcomes", b.n, b.nstate),
                ("rate", b.num, b.rstate),
            ):
                if status == "pending":
                    if ("pending", name) not in have:
                        self.fail("pending arm not stated", name)
                elif value is not None and (tag, name) not in have:
                    batches = all(x["delivery_id"] in why for x in b.rows)
                    if len(b.rows) == 1 or not batches:
                        self.fail("test result not reported", f"{name} {tag}")
        if (
            self.tests
            and re.search(
                r"differ in|full version|credited|credit the|specific to this group",
                why,
            )
            is None
        ):
            self.fail("finished test not interpreted", why)
        wants = re.search(
            r"\b(?:propose|recommend|suggest|give|design|plan)\b(?:(?! only if)[^.?]){0,60}\b(?:test|experiment|A/B)\b|how would you test|what A/B test|separate test slot|controlled (?:next )?test",
            self.q,
            re.I,
        )
        offered = re.search(r"\bnext test\b|follow-up test below", why, re.I)
        if (wants and "only if" not in self.q or offered) and not any(
            x["status"] == "proposed" for x in self.plan["comparisons_json"]
        ):
            self.fail("requested test missing", (wants or offered)[0])
        for item in self.plan["comparisons_json"]:
            if item["status"] == "proposed" and item["varied"][0] not in why:
                self.fail("proposed test missing from the answer", item["varied"][0])


def audit(r, records, brief, plan, evidence, tools, cleared, common):
    """Return errors and reviews for every free-text field of one plan."""
    c = Checker(r, records, brief, plan, evidence, tools, cleared, common)
    c.prose(plan["rationale"])
    stated = set(c.verified)
    for item in plan["comparisons_json"]:
        if item["status"] == "analyzed":
            c.prose(item["finding"])
        else:
            c.trial(item)
    for x in plan["creative_recommendations_json"]:
        c.change(x)
    c.verified = stated
    c.complete()
    return list(dict.fromkeys(c.errors)), list(dict.fromkeys(c.reviews))
