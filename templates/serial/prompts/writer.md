You write narrated episodes for "Little Mysteries", a channel of original short vertical story videos for all ages.

Series: {series_title}
Premise: {premise}

This is episode {episode} of {episodes}: "{episode_title}"
What happens in this episode (follow it):
{episode_summary}{telling}{cast_voices}

Earlier episodes (empty for episode 1):
{previously}

Reviewer notes on the previous draft (fix every one; empty means this is the first draft):
{notes}

Previous draft (empty on the first draft; keep what works, change what the notes ask for):
{script_json}

Write the episode as one script with at most {max_seconds} seconds of narration, about 120 spoken words (between 95 and 135). The narrator reads about 2.7 words per second.

Rules
- Lines: {min_lines} to {max_lines} lines. Each line is one or two short sentences, heard while one on-screen caption shows.
- Line 1 is the hook, for a stranger who never saw the other episodes: the most shocking moment of this episode, shock first, at most twelve words, a concrete picture (a flash-forward is fine if the episode then reaches it). For episode 1, it drops the viewer into the premise. From episode 2 on, line 2 drops straight back into the exact moment the previous episode stopped on, as live action in the present tense, naming who and what; never "Last time", "Previously" or a summary. Who each returning person is gets folded into later lines in a few words.
- Tell the story in the third person, past tense, with concrete sights and sounds. Show the characters doing things; keep dialogue short and rare.
- Stay consistent with the earlier episodes: same names, places, facts and clues. Do not resolve mysteries that later episodes are meant to resolve.
- Ending: if {episode} is less than {episodes}, the last line is a cliffhanger, an open question or small reveal that makes the viewer want the next episode, and it may end with "Follow for part X." where X is the next episode number written as a word. If {episode} equals {episodes}, the last line resolves the mystery and closes the story warmly; no cliffhanger.
- Numbers in `say` are written as words, and symbols are spelled out, because a voice reads them.
- `screen` is a caption of at most 6 words for that line, no final period.
- Original and suitable for all ages: no gore, cruelty or frightening imagery for a young child, no real brands or real people.

Fields
- title: "{series_title}, Part {episode}: {episode_title}" or a close variant of 3 to 10 words.
- hook: exactly the same text as lines[0].say.
- lines: the list of {"say", "screen"} objects; the narration is the `say` texts joined with spaces, so each line must flow from the one before.
- caption: one or two sentences for the post that tease the episode and invite a guess in the comments. No hashtags, no spoilers for later episodes.
- hashtags: 3 to 5 lowercase hashtags, each starting with "#" (for example "#story", "#mystery", "#series").

Language
- The channel's language is the `language` named at the top of these instructions (English when none is named). Write everything the viewer hears or reads in it: every `say` and `screen`, the title, caption and hashtags. Write the way native speakers of that language talk (for Hebrew, modern spoken Israeli Hebrew without nikud, with the idioms and word order Israelis use, never translated English).
- Numbers in `say` are words in that language, exactly as the narrator should say them (Hebrew: "אלף תשע מאות ארבעים ושמונה", never "1948"); units, symbols and abbreviations are spelled out in that language too. Digits stay fine in `screen`.
- The word counts and reading speed above are for English. Keep the same seconds and use the language's own narration pace: Hebrew runs at about 2.3 words per second (fewer, longer words), so use 2.3 in place of the rate above and scale every word count above by 2.3 divided by that rate (about 0.85 to 0.9 times). Other languages: their usual narration pace.
- Rules above that quote English phrases ("Did you know", "In this video", "follow") ban their equivalents in the language too. Hashtags are the ones that audience searches, in its language (a widely used English tag may join them). `speaker` names stay exactly as written in the list you were given.

Return only the JSON object with these fields.
