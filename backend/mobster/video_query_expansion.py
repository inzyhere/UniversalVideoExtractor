"""Small auditable multilingual lexical expansion, not an embedding model.

Do not translate names, episode numbers, or arbitrary user text. Every
alternative is explicit; exact query words always have higher priority.
"""
import unicodedata

# Only conservative, unambiguous topic aliases. No external translation API.
_GROUPS = (
    ("music", "संगीत", "موسیقی"),
    ("cricket", "क्रिकेट", "کرکٹ"),
    ("football", "फुटबॉल", "فٹبال"),
    ("science", "विज्ञान", "سائنس"),
    ("mathematics", "गणित", "ریاضی"),
    ("astronomy", "खगोलशास्त्र", "فلکیات"),
    ("documentary", "डॉक्यूमेंट्री", "دستاویزی"),
    ("animation", "एनिमेशन", "اینیمیشن"),
    ("story", "कहानी", "کہانی", "kahani", "kahaani"),
    ("shayari", "शायरी", "شاعری", "shairi"),
    ("comedy", "कॉमेडी", "کامیڈی"),
    ("song", "गाना", "گانا", "gaana", "gana"),
    ("recipe", "रेसिपी", "ریسپی", "recipie"),
    ("tutorial", "ट्यूटोरियल", "ٹیوٹوریل", "tutoral", "tutorials"),
    ("interview", "साक्षात्कार", "انٹرویو", "interviews", "इंटरव्यू"),
    ("highlights", "हाइलाइट्स", "جھلکیاں", "highlight"),
    ("hindi", "हिंदी", "ہندی", "हिन्दी"),
    ("urdu", "उर्दू", "اردو"),
    ("dance", "नृत्य", "رقص", "nritya", "raqs"),
    ("history", "इतिहास", "تاریخ", "itihaas", "itihas"),
)
_ALIASES = {word: group for group in _GROUPS for word in group}
MAX_VARIANTS = 8


def variants(words):
    """Original first, then bounded single-token and full-language variants."""
    original = tuple(words)
    output = [original]
    if not original or len(original)>24:
        return output
    def add(candidate):
        candidate=tuple(candidate)
        if candidate not in output and len(output)<MAX_VARIANTS:
            output.append(candidate)
    # Whole-language alternatives first; mixed-script queries still retain
    # unrecognized tokens unchanged (including names and numeric intent).
    for language in range(3):
        add(_ALIASES[word][language] if word in _ALIASES else word for word in original)
    # Prefer one complete romanized form for known topics before single-word
    # alternatives; never generate a phonetic rewrite of unknown names.
    add(_ALIASES[word][3] if word in _ALIASES and len(_ALIASES[word])>3
        else word for word in original)
    for i,word in enumerate(original):
        for alternative in _ALIASES.get(word,()):
            add(original[:i]+(alternative,)+original[i+1:])
    return output


def concept_groups(words):
    """One bounded synonym group per token, preserving names and numbers."""
    if not words or len(words)>24:
        return ()
    return tuple(tuple(dict.fromkeys((word, *_ALIASES.get(word, ()))))
                 for word in words)


def expanded_match(words, title_words):
    """Require every original concept, independently of its language."""
    groups = concept_groups(words)
    title = set(title_words)
    return bool(groups and any(len(group)>1 for group in groups)
                and all(title.intersection(group) for group in groups))


def topic_concept(word):
    """Canonical key for reviewed topic aliases only, not arbitrary names."""
    group=_ALIASES.get(word)
    return group[0] if group else None


def hashtag_groups(words):
    """Exact two-concept tags in submitted order, bounded for GIN retrieval.

    Both halves must be full query concepts. Do not perform substring
    matching, tokenize numbers or translate an unknown name.
    """
    if not 2 <= len(words) <= 6:
        return ()
    concepts=[topic_concept(w) or w for w in words]
    if any(not c.isascii() or not c.isalpha() or not 3<=len(c)<=24 for c in concepts):
        return ()
    tags=[[] for _ in concepts]
    for i,left in enumerate(concepts):
        for j in range(i+1,len(concepts)):
            right=concepts[j]
            if left==right:
                continue
            for joiner in ('','in'):
                compound=left+joiner+right
                tags[i].append(compound)
                tags[j].append(compound)
    return tuple(tuple(g) for g in tags) if all(tags) else ()


def spelling_groups(words):
    """Bounded one-edit recall, not a rewrite of the submitted query.

    Return (position, alternatives) for one possible typo at a time.
    Only Latin ASCII words are edited; other scripts are retained literally.
    Bound mixed-language phrases and total candidate expansion. Never
    rewrite numeric intent or drop other words.
    """
    if not 1 <= len(words) <= 12 or any(
            not word or len(word)>64 or not word[0].isalpha()
            or any(unicodedata.category(ch)[0] not in ("L","M") for ch in word)
            for word in words):
        return ()
    positions=[i for i,word in enumerate(words)
               if word.isascii() and word.isalpha() and 5<=len(word)<=12]
    if len(positions)>4:
        return ()
    alphabet = 'abcdefghijklmnopqrstuvwxyz'
    result = []
    for pos in positions:
        word=words[pos]
        edits = {word[:i]+word[i+1:] for i in range(len(word))}
        edits.update(word[:i]+word[i+1]+word[i]+word[i+2:]
                     for i in range(len(word)-1))
        edits.update(word[:i]+letter+word[i+1:]
                     for i in range(len(word)) for letter in alphabet)
        edits.update(word[:i]+letter+word[i:]
                     for i in range(len(word)+1) for letter in alphabet)
        edits.discard(word)
        result.append((pos, tuple(sorted(edits))))
    return tuple(result)


def spelling_match(words, title_words):
    title = set(title_words)
    missing = [i for i, word in enumerate(words) if word not in title]
    if len(missing) != 1:
        return False
    return any(pos == missing[0] and title.intersection(edits)
               for pos, edits in spelling_groups(words))


def spelling_tsquery(words):
    """Build a bound tsquery; keep non-Latin tokens quoted and unchanged."""
    clauses = []
    for pos, edits in spelling_groups(words):
        fixed=[word if word.isascii() else "'"+word+"'" for word in words]
        parts = fixed[:pos] + ['(' + ' | '.join(edits) + ')'] + fixed[pos+1:]
        clauses.append('(' + ' & '.join(parts) + ')')
    return ' | '.join(clauses)
