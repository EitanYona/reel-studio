# serial

Vertical (9:16) original fiction mini-series for all ages. Each line of `topics.txt` is a series premise;
the outline stage plans `series.episodes` episodes (4 by default), then each episode is written with a recap
hook and a cliffhanger (except the last), reviewed for continuity, voiced, rendered and published in order.

Create a channel from it:

    ./studio.sh channel new <slug> --from serial

Then edit `channels/<slug>/channel.yaml` (name, voice, colours, `series.episodes`, slots, platforms, budget),
write your own premises in `topics.txt`, and change the channel name and tone in `prompts/outline.md`,
`prompts/writer.md` and `prompts/reviewer.md`. The channel starts disabled: `./studio.sh channel on <slug>`.
