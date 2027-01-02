"""Post-snapshot output services. Plugins never receive the connection."""

import sqlite3
lazy from aos.core import content
lazy from aos.observe import reader


class Services:
    def __init__(self, layers, store, *, structured=False):
        self.structured = structured
        self.layers = layers
        self.__store = store

    def attachment(self, key):
        data, digest = content.attachment(self.__store, key)
        if not self.structured:
            return data
        import base64

        return dict(id=key, size=len(data), sha256=digest, base64=base64.b64encode(data).decode("ascii"))

    def page(self, page):
        return page.render(self.__store)

    def history(self, high=None):
        return reader.status(self.__store, high)

    def export(self, protocol, probe):
        from aos.core.store import Failure

        if self.structured:
            raise Failure("USAGE", message="events export already streams JSON. Omit --json.")
        if not self.layers["runtime"]["telemetry"]["enabled"]:
            raise Failure("UNAVAILABLE", message="Collection disabled. Set telemetry.enabled to true.")
        from aos.integrations.telemetry.export import run

        run(self.layers, protocol, probe)
        return b""

    def summary(self, args):
        from aos.observe.summary import summarize
        return summarize(self.__store, self.layers, self.structured, **dict(args))

    def trace(self, args):
        from aos.integrations.telemetry.transcripts import report
        return report(self.__store.db, self.structured, **args)

    def logs(self, args):
        if "call" in dict(args):
            from aos.observe.log import joined
            runtime = self.layers["runtime"]
            level = runtime["log"]["level"]

            def original_level(event):
                try:
                    seat = self.__store.db.execute("SELECT role FROM seats WHERE id=?", (event.get("seat_id"),)).fetchone()
                except sqlite3.Error:
                    return level
                role = runtime["roles"].get(seat[0], {}) if seat else {}
                return role.get("log", {}).get("level", level)

            return joined(self.__store.root, self.structured, effective=level, original_level=original_level, **dict(args))
        from aos.observe.log import read
        return read(self.__store.root, self.structured, **dict(args))

    def events(self, args):
        args = dict(args)
        if args.get("seat", "").startswith("@"):
            from aos.core import seats
            args["seat"] = seats.lookup(self.__store.db, args["seat"])["id"]
        try:
            return reader.page(self.__store.root, **args)
        except (sqlite3.Error, OSError):
            return self.history()
