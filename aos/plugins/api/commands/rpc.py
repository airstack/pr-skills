import click

from aos.core.api import encode


@click.command()
@click.pass_obj
def rpc(workspace):
    """Serve one JSON request per line from stdin. Flush each reply.

    Use the assigned execution for the caller. Transport success uses exit 0.
    Inspect each response's outcome and code for the operation result.
    Lines over 64 KiB close the stream.

    \b
    Example
      aos rpc < requests.jsonl
    """
    source = click.get_binary_stream("stdin")
    sink = click.get_binary_stream("stdout")
    with workspace.authority() as authority:
        while line := source.readline(65538):
            if len(line) > 65537:
                raise click.UsageError("line exceeds 64 KiB")
            sink.write(encode(authority.dispatch(line.rstrip(b"\n"))) + b"\n")
            sink.flush()
