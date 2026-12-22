"""Small text helpers used by the rules and duplicate checks. Owner: Member 2."""

import re
import unicodedata


def split_words(text: str | None) -> list[str]:
    """Split text into lower-case words, in any language.

    We split on spaces and punctuation instead of using regex word matching,
    because regex breaks Hindi and Telugu words at their vowel signs.
    """
    text = unicodedata.normalize("NFD", text or "").casefold()
    text = text.replace("\u093c", "")  # Hindi dot: हज़ार and हजार become equal
    text = re.sub("[\u200b-\u200d\ufeff]", "", text)  # invisible characters
    return [word for word in re.split(r"[^\w\u0900-\u097f\u0c00-\u0c7f]+|[_।]+", text) if word]


def contains_phrase(words: list[str], phrase: str) -> bool:
    """True if the whole phrase appears, so "fine" does not match "refined"."""
    target = split_words(phrase)
    size = len(target)
    if size == 0:
        return False
    last_word_forms = {target[-1], target[-1] + "s", target[-1] + "es"}
    if target[-1].endswith("y"):
        last_word_forms.add(target[-1][:-1] + "ies")
    for start in range(len(words) - size + 1):
        part = words[start:start + size]
        if part[:-1] == target[:-1] and part[-1] in last_word_forms:
            return True
    return False


# ---------- Amounts written in words ----------

_ENGLISH = """zero one two three four five six seven eight nine ten eleven twelve
thirteen fourteen fifteen sixteen seventeen eighteen nineteen""".split()
_ENGLISH_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()

# Hindi has a separate word for every number up to 99. "/" separates spellings.
_HINDI = """शून्य एक दो तीन चार पांच/पाँच छह/छः/छ/छे सात आठ नौ
दस ग्यारह बारह तेरह चौदह पंद्रह/पन्द्रह सोलह सत्रह अठारह/अट्ठारह उन्नीस
बीस इक्कीस बाईस/बाइस तेईस/तेइस चौबीस पच्चीस छब्बीस सत्ताईस/सत्ताइस अट्ठाईस/अट्ठाइस/अठाईस उनतीस/उन्तीस
तीस इकतीस/इकत्तीस बत्तीस तैंतीस/तेंतीस चौंतीस पैंतीस छत्तीस सैंतीस अड़तीस उनतालीस/उन्तालीस
चालीस इकतालीस बयालीस तैंतालीस/तिरतालीस चौवालीस/चवालीस पैंतालीस छियालीस सैंतालीस अड़तालीस उनचास/उन्चास
पचास इक्यावन बावन तिरपन/तिरेपन चौवन पचपन छप्पन सत्तावन अट्ठावन/अठावन उनसठ
साठ इकसठ बासठ तिरसठ/तिरेसठ चौंसठ/चौसठ पैंसठ छियासठ सड़सठ अड़सठ उनहत्तर
सत्तर इकहत्तर बहत्तर तिहत्तर चौहत्तर पचहत्तर छिहत्तर सतहत्तर अठहत्तर उन्यासी/उनासी
अस्सी इक्यासी बयासी तिरासी चौरासी पचासी छियासी सत्तासी अट्ठासी/अठासी नवासी
नब्बे इक्यानवे/इक्यानबे बानवे/बानबे तिरानवे/तिरानबे चौरानवे/चौरानबे पचानवे/पंचानवे छियानवे/छियानबे सत्तानवे/सत्तानबे अट्ठानवे/अट्ठानबे निन्यानवे/निन्यानबे""".split()

_TELUGU = """సున్నా ఒకటి/ఒక రెండు మూడు నాలుగు ఐదు/అయిదు ఆరు ఏడు ఎనిమిది తొమ్మిది
పది పదకొండు పన్నెండు పదమూడు పద్నాలుగు/పధ్నాలుగు పదిహేను పదహారు పదిహేడు పద్దెనిమిది పంతొమ్మిది/పందొమ్మిది""".split()
_TELUGU_TENS = "ఇరవై ముప్పై/ముప్ఫై నలభై యాభై అరవై డెబ్బై/డెబ్భై ఎనభై తొంభై".split()

_MULTIPLIERS = {
    100: "hundred सौ వంద వందల వందలు నూట",
    1_000: "thousand हज़ार వెయ్యి వేయి వేల వేలు",
    100_000: "lakh lac lakhs लाख లక్ష లక్షల లక్షలు",
    10_000_000: "crore crores करोड़ కోటి కోట్ల కోట్లు",
}
_RUPEE_WORDS = "rupee rupees rs inr रुपये रुपए रुपया रूपये रुपयों రూపాయి రూపాయలు రూపాయల రూపాయిలు"
_PAISE_WORDS = "paise paisa पैसे पैसा పైసలు పైసల"
_JOINING_WORDS = "and only both मात्र केवल और మాత్రమే మరియు"


def _word_set(text: str) -> set[str]:
    return set(split_words(text))


def _build_number_words() -> dict[str, int]:
    numbers = {}
    for word_list, first, step in (
        (_ENGLISH, 0, 1), (_ENGLISH_TENS, 20, 10), (_HINDI, 0, 1),
        (_TELUGU, 0, 1), (_TELUGU_TENS, 20, 10),
    ):
        for position, spellings in enumerate(word_list):
            for word in split_words(spellings.replace("/", " ")):
                numbers[word] = first + position * step
    return numbers


_NUMBERS = _build_number_words()
_MULTIPLIER_OF = {w: size for size, text in _MULTIPLIERS.items() for w in _word_set(text)}
_RUPEES, _PAISE, _JOINING = map(_word_set, (_RUPEE_WORDS, _PAISE_WORDS, _JOINING_WORDS))


def rupees_from_words(text: str) -> int | None:
    """Turn "Rupees one thousand two hundred only" into 1200.

    Paise are ignored. Returns None if any word is not understood, so that the
    app asks a person instead of guessing.
    """
    words = split_words(text)

    paise_at = next((i for i, word in enumerate(words) if word in _PAISE), None)
    if paise_at is not None:
        number_after = any(word in _NUMBERS for word in words[paise_at + 1:])
        rupee_at = next((i for i, word in enumerate(words) if i > 0 and word in _RUPEES), None)
        if number_after:  # "... and paise fifty"
            words = words[:paise_at]
        elif rupee_at is not None:  # "... rupees and fifty paise"
            words = words[:rupee_at]
        else:
            return None

    total = current = 0
    found_number = False
    for word in words:
        if word in _RUPEES or word in _JOINING:
            continue
        if word in _NUMBERS:
            current += _NUMBERS[word]
        elif word in _MULTIPLIER_OF:
            size = _MULTIPLIER_OF[word]
            if size == 100:
                current = (current or 1) * 100
            else:
                total += (current or 1) * size
                current = 0
        else:
            return None
        found_number = True
    return total + current if found_number else None
