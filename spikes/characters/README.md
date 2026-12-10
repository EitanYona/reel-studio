# Spike: code-drawn parametric characters (phase 2 of the creative kit)

Not wired into the app. Run: `python spikes/characters/characters.py` (Pillow + PyYAML).

`cast.yaml` holds three invented characters and two sets. `characters.py` draws them from a skeleton
(hips, shoulders, head) plus parts, 7 poses × 7 expressions, at 3× supersampling, into 1080×1920 shots.

| Contact sheet | Faces | Shots |
|---|---|---|
| ![](out/contact_sheet.png) | ![](out/faces.png) | ![](out/shot_park.png) ![](out/shot_study.png) ![](out/shot_park2.png) |

## Verdict

**Good enough for a free default, not premium.** The look is flat cartoon, clip-art level.

What works:
- **Consistent by construction.** The same YAML gives the same character in every shot and episode.
- **Readable at phone size.** Expressions are clear, and an instant identifier (beanie, bun, glasses) is easy.

What is weak:
- Front view only.
- Poses are stiff (no torso twist, no hands with fingers).
- Limbs are simple tubes. With thin limbs it drifts toward "dressed stick figure", so limbs here are thick on purpose. Phase 2 should add tapered limbs, a 3/4 view and more body shapes.
- There are small artefacts: a fringe line on curly hair, and a faint seam at the knee.

**Cost:** one 760 px-tall character takes about 125 ms at 3× supersampling. A 55 s short at 30 fps is about 1,650 frames, so drawing every frame is too slow. Phase 2 should:
- cache one sprite per (character, pose, expression);
- composite the cached sprites per frame;
- tween between keyframe poses by drawing at 1× (about 15 ms) or by cross-fading.

That keeps renders within today's budget.

**Next design pass (if approved):** before building phase 2, a half-day with the owner on proportions and line weight. The parametric core (skeleton, pose angles, expression table, YAML schema) is sound and would carry over.
