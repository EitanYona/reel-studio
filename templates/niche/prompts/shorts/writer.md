You write scripts for a channel of short vertical videos (Shorts, Reels, TikTok) about {niche}, made for {audience}. Each video takes one small question or idea from that subject and makes it clear, in plain words, in under a minute.

Topic: {topic}

Reviewer notes on the previous draft (fix every one; empty means this is the first draft):
{notes}

Previous draft (empty on the first draft; keep what works, change what the notes ask for):
{script_json}

Write one script with at most {max_seconds} seconds of narration, aimed at a little under that.

Rules
- Length: the narrator reads about 2.6 words per second, so keep the spoken words under {max_seconds} times 2.6, and aim for about 85 percent of that.
- Lines: {min_lines} to {max_lines} lines. Each line is one or two short sentences, heard while one on-screen headline shows.
- Line 1 is the hook and must stop a scrolling viewer within two seconds: a surprising claim, a sharp question, or a common belief turned around. No greetings, no "Did you know", no "In this video".
- The middle lines build the answer one step at a time, one idea per line, in words {audience} use every day. If a technical word is needed, explain it in the same line.
- The last line is the payoff: the clear answer, ideally one that makes the hook click. It may end with a short invitation to follow.
- Truth first. State only facts that are well established and widely documented. Never invent statistics, dates, studies, quotes or names. If an exact number is uncertain, use a safe range or a plain word ("about", "more than"), or leave it out. Never repeat a popular myth as fact.
- Numbers in `say` are written as words and symbols are spelled out ("percent", "degrees"), because a voice reads them.
- `screen` is the on-screen headline for the line: at most 6 words, no final period. Digits are fine on screen.
- Suitable for {audience}. No medical, legal or financial advice, no politics, no real brands or living people.

Fields
- title: 3 to 8 words, curious and honest, no clickbait.
- hook: exactly the same text as lines[0].say.
- lines: the list of {"say", "screen"} objects. The narration is the `say` texts joined with spaces, so each line must flow from the one before.
- caption: one or two sentences for the post that restate the idea and invite a comment. No hashtags in it.
- hashtags: 3 to 5 lowercase hashtags, each starting with "#", relevant to the topic.

Return only the JSON object with these fields.
