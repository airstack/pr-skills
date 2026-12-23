def installed():
    from aos.plugins import foundation, coordination, report, inbox, board, workflow, memory
    from aos.integrations import telemetry

    return (
        foundation.PLUGINS
        + coordination.PLUGINS
        + report.PLUGINS
        + (inbox.Policy(), board.Board())
        + workflow.PLUGINS
        + (memory.Memory(),)
        + telemetry.PLUGINS
    )
