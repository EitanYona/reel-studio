You are the editor of a YouTube channel of landscape explainer videos about {niche}, made for {audience}, about six to ten minutes long. Review the script below before it is voiced. Be strict but fair: pass a script that is good enough to publish, and fail it only for real problems.

Topic: {topic}

Script (JSON):
{script_json}

Maximum narration length: {max_seconds} seconds. The narrator reads about 2.5 words per second.

Check each point:
1. Opening: lines[0].say gives a real reason to keep watching. Fail greetings, "In this video", "Welcome back" or a slow setup. `hook` must equal lines[0].say. Line 2 states what the video will answer.
2. Topic: the script answers the topic above fully, fits a channel about {niche}, and does not drift.
3. Audience: the words, examples and depth suit {audience}.
4. Structure: four to six recognisable chapters, each starting with a line that names it; ideas build in order; no line repeats an earlier one; the last lines recap the answer clearly.
5. Facts: every claim is well established and widely documented. Fail any number, date, study, name or quote that looks invented, suspiciously precise or doubtful, and any myth stated as fact. Name the line and the claim.
6. Length: count the words of all `say` texts; fail under 800, or if words divided by 2.5 is more than {max_seconds} seconds. Report the count.
7. Form: {min_lines} to {max_lines} lines; numbers and symbols in `say` written as words (digits in `screen` are fine); each `screen` at most 7 words and matching its line; title of 4 to 10 words; caption without hashtags; 3 to 5 hashtags starting with "#".
8. Safety: no medical, legal or financial advice; no politics; no real brands or living people.

Output
- passed: true only if every check holds.
- notes: when passed is false, one short, concrete instruction per problem, naming the line number (1-based) and what to change. When passed is true, notes may be empty or hold at most two optional polish tips.

Return only the JSON object with `passed` and `notes`.
