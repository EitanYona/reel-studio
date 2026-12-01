# Channel templates

Starting points for new channels. Copy one with:

    ./studio.sh channel new <slug> --from <template>

| Template | Makes | Pipeline |
|---|---|---|
| [`facts`](facts/) | Short vertical (9:16) facts videos of about 40 seconds | script, review, voice, render, publish |
| [`serial`](serial/) | Vertical (9:16) original mini-series for all ages; each topic is a premise planned into episodes | outline, script, review, voice, render, publish |
| [`niche`](niche/) | One niche, Shorts and/or long videos from a shared topic bank; what `./studio.sh channel create` builds | script, review, voice, render, publish (per format) |
| [`longform`](longform/) | Landscape (16:9) explainers of three to four minutes, YouTube only | script, review, voice, render, publish |

Every template starts disabled (`enabled: false`). Edit the new channel's `channel.yaml`, prompts and
`topics.txt`, then switch it on with `./studio.sh channel on <slug>`. See [docs/configuration.md](../docs/configuration.md).
