# niche

One subject, two formats: short vertical videos (`shorts`, 9:16, under a minute) and long landscape
explainers (`long`, 16:9, about six to ten minutes). Both share the topic bank, voice, look and
budget; each format has its own prompts (`prompts/shorts/`, `prompts/long/`), posting slots,
platforms and limits (`per_day`, `per_week`).

The prompts are generic: they use `{niche}` and `{audience}` from `channel.yaml`, so you rarely need
to edit them. Create a channel from it with the guided command:

    ./studio.sh channel create <slug> --niche "surprising space facts" --audience "curious teens and adults"

or copy it as is (`./studio.sh channel new <slug> --from niche`) and change `niche`, `audience`, `look`,
the slots and `topics.txt`. Drop a format by deleting its block under `formats:`. The channel starts
disabled: `./studio.sh channel on <slug>`. See [docs/configuration.md](../../docs/configuration.md#formats).

`--format series` uses `prompts/series/` (outline, writer, reviewer) for a 9:16 serial channel instead.
