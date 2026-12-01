#!/usr/bin/env python3
"""PreToolUse hook on thread replies (CLAUDE.md, Review before answering).

Refuses a reply, edit or widget longer than a short acknowledgment unless the reviewer helper ran and finished
since Nwani's last message, and, when the first review since then (or since Claude's last long reply or card)
found problems, until a recheck has come back too (Nwani's Save card 2026-12-01, untested trial). Text copied unchanged from a doc in Project Files' views folder doesn't count toward
the length, since it was checked when it was written (my words 2026-11-10). Source tags that the unit check asks
for don't count either.
"""
import glob
import json
import os
import re
import sys

from nwani import queued_message
from shown_text import shown

SHORT = 40  # words; a reply this long or shorter is an acknowledgment and skips review
AGENT_ID = re.compile(r"agentId: (\w+)")
RUN = 6  # a run of this many words in a row, in the same order as a doc, counts as copied from it
TOKEN = re.compile(r"[\w½⅓⅔¼¾]+")
SOURCE_TAG = re.compile(r"\(?\bsource:[^)\n]*\)?", re.I)


def result_text(block):
    content = block.get("content")
    if isinstance(content, list):
        return " ".join(part.get("text", "") for part in content if isinstance(part, dict))
    return content or ""


FIX_VERDICT = re.compile(r"Verdict:?\**:?\s*FIX\b")
REPLY = {"mcp__hearthbot__reply", "mcp__hearthbot__post_message", "mcp__hearthbot__edit_message",
         "mcp__hearthbot__post_widget"}
CARD = {"mcp__hearthbot__ask_decision", "mcp__hearthbot__request_decision"}


def review_state(transcript_path):
    """(whether a reviewer's report exists since Nwani's last message, whether a review that found problems
    still waits on its recheck). A reviewer that runs in the background returns right away, so it only counts
    once its report comes back.

    The recheck rule (CLAUDE.md, Review before answering; Nwani's Save card 2026-12-01): when the first report
    since Nwani's message, or since Claude's last long reply or card went through, came back FIX, a second
    report has to come back before the next long reply. Any second report counts, whatever its verdict, so a
    third is never asked for. A short status line doesn't start a new window, so a recheck sent after one still
    pairs with the review before it."""
    asked, waiting, done = set(), set(), False
    window = []  # this window's reports, in the order they came back: [agent id, FIX or not]
    posts = {}  # tool_use id of a long reply or a card, until its result shows it went through
    early = {}  # agent id -> FIX, for a report note that came before its tool result

    def came_back(agent, text):
        fix = bool(FIX_VERDICT.search(text or "")) or early.pop(agent, False)
        for report in window:
            if agent and report[0] == agent:
                report[1] = report[1] or fix
                return
        window.append([agent, fix])

    with open(transcript_path) as f:
        for line in f:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            content = (entry.get("message") or {}).get("content")
            # A moved reviewer's report comes back as a harness note: a user entry with isMeta, or a queued
            # attachment carrying isMeta and origin inside it (the wait loop rerun, 2026-11-19).
            attached = (entry.get("attachment") or {}) if entry.get("type") == "attachment" else {}
            note = attached if (attached.get("origin") or {}).get("handback") else entry
            if note.get("type") in ("user", "queued_command") and note.get("isMeta"):
                # Harness notes, like a helper's report coming back, aren't Nwani's messages.
                origin = note.get("origin") or {}
                sender = origin.get("senderTaskId") or origin.get("from")
                report = " ".join(str(x) for x in (origin.get("handbackReportText"), origin.get("body"),
                                                   note.get("prompt"), content) if isinstance(x, str))
                if origin.get("handback") and sender in waiting:
                    done = True
                    came_back(sender, report)
                elif origin.get("handback") and sender:
                    # A foreground reviewer's report can be written before its tool result.
                    if any(r[0] == sender for r in window):
                        came_back(sender, report)
                    else:
                        early[sender] = bool(FIX_VERDICT.search(report))
            elif (entry.get("type") == "user" and isinstance(content, str)) or queued_message(entry):
                asked, waiting, done, window, posts, early = set(), set(), False, [], {}, {}
            elif entry.get("type") == "assistant" and isinstance(content, list):
                for block in content:
                    if block.get("type") != "tool_use":
                        continue
                    # The repo's own helper is "reviewer"; the plugin's copy is "kernel:reviewer".
                    kind = str((block.get("input") or {}).get("subagent_type") or "")
                    name = block.get("name") or ""
                    if name == "Agent" and kind.split(":")[-1] == "reviewer":
                        asked.add(block.get("id"))
                    elif name in CARD or (name in REPLY and len(words("\n".join(
                            part for part, _ in shown({"tool_name": name, "tool_input": block.get("input")})[0])))
                            > SHORT):
                        posts[block.get("id")] = True
            elif entry.get("type") == "user" and isinstance(content, list):
                for block in content:
                    if block.get("type") != "tool_result" or block.get("is_error"):
                        continue
                    if block.get("tool_use_id") in posts:
                        window = []
                    elif block.get("tool_use_id") in asked:
                        text = result_text(block)
                        agents = AGENT_ID.findall(text)
                        if text.lstrip().startswith("Async agent launched"):
                            waiting.update(agents)
                        else:
                            done = True
                            came_back(agents[0] if agents else None, text)
    return done, bool(window) and window[0][1] and len(window) < 2


def words(text):
    """The words Nwani reads: a table's | and --- marks only draw the grid, so they don't count (my words 2026-10-27)."""
    return [w for w in text.split() if not re.fullmatch(r"[|:\-]+", w)]


def tokens(text):
    """Words without their punctuation or case, so a copy whose semicolons became periods still matches."""
    return TOKEN.findall(text.lower())


def doc_runs():
    """Every run of RUN words in a row from the docs in Project Files' views folder."""
    root = os.environ.get("PROJECT_FILES", "/mnt/project-files")
    runs = set()
    for path in glob.glob(os.path.join(root, "views", "**", "*.md"), recursive=True):
        try:
            words_ = tokens(open(path, encoding="utf-8").read())
        except OSError:
            continue
        runs.update(tuple(words_[i:i + RUN]) for i in range(len(words_) - RUN + 1))
    return runs


def new_words(text):
    """The number of words Claude wrote itself: not inside a run copied from a doc, and not a source tag."""
    words_ = tokens(SOURCE_TAG.sub(" ", text))
    runs = doc_runs() if len(words_) > SHORT else set()
    copied = [False] * len(words_)
    for i in range(len(words_) - RUN + 1):
        if tuple(words_[i:i + RUN]) in runs:
            copied[i:i + RUN] = [True] * RUN
    return copied.count(False)


def main():
    hook = json.load(sys.stdin)
    text = "\n".join(part for part, _ in shown(hook)[0])
    if len(words(text)) <= SHORT or new_words(text) <= SHORT or not hook.get("transcript_path"):
        return
    done, unchecked = review_state(hook["transcript_path"])
    if unchecked:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": (
                "The review found problems (verdict FIX), and no recheck has come back since (CLAUDE.md, Review "
                "before answering). Run a fresh reviewer on the changed draft with the first report's findings "
                "and wait for its report. Any recheck counts, whatever it finds, so no third check is needed."),
        }}))
    elif not done:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": (
                "This reply needs review first (CLAUDE.md, Review before answering). Run the reviewer "
                "helper (subagent_type \"kernel:reviewer\", or \"reviewer\" where the repo's own "
                "helper loads) with Nwani's message, the "
                "conversation around it and this draft, and wait for its report. Fix what it finds, or say it in "
                "the reply."),
        }}))


if __name__ == "__main__":
    main()
