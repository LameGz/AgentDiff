# Product Brief: Adaptive Pool

## Problem
Small teams building AI agents face high costs and limited capacity when each agent maintains its own model connection. Redundant calls strain budgets and slow iteration.

## Approach
We implement a shared model pool that multiple agents access through a common gateway. Requests pass through a lightweight Jev routing layer: Jev judges task suitability; code calculates price estimates. No model is added, and the router does not measure backend load; it relies on plain deterministic pricing logic such as token counts. Independent review checks deliverables, not every routing decision. One worker task delivers this incrementally, so teams validate value before expanding scope.

## Risks
Token savings are not guaranteed. Routing overhead can offset pool efficiencies for simple workloads, and measured results may differ per workload. Backend heterogeneity complicates consistent behavior, and suitability judgments inherit the limits of the Jev layer. Teams should measure actual consumption before committing to broad adoption.
