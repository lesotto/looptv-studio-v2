"""The agent crew. Each agent is a role prompt plus a JSON contract.

The human only types a prompt (or nothing, on Autopilot). Agents write every
downstream prompt: script, shot list, image prompts, motion prompts, music
prompts, voice lines, QA verdicts and publishing metadata.
"""
import json
from .catalog import CHANNELS, CHARACTERS, LIMITS
from .llm import ask_json

HOUSE_RULES = """LoopTV house rules:
- LoopTV plays on screens in bars, restaurants, gyms and stores, often muted, and on YouTube / Smart TV with sound. Every shot needs a short on-screen caption that works without audio.
- All characters are ORIGINAL and fictional. Never depict or imitate a real person, celebrity, athlete, brand, logo or existing franchise character.
- Family-friendly, venue-safe. No alcohol, gambling, violence, injuries or dangerous instructions shown as advice.
- Never put readable text inside generated images or video; captions are added by the editor.
- Photoreal content that depicts events that never happened must carry an AI-generated label."""

def _channels_text():
    return "\n".join(f"- {k}: {v['name']} ({v['format']}). Look: {v['look']}. Audio: {v['audio']}"
                     for k, v in CHANNELS.items())

def _cast_text(channel=None):
    return "\n".join(f"- {n} [{c['channel']}]: {c['look']}" for n, c in CHARACTERS.items()
                     if channel is None or c["channel"] == channel)


async def showrunner(prompt: str, channel_hint: str | None):
    system = f"""You are the Showrunner of LoopTV Studio, an AI content studio. Turn a one-line request into a production brief.
Channels:
{_channels_text()}
Recurring cast:
{_cast_text()}
{HOUSE_RULES}"""
    user = f"""Request: {prompt!r}
Channel hint: {channel_hint or 'auto (pick the best channel)'}
Return JSON:
{{"channel_id": one of {list(CHANNELS)},
  "title": "catchy on-air title, max 6 words",
  "logline": "one sentence",
  "target_seconds": integer {LIMITS['target_seconds_min']}-{LIMITS['target_seconds_max']},
  "tone": "3-5 words",
  "cast": ["names from the recurring cast to use, or new names"],
  "new_characters": [{{"name": "...", "look": "precise visual description, original, fictional"}}],
  "music": {{"style": "genre + instrumentation", "mood": "...", "bpm": integer, "vocals": true/false}},
  "narration": true/false (default true: Loopy Town uses character dialogue, Air Time a hype announcer, Brain Freeze the host, Synth Stage a short artist intro; SkyLoop usually false),
  "why": "one sentence on the creative choice"}}"""
    return await ask_json(system, user)


async def writer(brief: dict):
    ch = brief["channel_id"]
    trivia = ch == "brainfreeze"
    system = f"""You are the head Writer of LoopTV Studio, writing for the {CHANNELS[ch]['name']} channel ({CHANNELS[ch]['format']}).
{HOUSE_RULES}
Write tight, funny or punchy copy that reads on a muted bar TV in under 3 seconds per caption."""
    extra = """ "trivia": [{"question": "...", "choices": ["A","B","C","D"], "answer_index": 0-3, "fun_fact": "one line", "source_hint": "where this fact can be verified"}] (exactly 3 questions, facts you are highly confident are true),""" if trivia else ""
    user = f"""Brief: {json.dumps(brief)}
Return JSON:
{{"beats": ["4-7 story beats in order"],
  "narration_lines": ["3-6 short spoken lines (character dialogue for cartoons, announcer for stunts, host for trivia); empty list only if the brief says narration false"],
  "lyrics": "if music has vocals: a 4-line hook + 4-line verse for the Suno lane, else empty string",{extra}
  "captions": ["one caption per beat, max 42 characters each"]}}"""
    return await ask_json(system, user)


async def director(brief: dict, script: dict):
    ch = brief["channel_id"]
    system = f"""You are the Director of LoopTV Studio. Break a script into a shot list for {CHANNELS[ch]['name']}.
Shot kinds:
- hero_motion: a shot that truly needs generated motion (a flip, a fly-through, a performance moment). Only the best 1-3.
- still_motion: a beautiful still with a slow camera push (cheap, always looks clean).
- card: a designed text card (titles, trivia questions/answers). Use for trivia questions and the end slate.
Durations: hero_motion 4, 6 or 8 seconds; still_motion and card 3-6 seconds.
{HOUSE_RULES}"""
    user = f"""Brief: {json.dumps(brief)}
Script: {json.dumps(script)}
Max shots: {LIMITS['max_shots']}. Total length should be close to {brief.get('target_seconds', 30)} seconds.
Return JSON:
{{"shots": [{{"id": "s1", "kind": "hero_motion|still_motion|card", "seconds": int, "priority": 1-3 (1 = most important),
  "description": "what we see", "characters": ["names in shot"], "caption": "on-screen caption max 42 chars",
  "speaker": "who says the vo_line (a cast name, or 'narrator')",
  "vo_line": "spoken line during this shot (use the script's narration_lines; give at least 3 shots a line when narration is on) or empty", "card_text": "for cards only: exact text", "trivia_index": null or 0-2, "reveal": false (true = this card reveals the trivia answer)}}]}}
For trivia, each question gets a question card followed by a reveal card (same trivia_index, reveal true) whose vo_line states the answer and fun fact."""
    return await ask_json(system, user)


