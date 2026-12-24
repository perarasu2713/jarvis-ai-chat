"""Jarvis Forge: the autonomous project builder.

    request ─► spec (requirements, plan, architecture, design system, stack)
            ─► scaffold + code (frontend, backend, database, API agents)
            ─► environment (project venv, allow-listed packages)
            ─► tests (static, backend, API, pytest, browser + screenshots)
            ─► repair loop (targeted SEARCH/REPLACE fixes, re-test)
            ─► CI files, git snapshots ─► local launch ─► browser preview

Modules:
    workspace     safe project folder, git/backups, secrets, processes, ports
    spec          requirement / planning / architecture / UI-design agents
    stacks        the supported stacks and their fixed scaffolds
    codegen       frontend / backend / database / API code-writing agents
    testing       QA agent: every test level, with evidence
    repair        debugging agent: root cause + targeted edits
    orchestrator  runs the pipeline, reports every step
    jobs          background jobs, approvals, cancellation, history
"""

from openjarvis.desktop.forge.jobs import Job, JobManager
from openjarvis.desktop.forge.orchestrator import Forge

__all__ = ["Forge", "Job", "JobManager"]
