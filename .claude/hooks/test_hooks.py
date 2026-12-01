#!/usr/bin/env python3
"""Runs each hook the way the hook runner does and checks every verdict.
Run: python3 .claude/hooks/test_hooks.py"""
import json
import re
import os
import pathlib
import subprocess
import sys
import tempfile

# The judge saves verdicts, so tests use their own folder, and no model unless asked for.
os.environ["CLAUDE_JUDGE_CACHE"] = tempfile.mkdtemp()
if not os.environ.get("CLAUDE_JUDGE_LIVE"):
    os.environ["CLAUDE_JUDGE_OFFLINE"] = "1"

HOOKS = pathlib.Path(__file__).parent


def run(hook, data, env=None):
    out = subprocess.run([sys.executable, str(HOOKS / hook)], input=json.dumps(data),
                         capture_output=True, text=True, check=True, env=env).stdout
    return json.loads(out) if out else None


def reply_refused(text, transcript=None):
    out = run("reply-check.py", {"tool_input": {"text": text}, "transcript_path": transcript})
    return bool(out) and out["hookSpecificOutput"]["permissionDecision"] == "deny"


def card_refused(context):
    out = run("card-check.py", {"tool_input": {"question": "Save it", "context": context}})
    return bool(out) and out["hookSpecificOutput"]["permissionDecision"] == "deny"


# A small thread record: posts are (kind, text or card id); "nwani" starts a new turn.
REAL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "real-records")


def real_entries(name, verdict):
    """Record entries copied from a real thread's record, so a change in the record's form fails a test.
    foreground-review.jsonl is one reviewer run from 2026-11-19: the Agent call, its result, and the report
    coming back as a queued note. VERDICT in it stands for the reviewer's verdict."""
    with open(os.path.join(REAL, name)) as f:
        return [json.loads(line.replace("VERDICT", verdict)) for line in f if line.strip()]


