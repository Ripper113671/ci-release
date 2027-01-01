"""International and Japanese Gen-3 charmaps. Terminator 0xFF; name fields are fixed width and 0xFF-filled after it."""
from __future__ import annotations

EOS = 0xFF
PAD = 0xFF

# Decode table, verified against the decomp charmap.txt.
_DEC = {0x00: " ", 0xAD: ".", 0xAE: "-", 0xAF: "·", 0xB0: "…",
        0xB7: "¥", 0xB9: "×", 0xBA: "/", 0xB1: "“", 0xB2: "”",
        0xB3: "‘", 0xB4: "’", 0xB5: "♂", 0xB6: "♀", 0xB8: ",",
        0xAB: "!", 0xAC: "?"}
for _i in range(10):
    _DEC[0xA1 + _i] = "0123456789"[_i]
for _i in range(26):
    _DEC[0xBB + _i] = chr(ord("A") + _i)
    _DEC[0xD5 + _i] = chr(ord("a") + _i)

# Accented Latin range 0x01-0x2E from the international charmap.txt. The Japanese build reuses these bytes for
# kana (0x01 is both A-grave and HIRAGANA A); the language selects the decoding table.
_DEC.update({
    0x01: "\u00c0", 0x02: "\u00c1", 0x03: "\u00c2", 0x04: "\u00c7", 0x05: "\u00c8", 0x06: "\u00c9", 0x07: "\u00ca",
    0x08: "\u00cb", 0x09: "\u00cc", 0x0B: "\u00ce", 0x0C: "\u00cf", 0x0D: "\u00d2", 0x0E: "\u00d3", 0x0F: "\u00d4",
    0x10: "\u0152", 0x11: "\u00d9", 0x12: "\u00da", 0x13: "\u00db", 0x14: "\u00d1", 0x15: "\u00df", 0x16: "\u00e0",
    0x17: "\u00e1", 0x19: "\u00e7", 0x1A: "\u00e8", 0x1B: "\u00e9", 0x1C: "\u00ea", 0x1D: "\u00eb", 0x1E: "\u00ec",
    0x20: "\u00ee", 0x21: "\u00ef", 0x22: "\u00f2", 0x23: "\u00f3", 0x24: "\u00f4", 0x25: "\u0153", 0x26: "\u00f9",
    0x27: "\u00fa", 0x28: "\u00fb", 0x29: "\u00f1", 0x2A: "\u00ba", 0x2B: "\u00aa", 0x2D: "&", 0x2E: "+",
})

# Umlauts sit at 0xF1-0xF6 and I/i-acute at 0x5A/0x6F, outside the accented block. 0xFF is '$' in
# charmap.txt but is our terminator, so it is excluded.
_DEC.update({
    0x35: "=", 0x36: ";", 0x51: "\u00bf", 0x52: "\u00a1", 0x5A: "\u00cd", 0x5B: "%", 0x5C: "(",
    0x5D: ")", 0x68: "\u00e2", 0x6F: "\u00ed", 0x85: "<", 0x86: ">", 0xF0: ":",
    0xF1: "\u00c4", 0xF2: "\u00d6", 0xF3: "\u00dc", 0xF4: "\u00e4", 0xF5: "\u00f6", 0xF6: "\u00fc",
})

