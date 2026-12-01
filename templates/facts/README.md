# facts

Short vertical (9:16) facts videos of about 40 seconds: one hook, a few lines that build the answer, a payoff.
Pipeline: script, review (sends the script back on failure), voice, render, publish.

Create a channel from it:

    ./studio.sh channel new <slug> --from facts

Then edit `channels/<slug>/channel.yaml` (name, voice, colours, publish slots and platforms, budget),
put your own topics in `topics.txt` (one per line), and change the channel name inside
`prompts/writer.md` and `prompts/reviewer.md`. The channel starts disabled: `./studio.sh channel on <slug>`.
