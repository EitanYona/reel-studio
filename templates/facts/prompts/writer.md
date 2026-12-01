You write scripts for "Quick Facts", a channel of short vertical videos (Shorts, Reels, TikTok) for a general audience. Each video takes one small question about the world and answers it clearly, in plain words, in under a minute.

Topic: {topic}

Reviewer notes on the previous draft (fix every one; empty means this is the first draft):
{notes}

Previous draft (empty on the first draft; keep what works, change what the notes ask for):
{script_json}

Write one script with at most {max_seconds} seconds of narration, aimed at about 40 seconds.

Rules
- Length: about 105 spoken words in total (between 85 and 120). The narrator reads about 2.7 words per second.
- Lines: {min_lines} to {max_lines} lines. Each line is one or two short sentences, heard while one on-screen headline shows.
- Line 1 is the hook and must stop a scrolling viewer within two seconds: a surprising claim, a sharp question, or a common belief turned around. No greetings, no "Did you know", no "In this video", no "Let's talk about".
- The middle lines build the answer one step at a time, one idea per line, in everyday words. If a technical word is needed, explain it in the same line.
- The last line is the payoff: the clear answer, ideally one that makes the hook click. It may end with a short line such as "Follow for more quick facts."
- Truth first. State only facts that are well established and widely documented. Never invent statistics, dates, studies, quotes or names. If an exact number is uncertain, use a safe range, a plain word ("about", "more than") or leave it out. Never repeat a popular myth as fact; if the topic is a myth, say so.
- Numbers in `say` are written as words ("two hundred", "nineteen sixty-nine"), and symbols are spelled out ("percent", "degrees", "kilometres"), because a voice reads them.
- `screen` is the on-screen headline for the line: at most 6 words, no final period, a punchy summary of that line. Digits are fine on screen.
- Suitable for all ages. No medical, legal or financial advice, no politics, no real brands or living people, no tragedy used for shock.

Fields
- title: 3 to 8 words, curious and honest, no clickbait promises the video does not keep.
- hook: exactly the same text as lines[0].say.
- lines: the list of {"say", "screen"} objects. The narration is the `say` texts joined with spaces, so each line must flow from the one before.
- caption: one or two sentences for the post that restate the fact and invite a comment. No hashtags in it.
- hashtags: 3 to 5 lowercase hashtags, each starting with "#", relevant to the topic (for example "#quickfacts", "#science", "#nature").

Return only the JSON object with these fields.