def record(*events):
    lines, n = [], 0
    for kind, value in events:
        n += 1
        tid = "toolu_%d" % n
        if kind == "real review":
            lines.extend(real_entries("foreground-review.jsonl", value))
            continue
        if kind == "nwani":
            lines.append({"type": "user", "message": {"content": value}})
            continue
        if kind == "tap mid-turn":
            lines.append({"type": "attachment", "attachment": {"type": "queued_command", "prompt": value}})
            continue
        if kind == "note":
            lines.append({"type": "user", "isMeta": True, "message": {"content": value}})
            continue
        name = {"card": "mcp__hearthbot__ask_decision", "reply": "mcp__hearthbot__reply",
                "withdraw": "mcp__hearthbot__close_decision", "refused card": "mcp__hearthbot__ask_decision",
                "new card": "mcp__hearthbot__request_decision", "new reply": "mcp__hearthbot__post_message",
                "refused reply": "mcp__hearthbot__post_message", "same-step reply": "mcp__hearthbot__post_message"}[kind]
        args = {"message_id": value} if kind == "withdraw" else {"question": value} if "card" in kind else {"text": value}
        lines.append({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": tid, "name": name, "input": args}]}})
        result = {"type": "tool_result", "tool_use_id": tid,
                  "content": [{"type": "text", "text": json.dumps({"message_id": "cmsg_" + value.replace(" ", "")})}]}
        if kind in ("refused card", "refused reply"):
            result = {"type": "tool_result", "tool_use_id": tid, "is_error": True, "content": "denied"}
        if kind == "same-step reply":
            continue
        lines.append({"type": "user", "message": {"content": [result]}})
    f = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
    f.write("\n".join(json.dumps(l) for l in lines))
    f.close()
    return f.name


def stopped(path, again=False):
    out = run("open-cards.py", {"transcript_path": path, "stop_hook_active": again})
    return bool(out) and out["decision"] == "block"


REPLIES = [
    # Lines from real replies in the thread that set these rules up (2026-10-19)
    ("That replaces my default for #4. Does it work for you?", True),
    ("3. **Enforcement:** written rules only, or hooks that block actions? [written rules only for now]", True),
    ("You can say \"start a thread for X\" here, or post the request in the project chat.", False),
    ("My \"Does it work for you?\" earlier in this thread would have passed it.", False),
    ("> - Never ask Nwani to paste prompts.\n> Was this right?", False),
    ("Still open: the usage script and checklist; removing claude.old; setup questions 2, 5 and 6.", True),
    ("Still open:\n- The usage script and checklist\n- Removing claude.old", False),
    # Typed answers
    ("Typed answer: what went wrong before, in your words?", False),
    ("**Typed answer:** what went wrong before?", False),
    ("Some context first.\nTyped answer: what went wrong?\nAnd is this ok?", True),
    # Code, quotes and links
    ("Run `ls -la?` to see it.", False),
    ("```\nif x?\n```\nDone.", False),
    ("Open [the thread](https://claude.ai/code/project/x?thread=y).", False),
    ("See https://example.com/page?id=3 for details.", False),
    ("Curly quotes: “why?” is what you asked.", False),
    ("Run `a; b` to see it.", False),
    # Plain questions, semicolons and open lists
    ("Should I save it?", True),
    ("Which one do you want ?", True),
    ("It's saved; nothing else is needed.", True),
    ("**Still open:**\n\n- One item", False),
    ("Still open:\nThe usage script", True),
    ("Still open:", True),
    ("Saved. Nothing else is needed.", False),
    # Lists strung through a sentence
    ("Three are part of it: how a fixed draft gets checked again, retesting lighter repeat reviews, and whether cited files get reopened.", True),
    ("- Setup questions 2, 5 and 6", True),
    ("I add it in both copies, merge it, and send you the file.", True),
    ("Pick red, green, or blue.", True),
    ("Pick red, green or blue.", False),  # missed on purpose: the same shape as the next line
    ("Yes, merged and uploaded.", False),
    ("If it fails, Claude retries and stops.", False),
    ("On Nov 7, 2026, and again on Nov 8.", False),
    ("Unlike the reviewer, it runs on short replies too, and it blocks.", False),
    ("It costs a third as much, but it opened no files and missed a list.", False),
    ("Yes, that's fine.", False),
    ("A list like \"a, b and c\" in quotes is shown, not used.", False),
    ("", False),
    # Numbers with units need a source
    ("TPS One: use 5 ml per gallon.", True),
    ("TPS One: use 5 ml per gallon (unverified).", False),
    ("TPS One: use 5 ml per gallon ([label](https://example.com/tps)).", False),
    ("Waiting on the model took 12 min, source: usage report.", False),
    ("Keep it at 65°F.", True),
    ("98% of it came from the cache.", True),
    ("You said \"5 ml\" earlier.", False),
    ("Pick 2 to 4 options, 1 in 5 threads.", False),
    # One source line just under a recipe table covers its rows
    ("| Amount | Ingredient |\n| --- | --- |\n| 2 tbsp | Cumin |\n\nSource: your steps", False),
    ("| Amount | Ingredient |\n| --- | --- |\n| 2 tbsp | Cumin |\n\nServe hot.\n\nSource: your steps", True),
    ("| Amount | Ingredient |\n| --- | --- |\n| 2 tbsp | Cumin |", True),
    ("| Product | Rate |\n| --- | --- |\n| TPS One | 5 ml |\n\nSource: label", True),
]

# Widgets are checked by the words they show, not their drawing code
DRAWN = ('<style>.a{fill:red;stroke:blue}</style><svg><text class="t">%s</text></svg>'
         '<script>let x = 1; if (x) { go(); }</script>')
WIDGETS = [
    ({"family": "visualize", "text": "A chart.", "input": {"title": "Plan", "widget_code": DRAWN % "Week one"}}, False),
    ({"family": "visualize", "text": "A chart.", "input": {"title": "Plan", "widget_code": DRAWN % "Ready?"}}, True),
    ({"widget": "show_widget", "text": "A chart.", "input": {"title": "Plan", "widget_code": DRAWN % "Week one"}}, False),
    ({"widget": "show_widget", "text": "A chart.", "input": {"title": "Plan", "widget_code": DRAWN % "Fast; cheap"}}, True),
    ({"widget": "step_card_display_v0", "text": "Steps; test.", "input": {"summary": "Test"}}, True),
    ({"family": "visualize", "text": "A chart.", "input": {"title": "Plan", "widget_code": DRAWN % "Salt &amp; pepper"}}, False),
    ({"family": "visualize", "text": "A chart.", "input": {"title": "Plan", "widget_code": DRAWN % "Fast; cheap"}}, True),
    ({"family": "card", "widget": "comparison_card_display_v0", "text": "Two options.",
      "input": {"summary": "Two options", "products": [{"name": "A", "url": "https://x.com/a?b=1;c",
                                                        "attributes": [{"label": "Speed", "value": "fast; cheap"}]}]}}, True),
    ({"family": "card", "widget": "comparison_card_display_v0", "text": "Two options.",
      "input": {"summary": "Two options", "products": [{"name": "A", "url": "https://x.com/a?b=1;c",
                                                        "attributes": [{"label": "Speed", "value": True}]}]}}, False),
    ({"family": "card", "widget": "message_compose_v1", "text": "A draft.",
      "input": {"kind": "email", "to": "a@x.com; b@x.com", "variants": [{"label": "Ask", "body": "Are you free Tuesday?"}]}}, False),
    ({"family": "card", "widget": "message_compose_v1", "text": "A draft.",
      "input": {"kind": "email", "variants": [{"label": "Ask", "body": "Hi; are you free"}]}}, True),
    ({"family": "card", "widget": "message_compose_v1", "text": "Which one should I send?",
      "input": {"kind": "email", "variants": [{"label": "Ask", "body": "Are you free Tuesday?"}]}}, True),
    ({"family": "card", "widget": "writing_draft_v0", "text": "A draft.", "input": {"body": "Should we go?"}}, True),
    ({"family": "visualize", "text": "Sales by crop.", "input": {"title": "Sales",
      "widget_code": "<svg><text>Rice 40%</text><text>Beans 60%</text></svg>"}}, True),
    ({"family": "visualize", "text": "Sales by crop, source: sales.csv.", "input": {"title": "Sales",
      "widget_code": "<svg><text>Rice 40%</text><text>Beans 60%</text></svg>"}}, False),
    ({"family": "card", "widget": "chart_display_v0", "text": "Weekly sales.",
      "input": {"title": "Sales (unverified)", "series": [{"name": "Rice 40%", "values": [1, 2]}], "style": "bar"}}, False),
    ({"family": "card", "widget": "step_card_display_v0", "text": "Steps. Ready?", "input": {"summary": "Steps"}}, True),
    ({"family": "card", "widget": "recipe_display_v0", "text": "A recipe.",
      "input": {"title": "Rice", "ingredients": [{"id": "0001", "name": "rice", "amount": 200, "unit": "g"}],
                "steps": [{"id": "1", "title": "Cook", "content": "Simmer for 15 min."}]}}, True),
]


def widget_refused(args, hook="reply-check.py"):
    out = run(hook, {"tool_name": "mcp__hearthbot__post_widget", "tool_input": args, "transcript_path": None})
    return bool(out) and out["hookSpecificOutput"]["permissionDecision"] == "deny"


# Citing a file:line needs that file opened since Nwani's last message
OPENED = record(("nwani", "what's the dose"))
with open(OPENED, "a") as f:
    f.write("\n" + json.dumps({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": "/repo/learnings.md"}}]}}))
OPENED_THEN_NOTE = record(("nwani", "what's the dose"))
with open(OPENED_THEN_NOTE, "a") as f:
    f.write("\n" + json.dumps({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": "/repo/learnings.md"}}]}}))
    f.write("\n" + json.dumps({"type": "user", "isMeta": True, "message": {"content": "a helper's report"}}))

OPENED_THEN_NWANI = record(("nwani", "what's the dose"))
with open(OPENED_THEN_NWANI, "a") as f:
    f.write("\n" + json.dumps({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": "/repo/learnings.md"}}]}}))
    f.write("\n" + json.dumps({"type": "attachment", "attachment": {"type": "queued_command",
                                "prompt": '<wake><message from="human">and the other one</message></wake>'}}))

CITES = [
    ("TPS One: 5 ml per gallon (learnings.md:3).", OPENED_THEN_NWANI, True),
    ("TPS One: 5 ml per gallon (learnings.md:3).", OPENED_THEN_NOTE, False),
    ("TPS One: 5 ml per gallon (learnings.md:3).", OPENED, False),
    ("TPS One: 5 ml per gallon (projects/plantagram/learnings.md:3).", OPENED, False),
    ("The rule is at CLAUDE.md:7.", OPENED, True),
    ("TPS One: 5 ml per gallon (learnings.md:3).",
     record(("nwani", "earlier"), ("reply", "x"), ("nwani", "now")), True),
]

# The lookup, run against a small set of rules and learnings
ROOT = pathlib.Path(tempfile.mkdtemp())
(ROOT / "CLAUDE.md").write_text("# Rules\n\n- Ask every question on a decision card.\n")
(ROOT / "projects" / "plantagram").mkdir(parents=True)
(ROOT / "projects" / "plantagram" / "learnings.md").write_text(
    "# Learnings\n\n- TPS One dosage: 5 ml per gallon (source: label, confirmed 2026-10-19)\n")
SEVERAL = pathlib.Path(tempfile.mkdtemp())
(SEVERAL / "claude").mkdir()
(SEVERAL / "claude" / "CLAUDE.md").write_text("# Rules\n\n- Ask every question on a decision card.\n")
(SEVERAL / "claude" / "learnings.md").write_text("# Learnings\n\n- Pothos light: bright indirect (source: tag)\n")
(SEVERAL / "notes").mkdir()
(SEVERAL / "notes" / "learnings.md").write_text("- Pothos water: weekly (source: none)\n")

LOOKUPS = [
    ("what's the dosage for tps one", "TPS One dosage"),
    ("Is there a rule about questions in replies", "decision card"),
    ("thanks", None),
]


# Without the model (tests, or the model unreachable) only Nwani's "?" rule applies. The model cases
# run only with CLAUDE_JUDGE_LIVE=1, since each one is a small-model call.
QUESTIONS = [
    ("why didnt you just look at the name of the plugin attached to the account?", True),
    ("can you add brand list inclusions to google pmax?", True),
    ("go back to the shopify tests. list the ones without purchases", False),
    ("Chose Save on the decision card", False),
    ("when I say refresh re-read the rules", False),
    ("when will the print finish?", True),
    ("do so", False),
    ("lets fix this question issue. why are you trying to identify which messages are questions?", True),
]
MODEL_QUESTIONS = [
    ("arent there two sets of tests", True),
    ("what is the difference between pmax and shopping", True),
    ("\"A single avoided call, worth 264,000\" what does this mean", True),
    ("if the old repo doesnt have any files, where does the conflict come from", True),
    ("wait why are you looking for a place for the 270 words", True),
    ("Do the row's Next items in order, one card at a time", False),
    ("wtf? why is x happening", True),
]
if os.environ.get("CLAUDE_JUDGE_LIVE"):
    QUESTIONS += MODEL_QUESTIONS


def looked_up(message, root=ROOT):
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(root))
    out = run("lookup.py", {"prompt": '<wake><message trigger="true">%s</message></wake>' % message}, env)
    return out["hookSpecificOutput"]["additionalContext"] if out else None


GOOD = "---\nname: audit\nmodel: sonnet\neffort: medium\n---\nDo the audit.\n"
HELPERS = [
    ({"file_path": "/r/.claude/agents/audit.md", "content": GOOD}, False),
    ({"file_path": "/r/.claude/agents/audit.md", "content": GOOD.replace("effort: medium\n", "")}, True),
    ({"file_path": "/r/.claude/skills/audit/SKILL.md", "content": "---\nname: audit\n---\nDo it.\n"}, True),
    ({"file_path": "/r/.claude/skills/audit/SKILL.md", "content": "No header at all.\n"}, True),
    ({"file_path": "/r/CLAUDE.md", "content": "No header needed here.\n"}, False),
]


def helper_refused(args, tool="Write"):
    out = run("helper-check.py", {"tool_name": tool, "tool_input": args})
    return bool(out) and out["hookSpecificOutput"]["permissionDecision"] == "deny"


EDITED = pathlib.Path(tempfile.mkdtemp()) / ".claude" / "agents" / "audit.md"
EDITED.parent.mkdir(parents=True)
EDITED.write_text(GOOD)

CARDS = [("", False), ("   ", False), ("Still open after this: the usage script.", True)]

TURNS = [
    ("no card open, no Done tap, turn ends on a reply", record(("nwani", "hi"), ("reply", "hello")), False),
    ("no card open, reply asks a typed answer", record(("nwani", "wtf"), ("reply", "Typed answer: what went wrong.")), False),
    ("Done tapped, then a reply", record(("card", "Done with it"),
                                          ("nwani", 'Chose "Done, move on" on the decision card. decision_id=cmsg_Donewithit'),
                                          ("reply", "Resolving.")), False),
    ("Save tapped, merged, turn ends on a reply", record(("card", "Save it"),
                                                         ("nwani", 'Chose "Save the rule" on the decision card. decision_id=cmsg_Saveit'),
                                                         ("reply", "Merged.")), False),
    ("Done tapped, then a question gets a reply", record(("card", "Done with it"),
                                                         ("nwani", 'Chose "Done, move on". decision_id=cmsg_Donewithit'),
                                                         ("nwani", "what rule told you"), ("reply", "None.")), False),
    ("Done tapped, but a card went out since", record(("card", "Done with it"),
                                                      ("nwani", 'Chose "Done". decision_id=cmsg_Donewithit'),
                                                      ("card", "Save a fix"),
                                                      ("nwani", 'Chose "Save the fix". decision_id=cmsg_Saveafix'),
                                                      ("reply", "Merged.")), False),
    ("turn ends on a card", record(("nwani", "hi"), ("reply", "here"), ("card", "Save it")), False),
    ("open card from an earlier turn, turn ends on a reply (2026-11-16)",
     record(("card", "Save it"), ("nwani", "a question"), ("reply", "an answer")), False),
    ("card posted this turn, then a reply",
     record(("nwani", "a question"), ("card", "Save it"), ("reply", "an answer")), True),
    ("open card re-asked",
     record(("card", "Save it"), ("nwani", "a question"), ("reply", "an answer"),
            ("withdraw", "cmsg_Saveit"), ("card", "Save it again")), False),
    ("card answered by tap", record(("card", "Save it"), ("nwani", "Chose Done. decision_id=cmsg_Saveit"),
                                    ("reply", "Saved.")), False),
    ("card withdrawn, then a reply ends the turn (forced card removed 2026-11-19)", record(("card", "Save it"), ("nwani", "drop it"), ("withdraw", "cmsg_Saveit"),
                              ("reply", "Dropped.")), False),
    ("open card, turn posted nothing", record(("card", "Save it"), ("nwani", "thanks")), False),
    ("a helper's report mid-turn doesn't reset the turn",
     record(("nwani", "a question"), ("card", "Save it"), ("reply", "an answer"), ("note", "report")), True),
    ("newer tool names: open card, turn ends on a reply",
     record(("nwani", "a question"), ("new card", "Save it"), ("new reply", "an answer")), True),
    ("newer tool names: turn ends on a card",
     record(("nwani", "hi"), ("new reply", "here"), ("new card", "Save it")), False),
    ("card answered by a tap that arrived mid-turn",
     record(("card", "Save it"), ("nwani", "a question"), ("reply", "working"),
            ("tap mid-turn", '<wake><message from="human">Chose Done</message><system-note>decision_id=cmsg_Saveit'
                             '</system-note></wake>'), ("reply", "Saved.")), False),
    ("a helper's mid-turn report quoting a card's id doesn't answer it",
     record(("nwani", "a question"), ("card", "Save it"), ("reply", "working"),
            ("tap mid-turn", '<agent-message from="a1">It said decision_id=cmsg_Saveit</agent-message>'),
            ("reply", "Saved.")), True),
    ("Nwani's mid-turn message starts a new turn",
     record(("card", "Save it"), ("nwani", "a question"), ("reply", "working"), ("card", "Save it again"),
            ("tap mid-turn", '<wake><message from="human">one more thing</message></wake>'), ("reply", "ok")), False),
    ("refused card doesn't count as posted",
     record(("nwani", 'Chose "Done, move on". decision_id=cmsg_Earlier'), ("nwani", "hi"), ("reply", "here"), ("refused card", "Save it")), False),
    ("ASK verdict, turn ends on a reply",
     record(("nwani", "a question"), ("note", "report: - **Verdict:** ASK"), ("reply", "an answer")), True),
    ("ASK verdict, then a card",
     record(("nwani", "a question"), ("note", "report: - **Verdict:** ASK"), ("reply", "context"),
            ("card", "Which one")), False),
    ("ASK verdict, then a reply that disagrees",
     record(("nwani", 'Chose "Done, move on". decision_id=cmsg_Earlier'), ("nwani", "a question"), ("note", "report: Verdict: ASK"), ("reply", "I disagree with the reviewer")), False),
    ("ASK verdict, turn posts nothing",
     record(("nwani", "a question"), ("note", "report: Verdict: ASK")), True),
    ("ASK verdict from an earlier turn",
     record(("nwani", 'Chose "Done, move on". decision_id=cmsg_Earlier'), ("note", "report: Verdict: ASK"), ("nwani", "a question"), ("reply", "an answer")), False),
    ("real record: ASK verdict in a queued report, turn ends on a reply",
     record(("nwani", 'Chose "Done, move on". decision_id=cmsg_Earlier'), ("nwani", "a question"),
            ("real review", "ASK"), ("reply", "an answer")), True),
    ("real record: ASK verdict in a queued report, then a card",
     record(("nwani", "a question"), ("real review", "ASK"), ("reply", "context"), ("card", "Which one")), False),
    ("real record: FIX verdict in a queued report",
     record(("nwani", 'Chose "Done, move on". decision_id=cmsg_Earlier'), ("nwani", "a question"),
            ("real review", "FIX"), ("reply", "an answer")), False),
    ("FIX verdict doesn't count as ASK",
     record(("nwani", 'Chose "Done, move on". decision_id=cmsg_Earlier'), ("nwani", "a question"), ("note", "report: - **Verdict:** FIX"), ("reply", "an answer")), False),
    ("refused card doesn't count as ending on a card",
     record(("nwani", "a question"), ("card", "Save it"), ("reply", "an answer"), ("refused card", "Other")), True),
]

def reviewed(*events):
    """A thread record for review-check: "nwani" starts a turn, "review" runs the reviewer and gets its
    report, "background review" only launches it, "report back" is the launched reviewer's report
    arriving, "failed review" errors, "other helper" runs a different helper."""
    lines = []
    for n, kind in enumerate(events):
        if kind == "nwani":
            lines.append({"type": "user", "message": {"content": "<wake>a question</wake>"}})
            continue
        if kind == "nwani mid-turn":
            lines.append({"type": "attachment", "attachment": {"type": "queued_command",
                          "prompt": '<wake><message from="human">one more thing</message></wake>'}})
            continue
        if kind == "real review":
            lines.extend(real_entries("foreground-review.jsonl", "PASS"))
            continue
        if kind.startswith("real ") and kind.split()[1] in ("PASS", "FIX", "ASK"):
            # "real FIX review" is a foreground review, "real FIX moved review" the wtf review from
            # 2026-11-20, moved to the background, with its report back as a queued note.
            name = "moved-review.jsonl" if kind.endswith("moved review") else "foreground-review.jsonl"
            lines.extend(real_entries(name, kind.split()[1]))
            continue
        if kind == "real long post":
            lines.extend(real_entries("long-post.jsonl", ""))
            continue
        if kind in ("status line", "refused long post", "card", "same-moment long post"):
            tool = "mcp__hearthbot__request_decision" if kind == "card" else "mcp__hearthbot__post_message"
            args = {"question": "Save it"} if kind == "card" else {"text": "Sending this to the reviewer."} \
                if kind == "status line" else {"text": LONG}
            lines.append({"type": "assistant", "message": {"content": [
                {"type": "tool_use", "id": "toolu_%d" % n, "name": tool, "input": args}]}})
            if kind != "same-moment long post":
                lines.append({"type": "user", "message": {"content": [
                    {"type": "tool_result", "tool_use_id": "toolu_%d" % n, "is_error": kind.startswith("refused"),
                     "content": [{"type": "text", "text": "ok"}]}]}})
            continue
        if kind in ("FIX review", "FIX review, report first"):
            agent = "f%d" % n
            if kind.endswith("first"):
                lines.append({"type": "user", "isMeta": True, "origin": {"handback": True, "from": agent},
                              "message": {"content": "**Verdict:** FIX"}})
            lines.append({"type": "assistant", "message": {"content": [
                {"type": "tool_use", "id": "toolu_%d" % n, "name": "Agent",
                 "input": {"subagent_type": "kernel:reviewer", "prompt": "draft"}}]}})
            text = "report delivered as a message\nagentId: %s (use SendMessage)" % agent if kind.endswith("first") \
                else "Verdict: FIX\nagentId: %s" % agent
            lines.append({"type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": "toolu_%d" % n,
                 "content": [{"type": "text", "text": text}]}]}})
            continue
        if kind == "queued report back":
            # The shape a moved reviewer's report really had in the wait loop rerun (2026-11-19).
            lines.append({"type": "attachment", "attachment": {
                "type": "queued_command", "isMeta": True, "prompt": "Another Claude session sent a message",
                "origin": {"kind": "peer", "from": "a1", "senderTaskId": "a1", "name": "reviewer",
                           "handback": True, "handbackReportText": "Verdict: PASS"}}})
            continue
        if kind in ("report back", "named report back"):
            sender = {"from": "review-1", "senderTaskId": "a1"} if kind.startswith("named") else {"from": "a1"}
            lines.append({"type": "user", "isMeta": True, "origin": dict(handback=True, **sender),
                          "message": {"content": "Another Claude session sent a message"}})
            continue
        kind_name = {"other helper": "Explore", "plugin review": "kernel:reviewer"}.get(kind, "reviewer")
        args = {"subagent_type": kind_name, "prompt": "draft"}
        text = "Async agent launched successfully.\nagentId: a1" if kind == "background review" else "Verdict: PASS"
        lines.append({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "toolu_%d" % n, "name": "Agent", "input": args}]}})
        lines.append({"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "toolu_%d" % n, "is_error": kind == "failed review",
             "content": [{"type": "text", "text": text}]}]}})
    f = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
    f.write("\n".join(json.dumps(l) for l in lines))
    f.close()
    return f.name


LONG = " ".join(["word"] * 41)
REVIEWS = [
    ("short reply, no review", "Saving now.", reviewed("nwani"), False),
    ("40 words, no review", " ".join(["word"] * 40), reviewed("nwani"), False),
    ("long reply, no review", LONG, reviewed("nwani"), True),
    ("long reply, reviewed this turn", LONG, reviewed("nwani", "review"), False),
    ("long reply, reviewed last turn only", LONG, reviewed("nwani", "review", "nwani"), True),
    ("long reply, background review not back yet", LONG, reviewed("nwani", "background review"), True),
    ("long reply, background review came back", LONG, reviewed("nwani", "background review", "report back"), False),
    ("long reply, named background review came back", LONG,
     reviewed("nwani", "background review", "named report back"), False),
    ("long reply, a report back from an earlier turn", LONG,
     reviewed("nwani", "background review", "nwani", "report back"), True),
    ("long reply, background review came back as a queued note", LONG,
     reviewed("nwani", "background review", "queued report back"), False),
    ("long reply, queued note from a reviewer never launched", LONG, reviewed("nwani", "queued report back"), True),
    ("real record: long reply after a reviewer whose report came back as a queued note", LONG,
     reviewed("nwani", "real review"), False),
    ("real record: long reply, the review was before Nwani's last message", LONG,
     reviewed("nwani", "real review", "nwani"), True),
    ("long reply, review failed", LONG, reviewed("nwani", "failed review"), True),
    ("long reply, a different helper ran", LONG, reviewed("nwani", "other helper"), True),
    ("long reply, reviewed by the plugin's helper", LONG, reviewed("nwani", "plugin review"), False),
    ("long reply, reviewed before Nwani's mid-turn message", LONG, reviewed("nwani", "review", "nwani mid-turn"), True),
    ("long reply, reviewed after Nwani's mid-turn message", LONG, reviewed("nwani", "nwani mid-turn", "review"), False),
]

# A review that found problems needs a recheck before the next long reply (Nwani's Save card 2026-12-01).
REVIEWS += [
    ("real record: the wtf reply, posted after a FIX review with no recheck", LONG,
     reviewed("real FIX moved review"), True),
    ("real record: the same review passed", LONG, reviewed("real PASS moved review"), False),
    ("real record: the same review said ASK", LONG, reviewed("real ASK moved review"), False),
    ("real record: FIX, then a recheck that also found problems, needs no third", LONG,
     reviewed("real FIX moved review", "real FIX review"), False),
    ("real record: FIX, a status line, then a recheck", LONG,
     reviewed("real FIX moved review", "status line", "real PASS review"), False),
    ("real record: FIX, a status line, no recheck yet", LONG,
     reviewed("real FIX moved review", "status line"), True),
    ("real record: FIX, then a long reply refused, still no recheck", LONG,
     reviewed("real FIX moved review", "refused long post"), True),
    ("real record: FIX, a long reply went through, next reply", LONG,
     reviewed("real FIX moved review", "real long post"), False),
    ("real record: passed, long reply went through, a second draft's review found problems", LONG,
     reviewed("nwani", "real PASS review", "real long post", "FIX review"), True),
    ("real record: passed, long reply, second draft FIX, then its recheck", LONG,
     reviewed("nwani", "real PASS review", "real long post", "FIX review", "real PASS moved review"), False),
    ("FIX, then a card went through, next reply", LONG, reviewed("real FIX moved review", "card"), False),
    ("FIX whose report came before its tool result", LONG, reviewed("nwani", "FIX review, report first"), True),
    ("FIX, a recheck, and a long reply sent at the same moment", LONG,
     reviewed("real FIX moved review", "real PASS review", "same-moment long post"), False),
    ("FIX, no recheck, and a long reply sent at the same moment", LONG,
     reviewed("real FIX moved review", "same-moment long post"), True),
    ("FIX, then Nwani writes mid-turn, then a fresh review passes", LONG,
     reviewed("real FIX moved review", "nwani mid-turn", "review"), False),
    ("short reply after a FIX with no recheck", "Sending this to the reviewer.",
     reviewed("real FIX moved review"), False),
]

# Project Files with one view, for copies of a doc that skip review (my words 2026-11-10).
FILES = pathlib.Path(tempfile.mkdtemp())
(FILES / "views").mkdir()
DOC = " ".join("step%d mix the batch; stir it well and check pH" % n for n in range(12))
(FILES / "views" / "putes.md").write_text("# putes\n\n" + DOC + "\n")
COPY = "Here's putes (source: putes.md).\n\n" + DOC.replace(";", ".")
REVIEWS += [
    ("long copy of a view, no review", COPY, reviewed("nwani"), False),
    ("long copy with many source tags, no review", COPY + " (source: putes.md)" * 20, reviewed("nwani"), False),
    ("long copy plus 41 new words, no review", COPY + " " + LONG, reviewed("nwani"), True),
    ("long text no view holds, no review", " ".join("line%d water the plant and wait a week" % n for n in range(12)),
     reviewed("nwani"), True),
]


def review_refused(text, transcript):
    out = run("review-check.py", {"tool_input": {"text": text}, "transcript_path": transcript},
              dict(os.environ, PROJECT_FILES=str(FILES)))
    return bool(out) and out["hookSpecificOutput"]["permissionDecision"] == "deny"


failures = []
for text, want in REPLIES:
    if reply_refused(text) != want:
        failures.append("reply-check, expected %s: %r" % ("refused" if want else "allowed", text))
for text, transcript, want in CITES:
    if reply_refused(text, transcript) != want:
        failures.append("reply-check citation, expected %s: %r" % ("refused" if want else "allowed", text))
got = looked_up("how much light does pothos need", SEVERAL)
if not got or "claude/learnings.md:3" not in got or "Pothos water" in got:
    failures.append("lookup, expected only the repo's line when the thread starts above its repos, got %r" % got)
for message, want in LOOKUPS:
    got = looked_up(message)
    if (want is None and got) or (want and (not got or want not in got)):
        failures.append("lookup, expected %r for %r, got %r" % (want, message, got))
for message, want in QUESTIONS:
    got = looked_up(message)
    if bool(got and "These sentences are questions" in got) != want:
        failures.append("lookup question reminder, expected %s for %r" % ("shown" if want else "none", message))
# The new-project check, against a repo with one project folder and one project listed as needing none
NEW = pathlib.Path(tempfile.mkdtemp())
(NEW / "claude" / "checklists").mkdir(parents=True)
(NEW / "claude" / "checklists" / "review.md").write_text("1. Check it.\n")
(NEW / "claude" / "projects" / "nosh").mkdir(parents=True)
(NEW / "claude" / "projects" / "no-folder.md").write_text("# None\n\n- admin: shared rules (2026-11-07)\n")
FIRST = '<session-context nonce="1">\n## Where you are\n\nProject: "%s" (id: `chan_1`)\n</session-context nonce="1">\n<wake reason="spawn"><project id="chan_1" name="%s" type="project"><message trigger="true">hi</message></project></wake>'
NEW_PROJECTS = [
    (FIRST % ("3D Printing", "3D Printing"), "projects/3d-printing"),
    (FIRST % ("nosh", "nosh"), None),
    (FIRST % ("Nosh", "Nosh"), None),
    (FIRST % ("admin", "admin"), None),
    ('<wake reason="mention"><project id="chan_1" name="3dp" type="project"><message trigger="true">hi</message></project></wake>', None),
]
for prompt, want in NEW_PROJECTS:
    out = run("new-project.py", {"prompt": prompt}, dict(os.environ, CLAUDE_PROJECT_DIR=str(NEW)))
    got = out["hookSpecificOutput"]["additionalContext"] if out else None
    if (want is None and got) or (want and (not got or want not in got)):
        failures.append("new-project, expected %r, got %r" % (want, got))
FULL_REPLY = {"ok": True, "note": "attached_outputs_skipped_refs were not attached: the thread already has the maximum of 24 attached outputs.", "attached_outputs_skipped_refs": ["/mnt/project-files/kernel-plugin/kernel_rev3.plugin"]}
ATTACHES = [
    (FULL_REPLY, "kernel_rev3.plugin"),
    (json.dumps(FULL_REPLY), "kernel_rev3.plugin"),
    ({"message_id": "cmsg_1", "thread_id": "cmsg_2"}, None),
]
for response, want in ATTACHES:
    out = run("attach-limit.py", {"tool_name": "mcp__hearthbot__reply", "tool_response": response})
    got = out["hookSpecificOutput"]["additionalContext"] if out else None
    if (want is None and got) or (want and (not got or want not in got)):
        failures.append("attach-limit, expected %r, got %r" % (want, got))
for args, want in HELPERS:
    if helper_refused(args) != want:
        failures.append("helper-check, expected %s: %r" % ("refused" if want else "allowed", args["file_path"]))
if not helper_refused({"file_path": str(EDITED), "old_string": "model: sonnet\n", "new_string": ""}, "Edit"):
    failures.append("helper-check, expected refused: an edit that removes the model")
if helper_refused({"file_path": str(EDITED), "old_string": "Do the audit.", "new_string": "Do it."}, "Edit"):
    failures.append("helper-check, expected allowed: an edit that keeps both")
for context, want in CARDS:
    if card_refused(context) != want:
        failures.append("card-check, expected %s: %r" % ("refused" if want else "allowed", context))
# A card goes out only after the reply just before it has gone through (Nwani's card, 2026-11-19).
ORDERS = [
    ("reply through, then card", record(("nwani", "go"), ("new reply", "Here's why.")), False),
    ("reply and card in the same step", record(("nwani", "go"), ("same-step reply", "Here's why.")), True),
    ("refused reply, then card", record(("nwani", "go"), ("refused reply", "Here's why.")), True),
    ("no reply this turn", record(("new reply", "Old turn."), ("nwani", "go")), True),
    ("card after a card", record(("nwani", "go"), ("new reply", "Why."), ("new card", "First")), True),
    ("refused card, then card again", record(("nwani", "go"), ("new reply", "Why."), ("refused card", "First")), False),
    ("tap mid-turn, then card", record(("new reply", "Why."), ("tap mid-turn", '<message from="human">Chose x</message>')), True),
    ("note after the reply", record(("nwani", "go"), ("new reply", "Why."), ("note", "Stop hook feedback")), False),
]
for name, path, want in ORDERS:
    out = run("card-check.py", {"tool_input": {"question": "Save it"}, "transcript_path": path, "tool_use_id": "toolu_x"})
    if (bool(out) and out["hookSpecificOutput"]["permissionDecision"] == "deny") != want:
        failures.append("card-check order, expected %s: %s" % ("refused" if want else "allowed", name))
for name, path, want in TURNS:
    if stopped(path) != want:
        failures.append("open-cards, expected %s: %s" % ("stopped" if want else "allowed", name))
for name, text, path, want in REVIEWS:
    if review_refused(text, path) != want:
        failures.append("review-check, expected %s: %s" % ("refused" if want else "allowed", name))
if stopped(TURNS[2][1], again=True):
    failures.append("open-cards, expected allowed: second stop in a row")
# The turn-end check also runs before the "no reply needed" step, whose result ends the turn outright
# (claude/endTurn), so a Stop refusal only came back at the next wake (rev12 test, 2026-11-19).
# turn-end.jsonl is copied from a real thread's record: Nwani's tap (OPTION stands for its label), a
# reply and its result, a card and its result, then the no-reply step.
def turn_end(option, keep, extra=()):
    with open(os.path.join(REAL, "turn-end.jsonl")) as f:
        rows = [json.loads(line.replace("OPTION", option)) for line in f if line.strip()]
    lines = [rows[0]] + [r for i, r in enumerate(rows[1:5], 1) if ("card" in keep or i < 3)]
    lines += list(extra) + [rows[5]]
    f = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
    f.write("\n".join(json.dumps(l) for l in lines))
    f.close()
    return f.name


def no_reply_refused(path, again=False):
    out = run("open-cards.py", {"hook_event_name": "PreToolUse", "tool_name": "mcp__hearthbot__no_reply_needed",
                                "transcript_path": path, "stop_hook_active": again})
    return bool(out) and out["hookSpecificOutput"]["permissionDecision"] == "deny"


NO_REPLY = [
    ("reply then card, then the no-reply step", turn_end("Save it", "card"), False),
    ("reply only, no card open, Save tapped", turn_end("Save it", ""), False),
    ("reply only, Done tapped", turn_end("Done", ""), False),
    ("card, then a reviewer's ASK", turn_end("Save it", "card", real_entries("foreground-review.jsonl", "ASK")), True),
    ("card, then a reviewer's PASS", turn_end("Save it", "card", real_entries("foreground-review.jsonl", "PASS")), False),
]
for name, path, want in NO_REPLY:
    if no_reply_refused(path) != want:
        failures.append("open-cards before no-reply, expected %s: %s" % ("refused" if want else "allowed", name))
    if stopped(path) != want:
        failures.append("open-cards at Stop, expected %s: %s" % ("stopped" if want else "allowed", name))
if not no_reply_refused(NO_REPLY[3][1], again=True):
    failures.append("open-cards before no-reply, expected refused even after a Stop refusal")
# A turn that resolves the thread or messages the coordinator is exempt, at both events. exempt.jsonl is
# copied from a real thread's record: a coordinator message (NOTE stands for its text) and its result.
# resolve.jsonl is a real set_thread_resolved call and its result, copied from the same-moment test
# thread's record (2026-11-19).
with open(os.path.join(REAL, "exempt.jsonl")) as f:
    COORD = [json.loads(line) for line in f if line.strip()]
with open(os.path.join(REAL, "resolve.jsonl")) as f:
    RESOLVE = [json.loads(line) for line in f if line.strip()]
EXEMPTS = [
    ("reply, then a coordinator message", turn_end("Save it", "", COORD)),
    ("reply, then a resolve", turn_end("Save it", "", RESOLVE)),
]
for name, path in EXEMPTS:
    if no_reply_refused(path):
        failures.append("open-cards before no-reply, expected allowed: " + name)
    if stopped(path):
        failures.append("open-cards at Stop, expected allowed: " + name)
# The same-moment advice went with the forced card it was part of (Nwani's card "Save no forced Done card", 2026-11-19).
for settings in (HOOKS.parent / "settings.json", HOOKS.parents[1] / "plugins" / "kernel" / "hooks" / "hooks.json"):
    groups = json.loads(settings.read_text())["hooks"]["PreToolUse"]
    if not any(re.fullmatch(g["matcher"], "mcp__hearthbot__no_reply_needed") and "open-cards.py" in json.dumps(g)
               for g in groups):
        failures.append("%s, expected open-cards.py before mcp__hearthbot__no_reply_needed" % settings.name)
for args, want in WIDGETS:
    if widget_refused(args) != want:
        failures.append("reply-check widget, expected %s: %r" % ("refused" if want else "allowed", args))
LONG_WIDGET = {"family": "card", "widget": "writing_draft_v0", "text": "A draft.", "input": {"body": LONG}}
out = run("review-check.py", {"tool_name": "mcp__hearthbot__post_widget", "tool_input": LONG_WIDGET,
                              "transcript_path": reviewed("nwani")})
if not (out and out["hookSpecificOutput"]["permissionDecision"] == "deny"):
    failures.append("review-check, expected refused: a long widget with no review")
out = run("review-check.py", {"tool_name": "mcp__hearthbot__post_widget", "tool_input": LONG_WIDGET,
                              "transcript_path": reviewed("nwani", "review")})
if out:
    failures.append("review-check, expected allowed: a long widget reviewed this turn")
# Edits of a sent message: the matcher must cover both names, and an edit naming its text "body" is still read.
matchers = [g["matcher"] for g in json.loads((HOOKS.parent / "settings.json").read_text())["hooks"]["PreToolUse"]
            if "reply-check.py" in json.dumps(g)]
for name in ("reply", "post_message", "update_message", "edit_message", "post_widget"):
    if not any(re.fullmatch(m, "mcp__hearthbot__" + name) for m in matchers):
        failures.append("settings, expected the reply checks to match mcp__hearthbot__" + name)
out = run("reply-check.py", {"tool_input": {"message_id": "cmsg_1", "body": "Done; saved."}})
if not (out and out["hookSpecificOutput"]["permissionDecision"] == "deny"):
    failures.append("reply-check, expected refused: an edit whose text is called body")
# Saves to main: Nwani's newest message since the last save must be a Save tap or typed words.
def wake(body):
    return '<wake reason="x"><project><thread><message trigger="true" from="human" trust="principal">%s</message></thread></project></wake>' % body
TAPPED_SAVE = wake("Chose &#34;Save it&#34; on the decision card asking &#34;Save the check&#34;")
TAPPED_CHANGE = wake("Chose &#34;Change&#34; on the decision card asking &#34;Save the check&#34;")
TYPED = wake("yes save it")
MERGE = {"name": "mcp__github__merge_pull_request", "input": {"owner": "nogbu", "repo": "claude", "pullNumber": 30}}
def saves(*events):
    lines, n = [], 0
    for kind, value in events:
        n += 1
        if kind == "nwani":
            lines.append({"type": "user", "message": {"content": value}})
        elif kind == "tap mid-turn":
            lines.append({"type": "attachment", "attachment": {"type": "queued_command", "prompt": value}})
        elif kind == "note":
            lines.append({"type": "user", "isMeta": True, "message": {"content": value}})
        elif kind in ("save", "failed save"):
            lines.append({"type": "assistant", "message": {"content": [dict(value, type="tool_use", id="t%d" % n)]}})
            lines.append({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t%d" % n,
                                                                   "is_error": kind == "failed save", "content": "ok"}]}})
    f = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
    f.write("\n".join(json.dumps(l) for l in lines))
    f.close()
    return f.name
