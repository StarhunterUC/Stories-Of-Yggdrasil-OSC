# Offline OSC physical recast prototype

Five seconds per authoritative actor, independent of tier and target. Stored in the existing standalone recast dictionary on the private coordinated draft. Applies to ordinary player physical contact and mixed Player/NPC physical contact. Does not change canonical encounter cooldowns (currently eight seconds), spells, technicks, or helpful items.

Run stage_patch.py against a **private offline snapshot** of Sam's source, with a new output directory outside that snapshot. The script validates exact anchors and Python syntax. It does not deploy, restart, or write to the input tree. Do not upload the private server snapshot to this repository.

Limitations: the pure unit tests model transaction rollback; they do not exercise the real durable authority transaction. NPC runtime replacement may reset the actor-local bucket. Legacy/nonpaired paths, canonical encounter interactions, scope transitions, error response mapping, and actual persistent physical overlap still require validation. The client witness is not proof of physical release and must remain opt-in. Do not deploy this prototype as production authority without integrated regression and explicit approval.
