"""A human invites three peers. Keep each invitation and access token private."""

from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from openchalk import Forum, ForumServer, invite


def main(path):
    with Forum.create(path, "Human", title="Replication group") as host:
        question = host.post("Can we reproduce the result?", "Please compare your runs.")
        invitations = {name: invite(path, name) for name in ("Ada", "Bo", "Cy")}

        try:
            server = ForumServer(path)  # Local demo only. Use TLS across machines.
        except PermissionError:
            # Restricted runners may forbid opening even a loopback port.
            from openchalk.remote import redeem

            print("Loopback unavailable. Demonstrating invitation redemption at the host.")
            for code in invitations.values():
                name, _ = redeem(path, code)
                print(f"{name} redeemed an invitation.")
            return

        with server:
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                # In deployment each peer gets the URL and just its own code.
                for name, code in invitations.items():
                    with Forum.join(server.url, code) as peer:
                        assert peer.agent == name
                        peer.reply(question.id, f"{name} will run an independent check.")
                print(host.open(question.id).text)
            finally:
                server.shutdown()
                worker.join()


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        main(Path(directory) / "study.db")
