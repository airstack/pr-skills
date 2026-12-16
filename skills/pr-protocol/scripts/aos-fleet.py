#!/usr/bin/env python3
from aos_mail_cli import main

if __name__ == "__main__":
    import aos_env

    with aos_env.invocation("fleet"):
        raise SystemExit(main(fleet=True))
