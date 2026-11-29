"""Conservative on-device profanity gate for opt-in automatic broadcast only."""
import re
import unicodedata as ud

from ua_speech import speech_chunks


# Fold final consonants into the same representation as initial consonants (including typed jamo).
FINAL = str.maketrans('ᆨᆩᆪᆫᆬᆭᆮᆯᆰᆱᆲᆳᆴᆵᆶᆷᆸᆹᆺᆻᆼᆽᆾᆿᇀᇁᇂ',
                     'ᄀᄁᄀᄂᄂᄂᄃᄅᄅᄅᄅᄅᄅᄅᄅᄆᄇᄇᄉᄊᄋᄌᄎᄏᄐᄑᄒ')
LEET = str.maketrans({'0': 'o', '1': 'i', '3': 'e', '4': 'a', '5': 's', '7': 't', '@': 'a', '$': 's',
                     'а': 'a', 'е': 'e', 'і': 'i', 'о': 'o', 'с': 'c', 'х': 'x', 'ѕ': 's'})
KOREAN_TERMS = ('씨발', '시발', '씨팔', '씨바', '시팔', '시바ㄹ', '쉬발', '쉬벌', '씹할', '씹새', '씨부랄',
                '개새끼', '개세끼', '개쉐끼', '새꺄', '병신', '븅신', '벙신', '지랄', '쌍년', '썅년', '미친놈',
                '미친년', '좆', '엿먹어', '닥쳐', '꺼져', '시8', '씨8')
ENGLISH_TERMS = ('fuck', 'fucking', 'fucker', 'fucked', 'motherfucker', 'shit', 'shitty', 'bullshit',
                 'bitch', 'bitches', 'asshole', 'bastard', 'cunt', 'nigger', 'nigga')


def folded(text):
    return ''.join(char for char in ud.normalize('NFKD', text).casefold()
                   if not ud.category(char).startswith(('M', 'C')))


def korean_key(text):
    compact = ''.join(char for char in text.translate(FINAL) if char.isalnum() and char not in 'ᅟᅠ')
    return compact.replace('ᄉiᄇ', '시ᄇ').replace('ᄊiᄇ', '씨ᄇ')


KOREAN_KEYS = tuple(korean_key(folded(term)) for term in KOREAN_TERMS)
ABBREVIATIONS = ('ᄉᄇ', 'ᄊᄇ', 'ᄇᄉ', 'ᄌᄅ')
LITERAL_CONTEXT = re.compile('|'.join(map(folded, ('시발점', '시발역'))))
ENGLISH = re.compile(r'(?<![a-z0-9])(?:' + '|'.join(r'[^a-z0-9가-힣\u1100-\u11ff]*'.join(term)
                     for term in ENGLISH_TERMS) + r')(?![a-z0-9])')


def _contains_blocked(text):
    literal = ''.join(ud.normalize('NFKC', char).translate(FINAL) for char in text)
    if any(term in ''.join(char for char in literal if char.isalnum()) for term in ABBREVIATIONS):
        return True
    normalized = folded(text)
    hangul = korean_key(LITERAL_CONTEXT.sub(' ', normalized))
    joined = korean_key(LITERAL_CONTEXT.sub(' ', normalized).replace('1', 'i'))
    if any(term in hangul or term in joined for term in KOREAN_KEYS):
        return True
    return bool(ENGLISH.search(normalized) or ENGLISH.search(normalized.translate(LEET)))


def permits(answer, *, voice=False):
    if not isinstance(answer, str) or not answer.strip() or len(answer) > 350:
        return False
    variants = [answer]
    if voice:
        # Also examine what the TTS actually receives after stripping URLs, markup and splitting.
        chunks = speech_chunks(answer)
        if not chunks:
            return False
        variants.extend(chunks)
        variants.append(' '.join(chunks))
    return all(not _contains_blocked(text) for text in variants)
