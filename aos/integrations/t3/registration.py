"""Import-free declarations for the host catalog."""


def validate(section):
    if set(section) - {"mcp"} or section.get("mcp", "auto") not in ("auto", "off"):
        raise ValueError("Invalid runtime t3.mcp")


RUNTIME_SECTIONS = {"t3": ({"mcp": "auto"}, validate)}
EARLY_COMMANDS = {"t3": "aos.integrations.t3.commands:command"}
THREADS = {"t3": "aos.integrations.t3.threads:make_threads"}
THREAD_ID = "T3CODE_THREAD_ID"
PARENT_RELATION = "T3CODE_RELATIONSHIP_TO_PARENT"
DETECT = {"t3": THREAD_ID}
PRIVATE_ENV = (PARENT_RELATION,)