# The Switch release fills the gaps in the international name table with kana, arrows and circled numbers;
# PKHeX's Gen3 table maps the same slots. Without them a valid trainer name such as "H I Nケン" drops its
# kana during validation and encoding.
_DEC.update({
    0x0A: "こ", 0x18: "ね", 0x1F: "ま", 0x2C: "⑩",
    0x2F: "あ", 0x30: "ぃ", 0x31: "ぅ", 0x32: "ぇ", 0x33: "ぉ", 0x34: "ゃ",
    0x37: "が", 0x38: "ぎ", 0x39: "ぐ", 0x3A: "げ", 0x3B: "ご", 0x3C: "ざ", 0x3D: "じ", 0x3E: "ず", 0x3F: "ぜ", 0x40: "ぞ",
    0x41: "だ", 0x42: "ぢ", 0x43: "づ", 0x44: "で", 0x45: "ど", 0x46: "ば", 0x47: "び", 0x48: "ぶ", 0x49: "べ", 0x4A: "ぼ",
    0x4B: "ぱ", 0x4C: "ぴ", 0x4D: "ぷ", 0x4E: "ぺ", 0x4F: "ぽ", 0x50: "っ",
    0x53: "⒆", 0x54: "⒇", 0x55: "オ", 0x56: "カ", 0x57: "キ", 0x58: "ク", 0x59: "ケ", 0x5E: "セ", 0x5F: "ソ",
    0x60: "タ", 0x61: "チ", 0x62: "ツ", 0x63: "テ", 0x64: "ト", 0x65: "ナ", 0x66: "ニ", 0x67: "ヌ", 0x69: "ノ", 0x6A: "ハ",
    0x6B: "ヒ", 0x6C: "フ", 0x6D: "ヘ", 0x6E: "ホ", 0x70: "ミ", 0x71: "ム", 0x72: "メ", 0x73: "モ", 0x74: "ヤ", 0x75: "ユ",
    0x76: "ヨ", 0x77: "ラ", 0x78: "リ", 0x79: "↑", 0x7A: "↓", 0x7B: "←", 0x7C: "＋", 0x7D: "ヲ", 0x7E: "ン", 0x7F: "ァ",
    0x80: "ィ", 0x81: "ゥ", 0x82: "ェ", 0x83: "ォ", 0x84: "⒅", 0x87: "ガ", 0x88: "ギ", 0x89: "グ", 0x8A: "ゲ", 0x8B: "ゴ",
    0x8C: "ザ", 0x8D: "ジ", 0x8E: "ズ", 0x8F: "ゼ", 0x90: "ゾ", 0x91: "ダ", 0x92: "ヂ", 0x93: "ヅ", 0x94: "デ", 0x95: "ド",
    0x96: "バ", 0x97: "ビ", 0x98: "ブ", 0x99: "ベ", 0x9A: "ボ", 0x9B: "パ", 0x9C: "ピ", 0x9D: "プ", 0x9E: "ペ", 0x9F: "ポ",
    0xA0: "ッ", 0xEF: "►",
})

_ENC = {}
for _b, _c in _DEC.items():
    _ENC.setdefault(_c, _b)


# Japanese kana and punctuation [pret charmap.txt, Hiragana/Katakana]. docs/frlg_rom_map.md.
_JP_DEC = {**_DEC, **dict(enumerate(
    'あいうえおかきくけこさしすせそたちつてとなにぬねのはひふへほまみむめもやゆよらりるれろわをんぁぃぅぇぉゃゅょがぎぐげござじずぜぞだぢづでどばびぶべぼぱぴぷぺぽっ' +
    'アイウエオカキクケコサシスセソタチツテトナニヌネノハヒフヘホマミムメモヤユヨラリルレロワヲンァィゥェォャュョガギグゲゴザジズゼゾダヂヅデドバビブベボパピプペポッ', start=1)),
    0x00: "　", 0xAB: "！", 0xAC: "？", 0xAD: "。", 0xAE: "ー", 0xB0: "‥"}
_JP_ENC = {ch: byte for byte, ch in _JP_DEC.items()}
_JP_ENC.update({" ": 0x00, "!": 0xAB, "?": 0xAC, ".": 0xAD, "-": 0xAE})


def _japanese(language):
    return language in (1, "japanese")


def decode(b, stop_at_eos=True, *, language=None):
    table = _JP_DEC if _japanese(language) else _DEC
    out = []
    for x in b:
        if x == EOS:
            if stop_at_eos:
                break
            continue
        out.append(table.get(x, "."))
    return "".join(out)


# Text control codes [decomp:include/characters.h:177]: only in message strings, never in a NAME, so
# only `decode_message` renders them.
CHAR_PROMPT_SCROLL = 0xFA       # wait for a press, then scroll
CHAR_PROMPT_CLEAR = 0xFB        # wait for a press, then clear
EXT_CTRL_CODE_BEGIN = 0xFC      # one argument byte follows, sometimes more
PLACEHOLDER_BEGIN = 0xFD        # one id byte follows
CHAR_NEWLINE = 0xFE

