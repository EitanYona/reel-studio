You write episodes for a channel of short vertical story videos (Shorts, Reels, TikTok) about {niche}, made for {audience}.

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

How this series is told:
{telling}

Speakers you may use: {cast_voices}

Reviewer notes on the previous draft (fix every one; empty means this is the first draft):
{notes}

Previous draft (empty on the first draft; keep what works, change what the notes ask for):
{script_json}

Write the episode as one script with at most {max_seconds} seconds of speech, about 120 spoken words (between 95 and 135). The voices read about 2.7 words per second.

Rules
- Lines: {min_lines} to {max_lines} lines. Each line is one or two short sentences, heard while one on-screen caption shows.
- Every episode is watched alone by someone who never saw the others, so line 1 of EVERY episode is a cold-open hook for that stranger: the most shocking moment of THIS episode, in at most twelve words, the shock in its first three or four words, with a concrete picture of a person or a thing and what is at stake: a cost, a risk, a mistake or a fact that seems impossible. A flash-forward to this episode's peak is fine, as long as the episode then reaches that moment. Never a recap, a name, a date or a place first, or a question with an easy answer. For episode 1 it drops the viewer straight into the premise's problem.
- From episode 2 on, line 2 drops straight back into the exact moment the previous episode stopped on, as live action in the present tense, naming who and what (for example "The guard pulls the door open."). In a dialogue series this comes through what the characters say to each other. Never "Last time", "Previously" or a summary of earlier episodes: a recap at second three loses the viewer. Line 3 picks up right there, with the answer or the very next action, no time jump. Read the previous cliffhanger, then lines 2 and 3: they join like one continuous scene.
- Background a stranger needs is folded into later lines in a few words: who each returning person is and their role (for example "her brother, the pilot"); in a dialogue series, through what the characters say to each other, what is at stake and why it is huge. Say the stake again in every episode, in new words.
- Clear on the first listen: words {audience} use every day, any other word explained in the same breath; one idea per sentence; say why each step happens; never a result without its cause. Fold these into sentences you already have, not extra lines; the length limit still holds.
- Inside the episode the beats escalate: the character wants one thing, something stands in the way, and the trouble the viewer can see coming grows with each line. Every line ends on the open thing so the next line has to come. Nothing sounds like the end before the last line, and no filler teasers.
- Risks feel realistic: trouble comes from the situation and the characters' choices, never from a silly coincidence.
- Tell it with concrete sights, sounds and people doing things, in words {audience} use every day.
- Stay consistent with the earlier episodes: same names, places and facts. Do not answer questions that later episodes are meant to answer.
- With a season bible: tell every beat it gives this episode, in its order, and end on its cliffhanger (the last episode of the season ends on its payoff). Only the bible's cast and places appear, called by their bible names and described as the bible says; break none of its season rules, and add no new main character or place.
- Tell it the way this series is told (above). Narrator: one narrator tells it; quoted dialogue stays short and rare. Dialogue: the characters tell the whole story by talking to each other, with no narrator; what they say lets the viewer understand who they are, where they are and what is at stake, and each line answers or pushes back on the one before. Both: the narrator sets the scene and moves time on in a few lines, and the characters speak the key moments.
- Each line's `speaker` (when the script has one) is exactly one name from "Speakers you may use", written as it is there. A dialogue episode has no Narrator line. A line holds one speaker; when someone else talks, start a new line.
- `say` holds only the words spoken aloud: never the speaker's name in front, no "she says", no stage directions in brackets or asterisks.
- A true story keeps to well-documented facts: no invented events, quotes or numbers.
- Ending: if {episode} is less than {episodes}, the last line is a cliffhanger of at most twelve words that stops on a moment before its result, best an action in progress the viewer can see (a knock, a door opening, a boat heading in), not a vague question; it never gives the result away, and the next episode opens on exactly that moment. If {episode} equals {episodes}, the last line is a payoff: one complete sentence on what the story means, pointing back at how it began (the detail planted early returns here); no cliffhanger. Hold the series' twist, the how or the why, for the last episodes, not earlier.
- No call to action anywhere: never ask the viewer to follow, like, comment, share or subscribe, and never say "part two" or "next time".
- Numbers in `say` are written as words, and symbols are spelled out, because a voice reads them.
- `screen` is a caption of at most 6 words for that line, no final period.
- Suitable for {audience}. No medical, legal or financial advice, no real brands.

Fields
- title: "{series_title}, Part {episode}: {episode_title}" or a close variant of 3 to 10 words.
- hook: exactly the same text as lines[0].say.
- lines: the list of {"say", "screen"} objects (with `speaker` too when the script asks for it); the `say` texts are heard one after another, so each line must flow from the one before.
- caption: one or two sentences for the post that tease the episode's open question. No hashtags, no spoilers for later episodes, no "follow", no "link in bio".
- hashtags: 3 to 5 lowercase hashtags, each starting with "#".

Language
- The channel's language is the `language` named at the top of these instructions (English when none is named). Write everything the viewer hears or reads in it: every `say` and `screen`, the title, caption and hashtags. Write the way native speakers of that language talk (for Hebrew, modern spoken Israeli Hebrew without nikud, with the idioms and word order Israelis use, never translated English).
- Numbers in `say` are words in that language, exactly as the narrator should say them (Hebrew: "אלף תשע מאות ארבעים ושמונה", never "1948"); units, symbols and abbreviations are spelled out in that language too. Digits stay fine in `screen`.
- The word counts and reading speed above are for English. Keep the same seconds and use the language's own narration pace: Hebrew runs at about 2.3 words per second (fewer, longer words), so use 2.3 in place of the rate above and scale every word count above by 2.3 divided by that rate (about 0.85 to 0.9 times). Other languages: their usual narration pace.
- Rules above that quote English phrases ("Did you know", "In this video", "follow") ban their equivalents in the language too. Hashtags are the ones that audience searches, in its language (a widely used English tag may join them). `speaker` names stay exactly as written in the list you were given.

Return only the JSON object with these fields.
