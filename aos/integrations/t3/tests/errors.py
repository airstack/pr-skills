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

# Calls for a linked environment, from pingdotgg/t3code 2cc6823dbc0ed54dc85d467a1e456e24517fda64.
# peer/PeerLinks.ts:896-931, peer/PeerForwarding.ts:93-97, peer/PeerMcpClient.ts:98-128,195-199,346
NO_LINK = ("This environment is not linked to env-2. t3_environment_links lists the linked ones.",
           "The link to spoke expired. Link it again with a new pairing code from spoke.",
           "The link to spoke lost its credential. Link it again.",
           "spoke runs a T3 Code version that cannot keep a linked agent's limits. Update it, then link again.",
           "The linked environment no longer accepts this link. It may have been revoked there; link it again.",
           "The linked environment has linked environments turned off, by its organization's policy or, "
           "on an older version, in its Settings → Labs.",
           "Linked environments is turned off on this machine by its organization's policy, so no tool can act "
           "on another machine. Leave out environmentId to work here.")
NOT_RUN = ("spoke did not answer at http://100.64.0.2:3773. It may be offline or asleep, or its address may have changed, "
           "and the call did not run there. Retrying right away rarely helps: go on with other work and try again later, "
           "or tell the user it is unreachable.",
           "The linked environment answered a reachability check, then did not start a session. It may be waking up or "
           "restarting. The call did not run there. Retry once in a moment; if it fails again, tell the user instead of retrying.",
           "The linked environment's address answered HTTP 502 instead of T3 Code. That is usually a tunnel or proxy in front of "
           "it reporting that T3 Code there is down, restarting, or took too long. The call did not run there. "
           "Retry once in a moment; if it fails again, tell the user instead of retrying.")
MAY_HAVE_RUN = ("The connection to the linked environment dropped before its reply arrived. The call may still have run there. "
                "Retry a read once.",
                "The linked environment's address answered HTTP 502 instead of T3 Code. The call may still have run there.",
                "The linked environment answered HTTP 418.",
                # A known sentence inside another message proves nothing.
                "It failed late. The call did not run there.", NOT_RUN[0] + " Or it did.", NO_LINK[2] + " Later.",
                'Thread "x" runs in full-access/default, above the environment link\'s approved auto access, in part.')
# mcp/threadAccess.ts:266
LINK_ACCESS = ('Thread "target" runs in full-access/default, above the environment link\'s approved auto access, not the '
               "caller's own mode. Link the environments again with broader access to allow this. This call does not create an "
               "approval request. Have the user act directly in the target thread through an authorized client.")

# T3 v0.1.17 loopback captures, 2026-12-20. Retain only the tool error
# text payload, HTTP status and fixed client diagnostics.
NOT_PAIRED = (401, "T3 MCP unauthorized")
SERVER_DOWN = "T3 MCP unreachable"
READ_ONLY_SEND = dict(
    _tag="OrchestratorMcpFailure", code="capability_denied",
    message="This tool changes the environment, and this MCP client was approved for read-only access.",
)
MISSING_READ = dict(_tag="OrchestratorMcpFailure", code="thread_not_found", message=MISSING+HINT)
