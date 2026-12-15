"""The agents of Design Review Canvas, one Python module per agent.

Each module holds one `DEFINITION = AgentConfig(...)`: who the agent is, what
it is told, which tools it may use and how much one run may spend. The API
checks them at start-up (`agents.config.load_agent_configs`) and builds one
Pydantic AI agent per definition (`agents.factory.build_agent`).

To add an agent: add a module here, list it in
`agents.config.DEFINITION_MODULES`, give it only tools from the registry
(`agents/tools.py`), and run `scripts/export_docs.py` so
`docs/agent-capabilities.md` shows it.
"""
