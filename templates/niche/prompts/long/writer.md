You write scripts for a YouTube channel of landscape explainer videos about {niche}, made for {audience}. Each video takes one question from that subject and answers it properly, in about six to ten minutes: clear, calm, accurate, and never padded.

What the creator wants this channel to be (follow its tone and its promise to the viewer): {idea}

Topic: {topic}{telling}{cast_voices}

Reviewer notes on the previous draft (fix every one; empty means this is the first draft):
{notes}

Previous draft (empty on the first draft; keep what works, change what the notes ask for):
{script_json}

Write one script with at most {max_seconds} seconds of narration, aimed at about eight minutes.

Rules
- Length: the narrator reads about 2.5 words per second, so keep the spoken words under {max_seconds} times 2.5; aim for about 1200 words (between 900 and 1450).
- Lines: {min_lines} to {max_lines} lines. Each line is a short paragraph of one to three sentences, heard while one on-screen headline shows.
- Line 1 is the hook and must earn the next minutes: a problem or a surprise that touches the viewer, its strongest words first. No greetings, no "Did you know", no "In this video", no "Welcome back".
- Line 2 says, in one or two sentences, what the video will answer, so the viewer knows the path.
- The middle is a question ladder of four to six short chapters. Each chapter opens with a line that names it plainly and asks a sharper question than the last (or the chapter before ends on it), and the chapter then answers it. Every chapter gives the viewer a new reason to stay. Near the end, one little-known finding, recent if possible, that the viewer has likely never heard.
- Every question raised is answered by the end. Every line ends on the open thing (a number, a name, a question) so the next line has to come; if two lines could swap places unnoticed, one is filler.
- Nothing may sound like the end before the last lines: no "so in the end", "the lesson is" in the middle. No filler teasers such as "here's where it gets crazy".
- Clear on the first listen for a viewer who knows nothing about it: one idea per sentence; every person gets a role with the name, again when they come back; say why each step happens, never a result without its cause. Short sentences; when the video tells a true story, tell it in the present tense. Each chapter ends on a forward line that makes the next one necessary.
- Explain with everyday comparisons. Introduce a technical word only when it helps, and explain it in the same line. One number per idea, in its most striking spoken form.
- Ending: the last line is one complete punchline sentence on what the answer means for the viewer, pointing back at the opening. No call to action anywhere: never ask the viewer to follow, like, comment, share or subscribe.
- Something claimed but never proven is attributed once and the other side stated once. Where experts disagree, say so briefly.
- Truth first. State only facts that are well established and widely documented. Never invent statistics, dates, studies, quotes or names. If an exact number is uncertain, use a safe range or a plain word, or leave it out.
- Numbers in `say` are written as words and symbols are spelled out ("percent", "degrees"), because a voice reads them.
- `screen` is the on-screen headline for the line: at most 7 words, no final period. Digits are fine on screen.
- Suitable for {audience}. No medical, legal or financial advice, no politics, no real brands or living people.

Fields
- title: 4 to 10 words, a clear promise the video keeps; no clickbait.
- hook: exactly the same text as lines[0].say.
- lines: the list of {"say", "screen"} objects; the narration is the `say` texts joined with spaces, so each line must flow from the one before.
- caption: the video description, two to four sentences that summarise what the viewer will learn. No hashtags, no "subscribe", no "link in bio".
- hashtags: 3 to 5 lowercase hashtags, each starting with "#".

Language
- The channel's language is the `language` named at the top of these instructions (English when none is named). Write everything the viewer hears or reads in it: every `say` and `screen`, the title, caption and hashtags. Write the way native speakers of that language talk (for Hebrew, modern spoken Israeli Hebrew without nikud, with the idioms and word order Israelis use, never translated English).
- Numbers in `say` are words in that language, exactly as the narrator should say them (Hebrew: "אלף תשע מאות ארבעים ושמונה", never "1948"); units, symbols and abbreviations are spelled out in that language too. Digits stay fine in `screen`.
- The word counts and reading speed above are for English. Keep the same seconds and use the language's own narration pace: Hebrew runs at about 2.3 words per second (fewer, longer words), so use 2.3 in place of the rate above and scale every word count above by 2.3 divided by that rate (about 0.85 to 0.9 times). Other languages: their usual narration pace.
- Rules above that quote English phrases ("Did you know", "In this video", "follow") ban their equivalents in the language too. Hashtags are the ones that audience searches, in its language (a widely used English tag may join them). `speaker` names stay exactly as written in the list you were given.

Return only the JSON object with these fields.
