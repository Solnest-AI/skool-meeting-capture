"""VTT transcript cleaning for the Zoom pipeline.

parse_vtt_content() strips the WEBVTT header, cue timestamps, and cue numbers,
then merges consecutive cues from the same speaker into single paragraphs so
vault notes read as turns instead of choppy one-line fragments. If a transcript
carries no "Speaker:" labels at all, the cleaned text is returned unchanged.
"""
import re

# A speaker label is a short name-ish prefix followed by ": ".
# Zoom auto-transcripts put the speaker on every cue; mid-sentence colons are
# rare in speech-to-text, so this is reliable in practice.
_SPEAKER_RE = re.compile(r"^([A-Za-z][A-Za-z0-9 .'\-]{0,48}):\s+(.*)$")


def _strip_vtt(content: str) -> str:
    content = re.sub(r"WEBVTT[\s\S]*?\n\n", "", content, count=1)
    content = re.sub(
        r"\d{2}:\d{2}:\d{2}\.\d{3}\s*-->\s*\d{2}:\d{2}:\d{2}\.\d{3}\s*",
        "",
        content,
    )
    content = re.sub(r"^\d+\s*$", "", content, flags=re.MULTILINE)
    content = re.sub(r"\n{3,}", "\n\n", content).strip()
    return content


def _merge_speaker_turns(cleaned: str) -> str:
    lines = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
    turns = []  # list of [speaker_or_None, [text, ...]]
    saw_label = False
    for ln in lines:
        m = _SPEAKER_RE.match(ln)
        if m:
            saw_label = True
            speaker, text = m.group(1).strip(), m.group(2).strip()
            if turns and turns[-1][0] == speaker:
                if text:
                    turns[-1][1].append(text)
            else:
                turns.append([speaker, [text] if text else []])
        elif turns:
            # continuation of the current speaker's turn
            turns[-1][1].append(ln)
        else:
            turns.append([None, [ln]])

    if not saw_label:
        return cleaned

    paragraphs = []
    for speaker, texts in turns:
        body = " ".join(t for t in texts if t).strip()
        if not body:
            continue  # drop empty turns (incl. a speaker label with no words)
        paragraphs.append(f"{speaker}: {body}".strip() if speaker else body)
    return "\n\n".join(p for p in paragraphs if p)


def parse_vtt_content(content: str) -> str:
    """Strip WEBVTT formatting and merge same-speaker cues into paragraphs."""
    return _merge_speaker_turns(_strip_vtt(content))
