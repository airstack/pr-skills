def installed():
    from aos.plugins import foundation, coordination, report, inbox, board, workflow, memory

    return (
        foundation.PLUGINS
        + coordination.PLUGINS
        + report.PLUGINS
        + (inbox.Policy(), board.Board())
        + workflow.PLUGINS
        + (memory.Memory(),)
    )