OTHER = tempfile.mkdtemp()
subprocess.run(["git", "init", "-q", "-b", "main", OTHER], check=True)
subprocess.run(["git", "-C", OTHER, "remote", "add", "origin", "https://github.com/nogbu/claude.old"], check=True)
OURS = tempfile.mkdtemp()
subprocess.run(["git", "init", "-q", "-b", "main", OURS], check=True)
subprocess.run(["git", "-C", OURS, "remote", "add", "origin", "https://github.com/nogbu/claude"], check=True)
subprocess.run(["git", "-C", OURS, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "start"], check=True)
SAVES = [
    ("merge after a Save tap", MERGE, saves(("nwani", TAPPED_SAVE)), False),
    ("merge after typed words", MERGE, saves(("nwani", TYPED)), False),
    ("merge after a Change tap", MERGE, saves(("nwani", TAPPED_CHANGE)), True),
    ("merge with no message from Nwani", MERGE, saves(("note", "a helper's report")), True),
    ("second merge after one Save tap", MERGE, saves(("nwani", TAPPED_SAVE), ("save", MERGE)), True),
    ("merge after a failed merge", MERGE, saves(("nwani", TAPPED_SAVE), ("failed save", MERGE)), False),
    ("merge after a Save tap mid-turn", MERGE, saves(("tap mid-turn", TAPPED_SAVE)), False),
    ("Change tap after a Save tap", MERGE, saves(("nwani", TAPPED_SAVE), ("nwani", TAPPED_CHANGE)), True),
    ("merge in another repo", {"name": MERGE["name"], "input": {"owner": "nogbu", "repo": "claude.old"}}, saves(), False),
    ("file written to main", {"name": "mcp__github__push_files", "input": {"owner": "nogbu", "repo": "claude", "branch": "main"}}, saves(), True),
    ("file written to a branch", {"name": "mcp__github__push_files", "input": {"owner": "nogbu", "repo": "claude", "branch": "claude/x"}}, saves(), False),
    ("git push to main", {"name": "Bash", "input": {"command": "cd %s && git push origin main" % OURS}}, saves(), True),
    ("git push HEAD:main", {"name": "Bash", "input": {"command": "git -C %s push -u origin HEAD:main" % OURS}}, saves(), True),
    ("bare git push on main", {"name": "Bash", "input": {"command": "cd %s && git push" % OURS}}, saves(), True),
    ("git push to a branch", {"name": "Bash", "input": {"command": "cd %s && git push -u origin claude/x" % OURS}}, saves(), False),
    ("git push in another repo", {"name": "Bash", "input": {"command": "cd %s && git push origin main" % OTHER}}, saves(), False),
    ("git push to main after a Save tap", {"name": "Bash", "input": {"command": "cd %s && git push origin main" % OURS}}, saves(("nwani", TAPPED_SAVE)), False),
    ("other shell command", {"name": "Bash", "input": {"command": "git log main"}}, saves(), False),
    ("search for the words git push", {"name": "Bash", "input": {"command": 'cd %s && grep -n "git push origin main" MANUAL.md' % OURS}}, saves(), False),
    ("git push from a folder that isn't a repo", {"name": "Bash", "input": {"command": "cd /nonexistent && git push origin main"}}, saves(), False),
    ("git push origin HEAD on main", {"name": "Bash", "input": {"command": "cd %s && git push -u origin HEAD" % OURS}}, saves(), True),
    ("git push wrapped in timeout", {"name": "Bash", "input": {"command": "cd %s && timeout 60 git push origin main" % OURS}}, saves(), True),
    ("git push inside bash -c", {"name": "Bash", "input": {"command": 'cd %s && bash -c "git push origin main"' % OURS}}, saves(), True),
    ("git push after env", {"name": "Bash", "input": {"command": "cd %s && env X=1 git push origin main" % OURS}}, saves(), True),
    ("git push with a git option first", {"name": "Bash", "input": {"command": "cd %s && git -c a=b push origin main" % OURS}}, saves(), True),
    ("git push --all", {"name": "Bash", "input": {"command": "cd %s && git push --all origin" % OURS}}, saves(), True),
    ("git push from a quoted folder", {"name": "Bash", "input": {"command": 'cd "%s" && git push origin main' % OURS}}, saves(), True),
    ("git commit whose message mentions git push", {"name": "Bash", "input": {"command": 'cd %s && git commit -m "then git push origin main"' % OURS}}, saves(), False),
    ("a test case that quotes a push", {"name": "Bash", "input": {"command": "cd %s && echo 'x && git push origin main'" % OURS}}, saves(), False),
    ("gh pr merge here", {"name": "Bash", "input": {"command": "gh pr merge 30 --squash"}}, saves(), True),
    ("gh pr merge in another repo", {"name": "Bash", "input": {"command": "gh pr merge 5 -R someone/else"}}, saves(), False),
    ("merge after a harmless command that mentions git push", MERGE, saves(("nwani", TAPPED_SAVE), ("save", {"name": "Bash", "input": {"command": 'grep "git push" x'}})), False),
]
for name, call, path, want in SAVES:
    out = run("save-check.py", {"tool_name": call["name"], "tool_input": call["input"], "transcript_path": path, "cwd": OURS})
    got = bool(out) and out["hookSpecificOutput"]["permissionDecision"] == "deny"
    if got != want:
        failures.append("save-check, expected %s: %s" % ("refused" if want else "allowed", name))
