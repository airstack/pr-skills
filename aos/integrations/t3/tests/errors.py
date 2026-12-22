"""Source fixtures from pingdotgg/t3code 51da27124d3d332ea04ca23f108dc27eb3900640.
Paths relative to apps/server/src.
"""
# mcp/OrchestratorMcpService.ts:1745,1854 and mcp/threadAccess.ts:135-149
MISS = "Thread target was not found."
MISSING = "Thread target is no longer available."
HINT = (" Thread ids belong to one environment: for a thread on a linked one, find it with "
        "`t3_environment_links` and pass its `environmentId` to a tool that takes one.")
# orchestration-v2/ThreadManagementService.ts:262
PROJECT = "Thread target was not found in project other."
# mcp/OrchestratorMcpService.ts:1656,4267-4281 and mcp/threadAccess.ts:201,260
REFUSED = (MISS, MISS+HINT, "This MCP credential does not grant orchestration capabilities.",
           # mcp/McpToolAccess.ts:132
           "This tool changes the environment, and this MCP client was approved for read-only access.",
           "This credential cannot control threads.",
           'Thread "target" runs in full-access/default, above this caller\'s auto/default limit. '
           "For linked calls, this limit is also capped by the link's approved access. "
           "This call does not create an approval request. Have the user act directly in the "
           "target thread through an authorized client.")
# mcp/McpToolAccess.ts:265-279 wraps failures after the target checks.
RECHECK = "Thread target now runs in full-access/default mode, above this caller's. Its user changed it while this call ran."

# T3 v0.1.17 loopback captures, 2026-12-20. Retain only the tool error
# text payload, HTTP status and fixed client diagnostics.
NOT_PAIRED = (401, "T3 MCP unauthorized")
SERVER_DOWN = "T3 MCP unreachable"
READ_ONLY_SEND = dict(
    _tag="OrchestratorMcpFailure", code="capability_denied",
    message="This tool changes the environment, and this MCP client was approved for read-only access.",
)
MISSING_READ = dict(_tag="OrchestratorMcpFailure", code="thread_not_found", message=MISSING+HINT)
