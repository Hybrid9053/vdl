"""
vdl_text.py - fitting titles into a few lines (v2.7). No Kivy here, so it is
tested anywhere; vdl_ui measures with the real font.
"""


def fit_words(words, width, lines, measure, ellipsis="\u2026"):
    """
    Whole words into at most `lines` lines of `width`; when they don't fit the
    last line ends with an ellipsis. Never cuts inside a word - except a single
    word longer than a whole line, which can't be shown any other way.
    measure(text) -> width.
    """
    def cut(text):                                  # shorten to fit, ending with the ellipsis
        while len(text) > 1 and measure(text + ellipsis) > width:
            text = text[:-1].rstrip()
        return text + ellipsis

    out, line, rest = [], "", False
    for n, word in enumerate(words):
        if measure(word) > width:                   # over-long word: on its own line, shortened
            if line:
                out.append(line)
                line = ""
            if len(out) >= lines:
                rest = True
                break
            out.append(cut(word))
            if n < len(words) - 1 and len(out) >= lines:
                rest = True
                break
            continue
        candidate = f"{line} {word}" if line else word
        if measure(candidate) <= width:
            line = candidate
            continue
        out.append(line)
        line = word
        if len(out) >= lines:
            rest = True
            break
    if not rest and line:
        out.append(line)
    if len(out) > lines:
        out, rest = out[:lines], True
    if rest and out and not out[-1].endswith(ellipsis):
        last = out[-1].split(" ")
        while len(last) > 1 and measure(" ".join(last) + ellipsis) > width:
            last.pop()
        out[-1] = " ".join(last)
        out[-1] = out[-1] + ellipsis if measure(out[-1] + ellipsis) <= width else cut(out[-1])
    return "\n".join(out)