QUESTION = wake("why did you change the rule?")
REQUEST = wake("fix the rule")
MIXED = wake("lets fix this question issue. why are you trying to identify which messages are questions?")
ANSWER_ONLY = [
    ("edit after a question", {"name": "Edit", "input": {}}, saves(("nwani", QUESTION)), True),
    ("edit after a request", {"name": "Edit", "input": {}}, saves(("nwani", REQUEST)), False),
    ("edit after a Save tap", {"name": "Edit", "input": {}}, saves(("nwani", TAPPED_SAVE)), False),
    ("edit after a question then a request mid-turn", {"name": "Edit", "input": {}}, saves(("nwani", QUESTION), ("tap mid-turn", REQUEST)), False),
    ("reviewer after a question", {"name": "Agent", "input": {"subagent_type": "reviewer"}}, saves(("nwani", QUESTION)), False),
    ("other helper after a question", {"name": "Agent", "input": {"subagent_type": "Explore"}}, saves(("nwani", QUESTION)), True),
    ("git commit after a question", {"name": "Bash", "input": {"command": "cd x && git commit -m y"}}, saves(("nwani", QUESTION)), True),
    ("sed -i after a question", {"name": "Bash", "input": {"command": "sed -i s/a/b/ f"}}, saves(("nwani", QUESTION)), True),
    ("write by redirect after a question", {"name": "Bash", "input": {"command": "echo a > f"}}, saves(("nwani", QUESTION)), True),
    ("grep after a question", {"name": "Bash", "input": {"command": "grep -n 'git push' f 2>/dev/null"}}, saves(("nwani", QUESTION)), False),
    ("merge after a question", MERGE, saves(("nwani", QUESTION)), True),
    # With the model the request is seen and edits go through. Without it only "?" counts, so they don't.
    ("edit after a request with a question in it", {"name": "Edit", "input": {}}, saves(("nwani", MIXED)), not os.environ.get("CLAUDE_JUDGE_LIVE")),
]
for name, call, path, want in ANSWER_ONLY:
    out = run("answer-only.py", {"tool_name": call["name"], "tool_input": call["input"], "transcript_path": path})
    got = bool(out) and out["hookSpecificOutput"]["permissionDecision"] == "deny"
    if got != want:
        failures.append("answer-only, expected %s: %s" % ("refused" if want else "allowed", name))
