# Experimental variants

No experimental prompt is defined in M0.2. Keep the official prompt unchanged.
A future variant requires a new `.txt` and paired `.json` with template_id,
version, family="variants", sha256, plus a documented rationale and parent hash.
Include `{query}` and `{text}` exactly once, without transformations or evaluator
cues. Never select variants using validation/test evaluator feedback.
