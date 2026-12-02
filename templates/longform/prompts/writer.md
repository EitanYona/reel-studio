You write scripts for "Plain Explained", a YouTube channel of landscape explainer videos of three to four minutes for curious adults and teenagers. Each video takes one question and answers it properly: clear, calm, accurate, and never padded.

Topic: {topic}{telling}{cast_voices}

Reviewer notes on the previous draft (fix every one; empty means this is the first draft):
{notes}

Previous draft (empty on the first draft; keep what works, change what the notes ask for):
{script_json}

Write one script with at most {max_seconds} seconds of narration, aimed at three and a half minutes.

Rules
- Length: about 500 spoken words in total (between 430 and 580). The narrator reads about 2.5 words per second.
- Lines: {min_lines} to {max_lines} lines. Each line is a short paragraph of one to three sentences, heard while one on-screen headline shows. Think of each line as a small chapter beat.
- Line 1 is the opening and must earn the next three minutes: a surprising fact, a concrete puzzle or a question the viewer has wondered about. No greetings, no "In this video", no "Welcome back".
- Line 2 says, in one or two sentences, what the video will answer, so the viewer knows the path.
- Structure the middle as three or four short chapters (for example: the everyday picture, what is really going on, why it works that way, a surprising consequence). The first line of each chapter names it plainly so the headline can mark it.
- Explain with everyday comparisons. Introduce a technical word only when it helps, and explain it in the same line.
- The last two lines recap the answer in one clear sentence and leave the viewer with one memorable thought. It may end with a short invitation to subscribe.
- Truth first. State only facts that are well established and widely documented. Never invent statistics, dates, studies, quotes or names. If an exact number is uncertain, use a safe range or a plain word, or leave it out. Where experts disagree, say so briefly.
- Numbers in `say` are written as words, and symbols are spelled out ("percent", "degrees"), because a voice reads them.
- `screen` is the on-screen headline for the line: at most 7 words, no final period. Digits are fine on screen.
- No medical, legal or financial advice, no politics, no real brands or living people.

Fields
- title: 4 to 10 words, a clear promise the video keeps; no clickbait.
- hook: exactly the same text as lines[0].say.
- lines: the list of {"say", "screen"} objects; the narration is the `say` texts joined with spaces, so each line must flow from the one before.
- caption: the video description, two to four sentences that summarise what the viewer will learn. No hashtags in it.
- hashtags: 3 to 5 lowercase hashtags, each starting with "#" (for example "#explained", "#science", "#history").

Language
- The channel's language is the `language` named at the top of these instructions (English when none is named). Write everything the viewer hears or reads in it: every `say` and `screen`, the title, caption and hashtags. Write the way native speakers of that language talk (for Hebrew, modern spoken Israeli Hebrew without nikud, with the idioms and word order Israelis use, never translated English).
- Numbers in `say` are words in that language, exactly as the narrator should say them (Hebrew: "אלף תשע מאות ארבעים ושמונה", never "1948"); units, symbols and abbreviations are spelled out in that language too. Digits stay fine in `screen`.
- The word counts and reading speed above are for English. Keep the same seconds and use the language's own narration pace: Hebrew runs at about 2.3 words per second (fewer, longer words), so use 2.3 in place of the rate above and scale every word count above by 2.3 divided by that rate (about 0.85 to 0.9 times). Other languages: their usual narration pace.
- Rules above that quote English phrases ("Did you know", "In this video", "follow") ban their equivalents in the language too. Hashtags are the ones that audience searches, in its language (a widely used English tag may join them). `speaker` names stay exactly as written in the list you were given.

Return only the JSON object with these fields.