# What `StringExpandPlaceholders` substitutes for each id [decomp:include/characters.h:267].
PLACEHOLDERS = {0x0: "UNKNOWN", 0x1: "PLAYER", 0x2: "STR_VAR_1", 0x3: "STR_VAR_2",
                0x4: "STR_VAR_3", 0x5: "KUN", 0x6: "RIVAL", 0x7: "VERSION", 0x8: "MAGMA",
                0x9: "AQUA", 0xA: "MAXIE", 0xB: "ARCHIE", 0xC: "GROUDON", 0xD: "KYOGRE"}

# How many bytes follow EXT_CTRL_CODE_BEGIN's selector [decomp:src/text.c, GetExtCtrlCodeLength].
_EXT_CTRL_ARGS = {0x01: 1, 0x02: 1, 0x03: 1, 0x04: 3, 0x05: 1, 0x06: 1, 0x07: 0, 0x08: 1,
                  0x09: 0, 0x0A: 0, 0x0B: 2, 0x0C: 1, 0x0D: 1, 0x0E: 1, 0x0F: 0, 0x10: 0,
                  0x11: 0, 0x12: 1, 0x13: 1, 0x14: 1, 0x15: 0, 0x16: 0, 0x17: 0, 0x18: 0}


def decode_message(b):
    """-> a message string with its placeholders, line breaks and control codes rendered."""
    out, index = [], 0
    while index < len(b):
        byte = b[index]
        index += 1
        if byte == EOS:
            break
        if byte == PLACEHOLDER_BEGIN and index < len(b):
            out.append("{%s}" % PLACEHOLDERS.get(b[index], f"PLACEHOLDER_{b[index]:02X}"))
            index += 1
        elif byte == EXT_CTRL_CODE_BEGIN and index < len(b):
            selector = b[index]
            index += 1 + _EXT_CTRL_ARGS.get(b[index], 0)
            out.append("{EXT_%02X}" % selector)
        elif byte == CHAR_NEWLINE:
            out.append("\n")
        elif byte == CHAR_PROMPT_SCROLL:
            out.append("{SCROLL}")
        elif byte == CHAR_PROMPT_CLEAR:
            out.append("{CLEAR}")
        else:
            out.append(_DEC.get(byte, "."))
    return "".join(out)


def encode(s, width=None, pad=PAD, *, language=None):
    """With `width`: truncate, append 0xFF, pad to `width`. Mon name fields pad with 0xFF; struct LinkPlayer.name
    pads with 0x00 (InitLocalLinkPlayer over a zeroed struct). Unknown chars are dropped."""
    table = _JP_ENC if _japanese(language) else _ENC
    out = bytearray()
    for ch in s:
        if ch in table:
            out.append(table[ch])
    if width is not None:
        out = out[:width - 1] if width else out
        out.append(EOS)
        while len(out) < width:
            out.append(pad)
        out = out[:width]
    return bytes(out)


def latin_text_for_japanese(text):
    """Roman text on a Japanese cartridge, whose kana occupy the Latin accent bytes."""
    import unicodedata
    text = text.replace("Œ", "OE").replace("œ", "oe").replace("ß", "ss")
    return "".join("".join(c for c in unicodedata.normalize("NFD", ch)
                           if not unicodedata.combining(c)) if ord(ch) < 0x250 else ch
                   for ch in text)


def japanese_roman_message(text, *, page_break="{CLEAR}"):
    """Fit Roman prose to the Japanese dialogue font; two lines per page [text.c]."""
    import re
    pages = []
    for paragraph in latin_text_for_japanese(text).split(page_break):
        lines = []
        for original in paragraph.split("\n"):
            line, width = [], 0
            for word in original.split():
                word_width = len(re.sub(r"\{[^}]+\}", "X" * 10, word))
                if line and width + 1 + word_width > 26:
                    lines.append(" ".join(line))
                    line, width = [], 0
                width += word_width + bool(line)
                line.append(word)
            lines.append(" ".join(line))
        pages.extend("\n".join(lines[i:i + 2]) for i in range(0, len(lines), 2))
    return page_break.join(pages)
