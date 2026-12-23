# Known issues

## League replay: run one batch per experiment at a time

Before resuming, confirm the previous batch has stopped. `recover_interrupted` assumes it is the only writer for those books. It deletes `running` replay claims for the session that own no orders or rationales. A second batch can mistake an active claim for an interrupted one and run the same slot again.

## eval-v3: returns leak

Ungrounded twins saw returns for tickers reached by candidate graph paths even though they did not see those paths. The prompt now limits returns to news tickers, holdings and tickers on paths shown to that agent. The fix came after [eval-v3](./EVAL_RESULTS.md#limitations), so the original comparison still has this limitation.

## eval-v3: few accepted orders used graph paths

Only 12 accepted orders used a graph path across the 30 eval-v3 sessions (the sum of `grounding_kind path` counts in the daily reports). Direct news citations are counted separately. The grounded-versus-ungrounded comparison does not isolate the effect of following a graph path.

## Research cue extractor still matches substrings

`backend/app/graph/candidates.py` still treats relationship cues as substrings. A cue written as a string, or a short stem such as `invest` or `suppl`, matches inside unrelated words. League step 2.0f measured that approach on the stored news excerpts: 9,782 of 9,783 edges were spurious and were retracted. The arena graph is the GICS `COMPETES_WITH` graph only. News extraction is paused.

Not fixed here. Fix it on the research branch.
