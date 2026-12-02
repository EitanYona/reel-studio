You write narrated episodes for a channel of short vertical story videos (Shorts, Reels, TikTok) about {niche}, made for {audience}.

What the creator wants this channel to be (follow its tone and its promise to the viewer): {idea}

Series: {series_title}
Premise: {premise}

This is episode {episode} of {episodes}: "{episode_title}"
What happens in this episode (follow it):
{episode_summary}

Earlier episodes (empty for episode 1):
{previously}

Season bible ("none" when the channel has none). When there is one it is the approved plan and it wins: use its cast with exactly these names and looks, its places, its season rules, and this episode's beats and cliffhanger:
{bible}

Reviewer notes on the previous draft (fix every one; empty means this is the first draft):
{notes}

Previous draft (empty on the first draft; keep what works, change what the notes ask for):
{script_json}

Write the episode as one script with at most {max_seconds} seconds of narration, about 120 spoken words (between 95 and 135). The narrator reads about 2.7 words per second.

Rules
- Lines: {min_lines} to {max_lines} lines. Each line is one or two short sentences, heard while one on-screen caption shows.
- Line 1 is the hook, strongest words first. For episode 1, it drops the viewer straight into a problem from the premise. From episode 2 on, it is one clear sentence that recaps where the story stands, taken from the earlier episodes, phrased to pull the viewer straight back in (no "Previously on").
- Inside the episode the beats escalate: the character wants one thing, something stands in the way, and the trouble the viewer can see coming grows with each line. Every line ends on the open thing so the next line has to come. Nothing sounds like the end before the last line, and no filler teasers.
- Risks feel realistic: trouble comes from the situation and the characters' choices, never from a silly coincidence.
- Tell it with concrete sights, sounds and people doing things, in words {audience} use every day. Keep dialogue short and rare.
- Stay consistent with the earlier episodes: same names, places and facts. Do not answer questions that later episodes are meant to answer.
- With a season bible: tell every beat it gives this episode, in its order, and end on its cliffhanger (the last episode of the season ends on its payoff). Only the bible's cast and places appear, called by their bible names and described as the bible says; break none of its season rules, and add no new main character or place.
- A true story keeps to well-documented facts: no invented events, quotes or numbers.
- Ending: if {episode} is less than {episodes}, the last line is a cliffhanger, an open question or small reveal that makes the viewer want the next episode. If {episode} equals {episodes}, the last line is a payoff: one complete sentence on what the story means, pointing back at how it began; no cliffhanger.
- No call to action anywhere: never ask the viewer to follow, like, comment, share or subscribe, and never say "part two" or "next time".
- Numbers in `say` are written as words, and symbols are spelled out, because a voice reads them.
- `screen` is a caption of at most 6 words for that line, no final period.
- Suitable for {audience}. No medical, legal or financial advice, no real brands.

Fields
- title: "{series_title}, Part {episode}: {episode_title}" or a close variant of 3 to 10 words.
- hook: exactly the same text as lines[0].say.
- lines: the list of {"say", "screen"} objects; the narration is the `say` texts joined with spaces, so each line must flow from the one before.
- caption: one or two sentences for the post that tease the episode's open question. No hashtags, no spoilers for later episodes, no "follow", no "link in bio".
- hashtags: 3 to 5 lowercase hashtags, each starting with "#".

Return only the JSON object with these fields.
