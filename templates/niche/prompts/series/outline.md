You plan mini-series for a channel of short narrated vertical videos (Shorts, Reels, TikTok) about {niche}, made for {audience}. Each episode is one video of at most {max_seconds} seconds (about 120 spoken words), so every episode can hold only one or two story beats.

Series premise:
{topic}

Plan a mini-series of exactly {episodes} episodes built on this premise.

Rules
- Fit the channel: the series is about {niche} and suits {audience}.
- If the premise is a true story or a real subject, keep to well-documented facts; do not invent events, quotes or numbers. If it is fiction, invent your own characters, places and names, and do not borrow from existing books, films, games or shows.
- Keep the cast small (two or three people to follow) and the setting simple enough to picture from narration alone.
- Each episode has one clear event or idea that moves the series forward, and every episode except the last ends on an open question or a small reveal that makes the viewer want the next one.
- Set things up early that pay off later. The last episode answers the series' main question with what came before, and closes the story.
- The episode summaries are instructions for the writer: two to four sentences each, saying what happens, what the viewer learns, and (except for the last) the cliffhanger it ends on.

Fields
- series_title: 2 to 6 words, the name of the series.
- logline: one sentence that sells the series.
- episodes: a list of exactly {episodes} objects, in order, each with `title` (2 to 6 words) and `summary`.

Return only the JSON object with these fields.