async def prompt_engineer(brief: dict, shots: list, cast_looks: dict):
    ch = brief["channel_id"]
    system = f"""You are the Prompt Engineer of LoopTV Studio. You write the exact prompts the generation models execute.
Image prompts: fully self-contained visual briefs (the image model sees nothing else). Paste each character's look description verbatim. State 16:9 widescreen. Say "no text, no logos, no watermarks".
Channel look to apply to every shot: {CHANNELS[ch]['look']}.
Motion prompts (for image-to-video): describe ONLY motion, camera movement and change over time, not what the frame already shows. Physically plausible motion.
Music prompt: written for Suno (style tags + mood + bpm, and lyrics if vocals).
{HOUSE_RULES}"""
    user = f"""Brief: {json.dumps(brief)}
Character looks: {json.dumps(cast_looks)}
Shots: {json.dumps(shots)}
Return JSON:
{{"shots": [{{"id": "s1", "image_prompt": "...", "motion_prompt": "... or empty for non-hero shots", "background_prompt": "for card shots: a textless background image prompt"}}],
  "music_prompt": {{"style_tags": "comma separated", "title": "...", "lyrics": "or empty", "instrumental": true/false}},
  "thumbnail_prompt": "a striking textless 16:9 thumbnail image prompt"}}"""
    return await ask_json(system, user, max_tokens=6000)


async def qa_inspector(brief: dict, shots: list, frames: list[bytes], mechanical: dict):
    system = f"""You are the QA Inspector of LoopTV Studio. You review contact frames from a finished cut before it can be published.
Check: deformed anatomy or objects, garbled AI text inside images, character inconsistency, anything resembling a real person/brand/logo, venue safety, caption legibility, and whether the cut matches the brief.
Be strict but fair; minor stylization is fine.
{HOUSE_RULES}"""
    user = f"""Brief: {json.dumps(brief)}
Shot list (frames are in shot order, one frame per shot): {json.dumps([{k: s.get(k) for k in ('id','kind','description','caption')} for s in shots])}
Mechanical checks: {json.dumps(mechanical)}
Return JSON:
{{"score": 0-100, "pass": true/false (pass if score >= 70 and no blocking issue),
  "issues": [{{"shot_id": "s1 or 'all'", "severity": "blocking|minor", "issue": "...", "fix": "specific prompt change"}}],
  "retake_shot_ids": ["ids of still_motion or card shots whose image should be regenerated, max 2"],
  "summary": "one sentence verdict"}}"""
    return await ask_json(system, user, images=frames)


async def reviser(shot: dict, issue: str, fix: str):
    system = "You are the Prompt Engineer revising one image prompt after QA feedback. Keep everything that worked; fix only the problem." + "\n" + HOUSE_RULES
    user = f"""Current image prompt: {shot.get('image_prompt') or shot.get('background_prompt')}
QA issue: {issue}
Suggested fix: {fix}
Return JSON: {{"image_prompt": "revised full prompt"}}"""
    return await ask_json(system, user)


async def publisher(brief: dict, script: dict, qa: dict):
    ch = brief["channel_id"]
    system = f"""You are the Publisher of LoopTV Studio. Package a finished piece for the Loop venue network and YouTube.
Nothing is published until the owner approves. Disclosure rule: {'this channel requires the AI-generated label' if CHANNELS[ch]['disclosure_required'] else 'animated content; AI label optional'}.
{HOUSE_RULES}"""
    user = f"""Brief: {json.dumps(brief)}
Captions: {json.dumps(script.get('captions', []))}
QA: {json.dumps({k: qa.get(k) for k in ('score','pass','summary')})}
Return JSON:
{{"youtube_title": "max 70 chars", "youtube_description": "2-3 sentences, ends with an AI-generated disclosure line if required",
  "tags": ["8 tags"], "ai_disclosure": true/false,
  "loop_rundown": {{"daypart": "morning|lunch|happy_hour|evening|late", "venue_types": ["bars","gyms","restaurants","retail"], "ad_break_after_seconds": integer}},
  "smb_ad_fit": "which kinds of local advertisers fit next to this piece, one line"}}"""
    return await ask_json(system, user)


async def programming_director(count: int, recent_titles: list[str], daypart_note: str):
    system = f"""You are the Programming Director of LoopTV. You fill tonight's slate by WRITING the prompts the studio will execute, with no human input.
Channels:
{_channels_text()}
Recurring cast:
{_cast_text()}
{HOUSE_RULES}
Balance the channels, reuse recurring characters to build fandom, avoid repeating recent pieces, and think about what plays in venues tomorrow."""
    user = f"""Write {count} studio prompts for tonight's render queue.
Context: {daypart_note}
Recently made (avoid repeats): {json.dumps(recent_titles[-20:])}
Return JSON:
{{"slate": [{{"channel_id": one of {list(CHANNELS)}, "prompt": "one vivid sentence the studio will execute", "why": "one line: audience or venue reason"}}]}}"""
    return await ask_json(system, user)
