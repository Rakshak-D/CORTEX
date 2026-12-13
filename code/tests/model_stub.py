"""Deterministic structured responses for offline tests."""

import json
import random


class Stub:
    def __init__(self, mode):
        self.mode = mode
        self.version = "ablation-" + mode
        self.rand = random.Random(17)

    def call(self, prompt, schema, media):
        def choose(spec):
            options = spec.get("enum", ["unverified bicycle"])
            return (
                self.rand.choice(options)
                if self.mode == "random"
                else options[-1 if self.mode == "last" else 0]
            )

        return json.dumps(
            {k: choose(v) for k, v in schema["properties"].items()}
        ), dict(input=0, output=0, usd=0)