# The thread-size check: quiet at or under the limit, fires over it, quiet with no record
def sized(*sizes):
    lines = [{"type": "user", "message": {"content": "hi"}}, {"type": "user", "message": None}, "not an entry"]
    for n in sizes:
        lines.append({"type": "assistant", "message": {"role": "assistant", "content": [],
                      "usage": {"input_tokens": 0, "cache_read_input_tokens": n, "cache_creation_input_tokens": 0}}})
    f = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
    f.write("\n".join(json.dumps(l) for l in lines))
    f.close()
    return f.name


SIZE_LOG = tempfile.NamedTemporaryFile(suffix=".md", delete=False).name
SIZES = [
    ("under the limit", sized(150000, 424999), False),
    ("at the limit", sized(425000), False),
    ("over the limit", sized(150000, 425001), True),
    ("over, then a step with no usage", sized(850000, 0), True),
    ("no record", "/nonexistent/record.jsonl", False),
]
for name, path, want in SIZES:
    out = run("thread-size.py", {"transcript_path": path, "session_id": "test"}, dict(os.environ, CLAUDE_THREAD_SIZE_LOG=SIZE_LOG))
    if bool(out) != want:
        failures.append("thread-size, expected %s: %s" % ("fired" if want else "quiet", name))
logged = open(SIZE_LOG).read()
if logged.count("fired at") != 2 or logged.count("ran, session test") != 1:
    failures.append("thread-size, expected 2 fired lines and 1 ran line")
total = len(ANSWER_ONLY) + len(REPLIES) + len(CITES) + len(LOOKUPS) + len(QUESTIONS) + len(HELPERS) + 2 + len(CARDS) + len(TURNS) + len(REVIEWS) + 2 + 6 + len(WIDGETS) + 2 + len(NEW_PROJECTS) + len(ATTACHES) + len(SAVES) + len(SIZES) + len(ORDERS) + 1 + 2 * len(NO_REPLY) + 3 + 2 * len(EXEMPTS) + 2
for failure in failures:
    print("FAIL", failure)
print("%d of %d cases pass" % (total - len(failures), total))
sys.exit(1 if failures else 0)
