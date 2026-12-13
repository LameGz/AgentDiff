# Brief

## Problem

Software teams lose project context between revisions. Requirements scatter across chats and tickets, and there is no reliable record of what was asked before. Work then depends on memory instead of a traceable history.

## Approach

Agent Tree keeps a project workspace and a requirement history across revisions. Jev judges whether a task suits the system, and ordinary code calculates price estimates. API models handle planning and review, while CLI workers modify files. Tasks that share one workspace currently run sequentially.

## Risks

Token savings and overall cost savings have not been proven, so no reduction should be promised. There is no automatic cloud deployment. Shared-workspace tasks do not run in parallel. Review exists in the pipeline, but not every routing decision has an independent reviewer.
