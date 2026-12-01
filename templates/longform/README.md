# longform

Landscape (16:9, 1920x1080, 24 fps) explainer videos of about three to four minutes (~500 words, 12 to 30
lines in short chapters), posted to YouTube only. Pipeline: script, review, voice, render, publish.

Create a channel from it:

    ./studio.sh channel new <slug> --from longform

Then edit `channels/<slug>/channel.yaml` (name, voice, colours, slots, YouTube `settings`, budget),
put your own questions in `topics.txt`, and change the channel name and audience in `prompts/writer.md`
and `prompts/reviewer.md`. The channel starts disabled: `./studio.sh channel on <slug>`.
